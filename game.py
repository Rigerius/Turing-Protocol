import asyncio
import hmac
import logging
import math
import os
import re
import time
from dataclasses import dataclass, field

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
import room_repository as room_repo
from map_utils import World, PLAYER_HITBOX_WIDTH, PLAYER_HITBOX_HEIGHT

logger = logging.getLogger("uvicorn.error")
SPEED = 200
TICK_RATE = 30
DAY_SECONDS = max(1, int(os.getenv("DAY_SECONDS", "180")))
NIGHT_SECONDS = max(1, int(os.getenv("NIGHT_SECONDS", "60")))
MAX_MOVE_STEP = 4
VIEW_W, VIEW_H = 1024, 768
world = World()
WIDTH, HEIGHT = world.width, world.height
TILE_SIZE = world.tile
PLAYER_HALF_WIDTH = PLAYER_HITBOX_WIDTH / 2
PLAYER_HALF_HEIGHT = PLAYER_HITBOX_HEIGHT / 2
collision_map = {"width": world.cols, "height": world.rows, "data": world.walls}


def is_wall(x, y):
    return world.blocked(x, y)


def actors_overlap(x, y, other_x, other_y):
    return (abs(x-other_x) < PLAYER_HITBOX_WIDTH
            and abs(y-other_y) < PLAYER_HITBOX_HEIGHT)


def spawn_position(current_players=()):
    return world.spawn(current_players)


def agent_authorized(header):
    token = os.getenv("AGENT_TOKEN", "")
    return bool(token and header) and hmac.compare_digest(
        header.encode("utf-8"), ("Bearer " + token).encode("utf-8"))


def player_display_name(user_id, player_id):
    if user_id is None:
        return f"Гость {player_id}"
    from database import SessionLocal
    from models import User
    with SessionLocal() as db:
        user = db.query(User).filter(User.id == user_id).first()
        if user is None:
            raise ValueError("Пользователь не найден")
        return user.username


@dataclass
class Player:
    id: int
    ws: WebSocket | None
    x: float
    y: float
    dx: float = 0.0
    dy: float = 0.0
    m_hp: int = 100
    t_hp: int = 100
    durab: int = 100
    visible: int = 200
    speed: int = SPEED
    user_id: int | None = None
    kind: str = "human"
    name: str = ""
    drain: float = 0.0
    last_input: float = 0.0

    @property
    def health(self):
        return self.t_hp

    @health.setter
    def health(self, value):
        self.t_hp = value

    @property
    def stamina(self):
        return self.durab

    @stamina.setter
    def stamina(self, value):
        self.durab = value

    @property
    def factor(self):
        return max(0.5, 1 - ((100-self.durab)//10)*0.05)


@dataclass(eq=False)
class GameRoom:
    id: str
    players: dict[int, Player] = field(default_factory=dict)
    host_user_id: int | None = None
    started: bool = False
    started_at: float | None = None
    world: object = field(default_factory=lambda: world)
    brains: dict = field(default_factory=dict)

    def add_bots(self, count):
        from ml.agent import Bot

        if self.brains:
            return

        for number in range(count):
            actor_id = -(number + 1)

            if actor_id in self.players:
                raise ValueError(
                    f"Player ID already occupied: {actor_id}"
                )

            x, y = self.world.spawn(self.players.values())
            actor = Player(
                id=actor_id,
                ws=None,
                x=x,
                y=y,
                kind="agent",
                name=f"Агент {number + 1}",
                last_input=time.monotonic(),
            )

            brain = Bot(self.world, actor_id)
            self.players[actor_id] = actor
            self.brains[actor_id] = brain

    def clock(self, now=None):
        if not self.started or self.started_at is None:
            return {"status": "lobby", "phase": "lobby", "day": 0, "remaining": 0}
        elapsed = max(0, (time.time() if now is None else now)-self.started_at)
        cycle = DAY_SECONDS + NIGHT_SECONDS
        offset = elapsed % cycle
        return {"status": "running", "phase": "day" if offset < DAY_SECONDS else "night",
                "day": int(elapsed//cycle)+1,
                "remaining": math.ceil((DAY_SECONDS if offset < DAY_SECONDS else cycle)-offset)}

    def info(self):
        humans = [p for p in self.players.values() if p.kind == "human"]
        return {
            "id": self.id, **self.clock(), "host_user_id": self.host_user_id,
            "host_id": next((p.id for p in humans if p.user_id is not None
                             and p.user_id == self.host_user_id), None),
            "player_count": len(self.players), "human_count": len(humans),
            "agent_count": sum(p.kind == "agent" for p in self.players.values()),
        }

    def vision(self, actor):
        distance = actor.visible*actor.factor
        if actor.kind == "human" and self.clock()["phase"] == "night":
            distance /= 2
        return distance

    def self_state(self, actor):
        return {
            "id": actor.id, "x": actor.x, "y": actor.y,
            "m_hp": actor.m_hp, "t_hp": actor.t_hp, "durab": actor.durab,
            "visible": actor.visible, "health": actor.health, "stamina": actor.stamina,
            "base_speed": actor.speed, "speed": actor.speed*actor.factor,
            "factor": actor.factor, "vision": self.vision(actor),
        }

    def actor_packet(self, actor, viewer):
        name = actor.name
        if self.clock()["phase"] == "night" and actor.id != viewer.id:
            name = ""
        return {"id": actor.id, "x": round(actor.x, 2), "y": round(actor.y, 2),
                "name": name, "health": actor.health}

    def free(self, actor, x, y):
        return not self.world.blocked(x, y) and all(
            p.id == actor.id or not actors_overlap(x, y, p.x, p.y)
            for p in self.players.values())

    def observation(self, actor):
        distance = self.vision(actor)
        visible = [self.actor_packet(p, actor) for p in self.players.values()
                   if p.id == actor.id or (
                       math.hypot(p.x-actor.x, p.y-actor.y) <= distance
                       and self.world.line_clear(actor.x, actor.y, p.x, p.y))]
        return {"type": "state", "players": visible,
                "self": self.self_state(actor), "match": self.info()}

    def browser_state(self, actor):
        return {"type": "state",
                "players": [self.actor_packet(p, actor) for p in self.players.values()],
                "self": self.self_state(actor), "match": self.info()}

    def tick(self, dt, now):
        if not self.started:
            return
        movement_dt = min(max(0.0, dt), 0.1)
        for actor_id, brain in list(self.brains.items()):
            actor = self.players.get(actor_id)
            if actor is None:
                continue
            if actor.health <= 0:
                actor.dx = actor.dy = 0.0
                continue
            brain.update(self, actor, now, movement_dt)
        for actor in list(self.players.values()):
            if actor.kind == "agent" and now - actor.last_input > 1:
                actor.dx = actor.dy = 0.0
            advance_player(self, actor, dt)


players: dict[int, Player] = {}
rooms: dict[str, GameRoom] = {}
room_lock = asyncio.Lock()
next_id = 1
room_started_at: dict[str, float] = {}


def room_from_record(record):
    started = record["status"] == "running"
    started_at = room_started_at.setdefault(record["id"], time.time()) if started else None
    return GameRoom(id=record["id"], players=players if record["id"] == "default" else {},
                    host_user_id=record["host_user_id"], started=started, started_at=started_at)


async def initialize_rooms():
    async with room_lock:
        if "default" not in rooms:
            record = await asyncio.to_thread(room_repo.ensure_default)
            room = room_from_record(record)
            bot_count = max(0, min(16, int(os.getenv("ONLINE_AGENTS", "3"))),)
            room.add_bots(bot_count)
            rooms["default"] = room


async def remove_player(room, player):
    async with room_lock:
        if room.players.get(player.id) is not player:
            return
        room.players.pop(player.id, None)
        if player.kind == "human" and player.user_id is not None and player.user_id == room.host_user_id:
            successor = next((p for p in room.players.values()
                              if p.kind == "human" and p.user_id is not None), None)
            if successor is not None:
                try:
                    await asyncio.to_thread(room_repo.set_host, room.id, successor.user_id)
                    room.host_user_id = successor.user_id
                except Exception:
                    logger.exception("Cannot transfer host for room %s", room.id)
        if not room.players and room.id != "default" and rooms.get(room.id) is room:
            rooms.pop(room.id, None)


def advance_player(room, actor, dt):
    if actor.health <= 0:
        return
    actor.drain += max(0, dt)
    drained = int(actor.drain//10)
    if drained:
        actor.stamina = max(0, actor.stamina-drained)
        actor.drain -= drained*10
    movement_dt = min(max(0, dt), 0.1)
    speed = actor.speed*actor.factor
    steps = max(1, math.ceil(speed*movement_dt/MAX_MOVE_STEP))
    for _ in range(steps):
        x = actor.x + actor.dx*speed*movement_dt/steps
        if room.free(actor, x, actor.y):
            actor.x = x
        y = actor.y + actor.dy*speed*movement_dt/steps
        if room.free(actor, actor.x, y):
            actor.y = y


async def game_loop(app=None):
    await initialize_rooms()
    last = time.monotonic()
    while True:
        await asyncio.sleep(1/TICK_RATE)
        now = time.monotonic()
        dt, last = now-last, now
        outgoing = []
        for room in list(rooms.values()):
            room.tick(dt, now)
            for actor in list(room.players.values()):
                if actor.ws is not None:
                    state = room.observation(actor) if actor.kind == "agent" else room.browser_state(actor)
                    outgoing.append((room, actor, state))
        if not outgoing:
            continue
        results = await asyncio.gather(
            *(asyncio.wait_for(actor.ws.send_json(state), timeout=2)
              for room, actor, state in outgoing), return_exceptions=True)
        for (room, actor, state), result in zip(outgoing, results):
            if isinstance(result, Exception):
                await remove_player(room, actor)
                try:
                    await actor.ws.close()
                except Exception:
                    pass


def _read_input(data):
    try:
        dx, dy = float(data["dx"]), float(data["dy"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return 0.0, 0.0
    if not (math.isfinite(dx) and math.isfinite(dy)):
        return 0.0, 0.0
    length = math.hypot(dx, dy)
    return (dx/length, dy/length) if length > 1 else (dx, dy)


async def reject_socket(ws, message):
    try:
        await ws.send_json({"type": "error", "message": message})
    finally:
        await ws.close(code=1008)


def setup_game(app: FastAPI):
    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        global next_id
        await ws.accept()
        room = player = None
        try:
            kind = ws.query_params.get("kind", "human")
            if kind not in ("human", "agent"):
                await reject_socket(ws, "Неизвестный тип участника")
                return
            agent_name = ""
            if kind == "agent":
                if not agent_authorized(ws.headers.get("authorization")):
                    await reject_socket(ws, "Неверный AGENT_TOKEN")
                    return
                agent_name = ws.query_params.get("name", "agent")
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", agent_name):
                    await reject_socket(ws, "Некорректное имя агента")
                    return
            await initialize_rooms()
            create = ws.query_params.get("create") == "1"
            room_id = ws.query_params.get("room") or "default"
            if create and ws.query_params.get("room"):
                await reject_socket(ws, "Укажите create=1 или room, не оба параметра")
                return
            if kind == "agent" and create:
                await reject_socket(ws, "Агент не может создавать партии")
                return
            user_id = None
            if kind == "human":
                user_id = ws.scope.get("session", {}).get("user_id")
                exists = await asyncio.to_thread(room_repo.user_exists, user_id)
                if create or room_id != "default":
                    if not exists:
                        await reject_socket(ws, "Для отдельных партий войдите в аккаунт")
                        return
                elif not exists:
                    user_id = None
            async with room_lock:
                if create:
                    record = await asyncio.to_thread(room_repo.create_room, user_id)
                    room = room_from_record(record)
                    rooms[room.id] = room
                else:
                    room = rooms.get(room_id)
                    if room is None:
                        record = await asyncio.to_thread(room_repo.get_room, room_id)
                        if record is not None:
                            room = room_from_record(record)
                            rooms[room.id] = room
                if room is not None:
                    duplicate = any(
                        (kind == "agent" and p.kind == "agent" and p.name == agent_name)
                        or (kind == "human" and user_id is not None
                            and p.kind == "human" and p.user_id == user_id)
                        for p in room.players.values())
                    if not duplicate:
                        x, y = room.world.spawn(room.players.values())
                        name = agent_name if kind == "agent" else await asyncio.to_thread(
                            player_display_name, user_id, next_id)
                        player = Player(next_id, ws, x, y, user_id=user_id, kind=kind,
                                        name=name, last_input=time.monotonic())
                        # Только человек с аккаунтом может стать ведущим.
                        if kind == "human" and user_id is not None and not any(
                            p.kind == "human" and p.user_id == room.host_user_id
                            for p in room.players.values()):
                            await asyncio.to_thread(room_repo.set_host, room.id, user_id)
                            room.host_user_id = user_id
                        next_id += 1
                        room.players[player.id] = player
            if room is None:
                await reject_socket(ws, "Партия не найдена")
                return
            if player is None:
                await reject_socket(ws, "Этот участник уже подключён к партии")
                return
            await ws.send_json({"type": "hello", "id": player.id,
                                "x": player.x, "y": player.y, "world": room.world.public(),
                                "self": room.self_state(player), "match": room.info()})
            logger.info("Connected %s %s: id=%s room=%s", kind, player.name, player.id, room.id)
            while True:
                try:
                    data = await ws.receive_json()
                except ValueError:
                    continue
                if not isinstance(data, dict):
                    continue
                action = data.get("type", "input")
                if action == "start":
                    async with room_lock:
                        allowed = (player.kind == "human" and user_id is not None
                                   and user_id == room.host_user_id
                                   and room.players.get(player.id) is player)
                        if allowed and not room.started:
                            allowed = await asyncio.to_thread(room_repo.start_room, room.id, user_id)
                            if allowed:
                                room.started_at = time.time()
                                room_started_at[room.id] = room.started_at
                                room.started = True
                    if not allowed:
                        await ws.send_json({"type": "error", "message": "Начать партию может только ведущий"})
                elif action == "input":
                    player.dx, player.dy = _read_input(data)
                    player.last_input = time.monotonic()
        except WebSocketDisconnect:
            pass
        except Exception:
            logger.exception("Game WebSocket failed")
        finally:
            if player is not None and room is not None:
                player.dx = player.dy = 0.0
                await remove_player(room, player)
            try:
                await ws.close()
            except Exception:
                pass