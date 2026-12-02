"""HTTP-вход и игровой WebSocket. Внешний порт у проекта только один: 8000."""

import asyncio
import contextlib
import copy
import hmac
import json
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
import httpx
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from game import GameRoom, world, LOBBY_SECONDS
from database import save_snapshot

TOKEN = (
    os.getenv("SERVICE_TOKEN")
    or Path(os.getenv("SECRET_FILE", "/run/turing/key")).read_text().strip()
)
AUTH = os.getenv("AUTH_URL", "http://auth:8001")
MATCH = os.getenv("MATCH_URL", "http://matchmaking:8002")
HUMANS_PER_ROOM = max(1, min(12, int(os.getenv("HUMANS_PER_ROOM", "4"))))
rooms = {}
connections = {}
http = None
lock = asyncio.Lock()


async def internal(method, url, **kwargs):
    result = await http.request(method, url, **kwargs)
    result.raise_for_status()
    return result.json()


def humans(room):
    return [p for p in room.players.values() if p.kind == "human"]


def is_started(room):
    return bool(getattr(room, "started", False))


def find_member_room(user_id):
    """Незавершённая обычная комната, где у аккаунта уже есть персонаж."""
    for r in rooms.values():
        if r.debug or r.finished:
            continue
        if any(q.kind == "human" and q.user_id == user_id for q in r.players.values()):
            return r
    return None


def find_waiting_room():
    """Обычная комната, которая ещё набирает игроков."""
    for r in rooms.values():
        if r.debug or r.finished or is_started(r):
            continue
        if len(humans(r)) < HUMANS_PER_ROOM:
            return r
    return None


def set_waiting_message(room):
    if not is_started(room):
        room.message = f"Ожидание игроков: {len(humans(room))}/{HUMANS_PER_ROOM}"


async def persist(room):
    if room.debug:
        return
    if room.finished:
        await internal(
            "POST",
            MATCH + "/finish/" + room.id,
            json={"players": list(room.results.values())},
        )
    else:
        await asyncio.to_thread(save_snapshot, room.id, copy.deepcopy(room.snapshot()))


LOBBY_TEXT = "Сейчас недостаточно игроков онлайн. Попробуйте позже."


async def expire_lobbies():
    now = time.monotonic()
    for room in list(rooms.values()):
        if room.debug or room.finished or is_started(room):
            continue
        for p in humans(room):
            if p.ws is None or not p.lobby_at or now - p.lobby_at < LOBBY_SECONDS:
                continue
            ws, p.lobby_at = p.ws, 0
            for conn in list(connections.values()):
                if conn["room"] is room and conn["actor"] == p.id:
                    conn["final"] = True
                    q = conn["queue"]
                    while not q.empty():
                        q.get_nowait()
                    q.put_nowait({"type": "notice", "message": LOBBY_TEXT})
            await asyncio.sleep(0.3)
            with contextlib.suppress(Exception):
                await ws.close(1000)


async def maintenance():
    while True:
        with contextlib.suppress(Exception):
            await expire_lobbies()
        for room in list(rooms.values()):
            try:
                await persist(room)
            except Exception:
                logging.getLogger("uvicorn.error").exception(
                    "Cannot persist room"
                )
        await asyncio.sleep(1)


async def loop():
    last = time.monotonic()
    frame = 0
    while True:
        await asyncio.sleep(1 / 30)
        now = time.monotonic()
        dt = now - last
        last = now
        frame += 1
        for room in list(rooms.values()):
            room.tick(dt, now)
        if frame % 3:
            continue
        # Медленный клиент получает последнюю копию, не очередь устаревших кадров.
        for conn in list(connections.values()):
            if conn.get("final"):
                continue
            room = conn["room"]
            p = room.players.get(conn["actor"])
            if p:
                queue = conn["queue"]
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(room.state(p))


@asynccontextmanager
async def lifespan(app):
    global http
    http = httpx.AsyncClient(timeout=5, trust_env=False)
    tasks = [asyncio.create_task(loop()), asyncio.create_task(maintenance())]
    yield
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    for room in rooms.values():
        with contextlib.suppress(Exception):
            await persist(room)
    await http.aclose()


app = FastAPI(lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=TOKEN, same_site="lax", max_age=86400)
app.mount(
    "/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static"
)


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/")
@app.get("/game")
def index():
    return FileResponse(Path(__file__).parent / "static/index.html")


@app.get("/api/me")
async def me(request: Request):
    user = request.session.get("user")
    if not user:
        return {"user": None}
    try:
        profile = await internal("GET", AUTH + f"/profile/{user['id']}")
    except httpx.HTTPError:
        profile = {}
    return {"user": user, "profile": profile}


@app.post("/api/{action}")
async def account(action: str, request: Request):
    if action == "logout":
        request.session.clear()
        return {"ok": True}
    if action not in ("login", "register"):
        raise HTTPException(404)
    data = await request.json()
    if not isinstance(data, dict):
        raise HTTPException(400)
    try:
        result = await internal("POST", AUTH + "/" + action, json=data)
    except httpx.HTTPStatusError as e:
        return JSONResponse(e.response.json(), status_code=e.response.status_code)
    except httpx.HTTPError:
        raise HTTPException(
            503, "Сервис входа запускается, повторите через несколько секунд"
        )
    if action == "login":
        request.session["user"] = result
    return result


def authorized(ws):
    return hmac.compare_digest(ws.headers.get("authorization", ""), "Bearer " + TOKEN)


@app.get("/internal/rooms")
def agent_rooms(request: Request):
    if not hmac.compare_digest(
        request.headers.get("authorization", ""), "Bearer " + TOKEN
    ):
        raise HTTPException(403)
    # Агенты нужны только после того, как комната набрала всех людей и стартовала.
    return [
        {"id": r.id, "count": r.desired_bots}
        for r in rooms.values()
        if not r.finished
        and is_started(r)
        and any(p.kind == "human" and p.ws for p in r.players.values())
    ]


async def sender(ws, queue):
    while True:
        packet = await queue.get()
        await asyncio.wait_for(ws.send_json(packet), 3)


@app.websocket("/ws")
async def socket(ws: WebSocket):
    await ws.accept()
    room = p = None
    send_task = None
    conn = None
    kind = "human"
    try:
        kind = ws.query_params.get("kind", "human")
        user = ws.session.get("user")
        if kind == "agent":
            if not authorized(ws):
                await ws.close(1008)
                return
            room = rooms.get(ws.query_params.get("room"))
            if not room or room.finished:
                await ws.close(1008)
                return
            try:
                slot = int(ws.query_params.get("slot", "0"))
            except ValueError:
                await ws.close(1008)
                return
            if not 0 <= slot < room.desired_bots:
                await ws.close(1008)
                return
            p = next(
                (
                    q
                    for q in room.players.values()
                    if q.kind == "agent" and q.agent_slot == slot
                ),
                None,
            )
            if p and p.ws:
                await ws.close(1008)
                return
            if p is None:
                p = room.add("agent")
                p.agent_slot = slot
        elif kind == "human" and user:
            async with lock:
                if user["admin"]:
                    room = GameRoom(
                        "debug-" + secrets.token_hex(8), debug=True, desired_bots=2
                    )
                    rooms[room.id] = room
                else:
                    # Сначала возвращаем в свою партию, затем ищем набирающую комнату.
                    room = find_member_room(user["id"]) or find_waiting_room()
                    if room is None:
                        for previous in list(rooms.values()):
                            if not previous.debug and previous.finished:
                                await persist(previous)
                        saved = await internal("POST", MATCH + "/room", json={})
                        room = GameRoom(saved["id"])
                        room.restore(saved["snapshot"])
                        room.desired_bots = max(
                            0, min(16, int(os.getenv("ONLINE_AGENTS", "3")))
                        )
                        rooms[room.id] = room
                    if any(
                        q.kind == "human" and q.user_id == user["id"] and q.ws
                        for q in room.players.values()
                    ):
                        await ws.close(1008)
                        return
                p = (
                    next(
                        (q for q in room.players.values() if q.user_id == user["id"]),
                        None,
                    )
                    if not room.debug
                    else None
                )
                if not p:
                    p = room.add(user_id=user["id"])
                    if not room.debug and not is_started(room):
                        p.lobby_at = time.monotonic()
                    for old in getattr(room, "saved_players", []):
                        if old["user_id"] == user["id"]:
                            for key in (
                                "health",
                                "x",
                                "y",
                                "inventory",
                                "armor",
                                "escaped",
                            ):
                                setattr(p, key, old[key])
                if room.debug:
                    room.start()
                    room.prepare_start()
                elif not is_started(room):
                    if len(humans(room)) >= HUMANS_PER_ROOM:
                        room.start()
                        room.prepare_start()
                        room.shuffle_names()
                    else:
                        set_waiting_message(room)
        else:
            await ws.close(1008)
            return
        p.ws = ws
        p.disconnected_at = 0
        queue = asyncio.Queue(maxsize=1)
        conn = {"room": room, "actor": p.id, "queue": queue}
        connections[id(ws)] = conn
        await ws.send_json(
            {"type": "hello", "id": p.id, "world": room.world.public(), "debug": room.debug}
        )
        send_task = asyncio.create_task(sender(ws, queue))

        # Отдельный sender; если он завершился, закрываем сокет и чистим соединение.
        def sender_done(task):
            if not task.cancelled() and task.exception():
                asyncio.create_task(ws.close())

        send_task.add_done_callback(sender_done)
        async for raw in ws.iter_text():
            if len(raw) > 8192:
                await ws.close(1009)
                break
            try:
                data = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            if data.get("type") == "debug" and room.debug and kind == "human":
                try:
                    humans_count = max(1, min(12, int(data.get("humans", 1))))
                    bots = max(0, min(12, int(data.get("bots", 2))))
                except (ValueError, TypeError, OverflowError):
                    continue
                for q in list(room.players.values()):
                    if q.kind == "agent" and q.ws:
                        await q.ws.close()
                room.players.clear()
                room.items = room.world.spawn_items()
                room.keys.clear()
                room.opened_doors.clear()
                room.world.set_open_doors(set())
                room.tasks = {"power": 0, "radio": 0}
                room.finished = False
                room.gate_open = False
                room.started_at = time.time()
                room.desired_bots = bots
                room.serial = 0
                room.results = {}
                room.lockers = {}
                room.winners = set()
                room.end_reason = ""
                for _ in range(humans_count):
                    room.add()
                room.launch_prepared=False
                room.prepare_start()
                p = next(iter(room.players.values()))
                p.ws = ws
                conn["actor"] = p.id
            elif data.get("type") == "settings" and room.debug and kind == "human":
                room.configure(data.get("values", {}))
            elif data.get("type") == "phase" and room.debug and kind == "human":
                room.set_phase(data.get("phase"))
            elif data.get("type") == "collect_keys" and room.debug and kind == "human":
                room.keys = {1,2,3,4}
                room.items = [i for i in room.items if i["kind"] != "key"]
                for q in room.players.values():
                    q.inventory = [i for i in q.inventory if i["kind"] != "key"]
                room.message = "Все ключи собраны. Откройте западные ворота через E."
            elif data.get("type") == "supply" and room.debug and kind == "human":
                p.health = 100
                if not any(i["kind"] == "knife" for i in p.inventory) and len(p.inventory) < 6:
                    p.inventory.append({"id": "debug-knife-" + str(p.id), "kind": "knife"})
            elif data.get("type") == "switch" and room.debug and kind == "human":
                target = (
                    room.players.get(data.get("id"))
                    if type(data.get("id")) == int
                    else None
                )
                if target and target.kind == "human":
                    p.dx = p.dy = 0
                    p.ws = None
                    p = target
                    p.ws = ws
                    conn["actor"] = p.id
            elif data.get("type") == "ai_status" and kind == "agent":
                p.ai_status = str(data.get("status", ""))[:160]
            else:
                error = room.action(p, data)
                if error and data.get("type") != "input":
                    # В том же writer, чтобы не было параллельных send_json.
                    if not queue.full():
                        queue.put_nowait({"type": "notice", "message": error})
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        # Release identity before awaiting cancelled writer; a rejected duplicate
        # socket must never disconnect the already attached player.
        connections.pop(id(ws), None)
        was_current = bool(p and p.ws is ws)
        if was_current:
            p.ws = None
            p.dx = p.dy = 0
            p.disconnected_at = time.monotonic()
        owned_debug = room and room.debug and kind == "human" and conn is not None
        if owned_debug:
            rooms.pop(room.id, None)
        if send_task:
            send_task.cancel()
            await asyncio.gather(send_task, return_exceptions=True)
        if owned_debug:
            for q in room.players.values():
                if q.ws:
                    with contextlib.suppress(Exception):
                        await q.ws.close()
        # Пока партия не стартовала, ушедший игрок освобождает место в комнате.
        if (
            was_current
            and kind == "human"
            and room
            and not room.debug
            and not is_started(room)
        ):
            async with lock:
                if room.players.get(p.id) is p and not is_started(room):
                    room.players.pop(p.id, None)
                    if humans(room):
                        set_waiting_message(room)
                    else:
                        rooms.pop(room.id, None)
                        with contextlib.suppress(Exception):
                            await internal(
                                "POST",
                                MATCH + "/finish/" + room.id,
                                json={"players": []},
                            )