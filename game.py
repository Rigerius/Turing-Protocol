import asyncio
import math
import time
import os
from dataclasses import dataclass, field
import json
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
import room_repository as room_repo
import logging

logger = logging.getLogger("uvicorn.error")

# Настройки игры
WIDTH, HEIGHT = 1280, 1280
PLAYER_HITBOX_WIDTH = 36
PLAYER_HITBOX_HEIGHT = 10
PLAYER_HALF_WIDTH = PLAYER_HITBOX_WIDTH / 2
PLAYER_HALF_HEIGHT = PLAYER_HITBOX_HEIGHT / 2
SPEED = 200
TICK_RATE = 30
DAY_SECONDS = max(1, int(os.getenv("DAY_SECONDS", "180")))
NIGHT_SECONDS = max(1, int(os.getenv("NIGHT_SECONDS", "60")))
MAX_MOVE_STEP = 4
VIEW_W, VIEW_H = 1024, 768
collision_map = None
TILE_SIZE = 32

try:
    with open("static/map_2.json", "r") as f:
        data = json.load(f)
        for layer in data.get("layers", []):
            if layer.get("name") == "walls" and layer.get("type") == "tilelayer":
                collision_map = {
                    "width": data["width"],
                    "height": data["height"],
                    "data": layer["data"]
                }
                break
    if collision_map:
        print("[SUCCESS] Карта коллизий успешно загружена!")
    else:
        print("[WARNING] Слой 'walls' не найден в map_1.json.")
except Exception as e:
    print("[ERROR] Ошибка загрузки map_1.json:", e)


# Проверка, что точка находится в пределах стены для коллизий
def is_wall(x, y):
    left = x - PLAYER_HALF_WIDTH
    right = x + PLAYER_HALF_WIDTH
    top = y - PLAYER_HALF_HEIGHT
    bottom = y + PLAYER_HALF_HEIGHT

    if left < 0 or right > WIDTH or top < 0 or bottom > HEIGHT:
        return True

    if not collision_map:
        return False

    epsilon = 1e-6
    left_col = math.floor(left / TILE_SIZE)
    right_col = math.floor((right - epsilon) / TILE_SIZE)
    top_row = math.floor(top / TILE_SIZE)
    bottom_row = math.floor((bottom - epsilon) / TILE_SIZE)

    for row in range(top_row, bottom_row + 1):
        for col in range(left_col, right_col + 1):
            if (
                col < 0
                or col >= collision_map["width"]
                or row < 0
                or row >= collision_map["height"]
            ):
                return True

            index = row * collision_map["width"] + col

            if collision_map["data"][index] != 0:
                return True

    return False

@dataclass
class Player:
    id: int
    ws: WebSocket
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
    drain: float = 0.0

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
        return max(0.5, 1 - ((100 - self.durab) // 10) * 0.05)


@dataclass
class GameRoom:
    id: str
    players: dict[int, Player] = field(default_factory=dict)
    host_user_id: int | None = None
    started: bool = False
    started_at: float | None = None

    def clock(self, now=None):
        if not self.started or self.started_at is None:
            return {"status": "lobby", "phase": "lobby", "day": 0, "remaining": 0}
        elapsed = max(0, (time.time() if now is None else now) - self.started_at)
        cycle = DAY_SECONDS + NIGHT_SECONDS
        offset = elapsed % cycle
        return {
            "status": "running",
            "phase": "day" if offset < DAY_SECONDS else "night",
            "day": int(elapsed // cycle) + 1,
            "remaining": math.ceil((DAY_SECONDS if offset < DAY_SECONDS else cycle) - offset),
        }

    def vision(self, actor):
        distance = actor.visible * actor.factor
        if self.clock()["phase"] == "night" and actor.kind == "human":
            distance /= 2
        return distance

    def self_state(self, actor):
        return {
            "id": actor.id, "x": actor.x, "y": actor.y,
            "m_hp": actor.m_hp, "t_hp": actor.t_hp,
            "durab": actor.durab, "visible": actor.visible,
            "health": actor.health, "stamina": actor.stamina,
            "base_speed": actor.speed, "speed": actor.speed * actor.factor,
            "factor": actor.factor, "vision": self.vision(actor),
        }

    def info(self):
        host_id = next(
            (p.id for p in self.players.values()
             if p.user_id is not None and p.user_id == self.host_user_id),
            None,
        )
        return {
            "id": self.id,
            **self.clock(),
            "host_id": host_id,
            "host_user_id": self.host_user_id,
            "player_count": len(self.players),
        }


players: dict[int, Player] = {}
rooms: dict[str, GameRoom] = {}
room_lock = asyncio.Lock()
next_id = 1
room_started_at: dict[str, float] = {}


def room_from_record(record):
    started = record["status"] == "running"
    started_at = room_started_at.setdefault(record["id"], time.time()) if started else None
    return GameRoom(
        id=record["id"],
        players=players if record["id"] == "default" else {},
        host_user_id=record["host_user_id"],
        started=started,
        started_at=started_at,
    )


async def initialize_rooms():
    async with room_lock:
        if "default" not in rooms:
            record = await asyncio.to_thread(room_repo.ensure_default)
            rooms["default"] = room_from_record(record)


async def remove_player(room, player):
    async with room_lock:
        # Удаление из game_loop и finally может сработать для одного игрока.
        if room.players.get(player.id) is not player:
            return
        room.players.pop(player.id, None)

        if player.user_id == room.host_user_id and room.players:
            successor = next(iter(room.players.values()))
            try:
                await asyncio.to_thread(
                    room_repo.set_host, room.id, successor.user_id
                )
                room.host_user_id = successor.user_id
            except Exception:
                logger.exception("Cannot transfer host for room %s", room.id)

        # Удаляем только runtime-кеш. Запись комнаты в БД остаётся.
        if not room.players and room.id != "default":
            if rooms.get(room.id) is room:
                rooms.pop(room.id, None)


def spawn_position():
    cx, cy = WIDTH / 2, HEIGHT / 2
    res = (cx - 50, cy - 180)
    return res


def advance_player(player, dt):
    if player.health <= 0:
        return
    player.drain += max(0, dt)
    drained = int(player.drain // 10)
    if drained:
        player.stamina = max(0, player.stamina - drained)
        player.drain -= drained * 10
    movement_dt = min(max(0, dt), 0.1)
    speed = player.speed * player.factor
    steps = max(1, math.ceil(speed * movement_dt / MAX_MOVE_STEP))
    for _ in range(steps):
        new_x = player.x + player.dx * speed * movement_dt / steps
        if not is_wall(new_x, player.y):
            player.x = new_x
        new_y = player.y + player.dy * speed * movement_dt / steps
        if not is_wall(player.x, new_y):
            player.y = new_y
    player.x = min(max(player.x, PLAYER_HALF_WIDTH), WIDTH - PLAYER_HALF_WIDTH)
    player.y = min(max(player.y, PLAYER_HALF_HEIGHT), HEIGHT - PLAYER_HALF_HEIGHT)


async def game_loop():
    await initialize_rooms()
    last = time.monotonic()
    while True:
        await asyncio.sleep(1 / TICK_RATE)
        now = time.monotonic()
        dt = now - last
        last = now

        outgoing = []
        for room in list(rooms.values()):
            current = list(room.players.values())
            if not current:
                continue

            if room.started:
                for p in current:
                    advance_player(p, dt)

            state = {
                "type": "state",
                "players": [
                    {"id": p.id, "x": round(p.x, 1), "y": round(p.y, 1)}
                    for p in current
                ],
                "match": room.info(),
            }
            for p in current:
                outgoing.append((room, p, {**state, "self": room.self_state(p)}))

        if not outgoing:
            continue

        results = await asyncio.gather(
            *(p.ws.send_json(state) for room, p, state in outgoing),
            return_exceptions=True,
        )
        for (room, p, state), res in zip(outgoing, results):
            if isinstance(res, Exception):
                await remove_player(room, p)
                try:
                    await p.ws.close()
                except Exception:
                    pass


def _read_input(data) -> tuple[float, float]:
    try:
        dx = float(data["dx"])
        dy = float(data["dy"])
    except (KeyError, TypeError, ValueError):
        return 0.0, 0.0
    if not (math.isfinite(dx) and math.isfinite(dy)):
        return 0.0, 0.0
    length = math.hypot(dx, dy)
    if length > 1:
        dx, dy = dx / length, dy / length
    return dx, dy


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
        room = None
        player = None

        try:
            await initialize_rooms()
            create = ws.query_params.get("create") == "1"
            room_id = ws.query_params.get("room") or "default"

            if create and ws.query_params.get("room"):
                await reject_socket(ws, "Укажите create=1 или room, не оба параметра")
                return

            # Пользователь определяется серверной сессией, не query-параметром.
            user_id = ws.scope.get("session", {}).get("user_id")
            if create or room_id != "default":
                if not await asyncio.to_thread(room_repo.user_exists, user_id):
                    await reject_socket(ws, "Для отдельных партий войдите в аккаунт")
                    return
            else:
                # Старый /ws остаётся совместимым и допускает гостя.
                if not await asyncio.to_thread(room_repo.user_exists, user_id):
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
                    duplicate = user_id is not None and any(
                        p.user_id == user_id for p in room.players.values()
                    )
                    if not duplicate:
                        sx, sy = spawn_position()
                        player = Player(
                            id=next_id, ws=ws, x=sx, y=sy, user_id=user_id
                        )
                        next_id += 1
                        room.players[player.id] = player

            if room is None:
                await reject_socket(ws, "Партия не найдена")
                return
            if player is None:
                await reject_socket(ws, "Вы уже подключены к этой партии")
                return

            await ws.send_json({
                "type": "hello",
                "id": player.id,
                "x": player.x,
                "y": player.y,
                "world": {
                    "width": WIDTH, "height": HEIGHT,
                    "hitbox": {"width": PLAYER_HITBOX_WIDTH, "height": PLAYER_HITBOX_HEIGHT},
                },
                "self": room.self_state(player),
                "match": room.info(),
            })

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
                        allowed = (
                            user_id is not None and user_id == room.host_user_id
                            and room.players.get(player.id) is player
                        )
                        if allowed:
                            allowed = await asyncio.to_thread(
                                room_repo.start_room, room.id, user_id
                            )
                            if allowed:
                                if not room.started:
                                    room.started_at = time.time()
                                    room_started_at[room.id] = room.started_at
                                room.started = True
                    if not allowed:
                        await ws.send_json({
                            "type": "error",
                            "message": "Начать партию может только ведущий",
                        })
                elif action == "input":
                    player.dx, player.dy = _read_input(data)

        except WebSocketDisconnect:
            pass
        except Exception:
            logger.exception("Game WebSocket failed")
        finally:
            if player is not None:
                player.dx = player.dy = 0.0
                await remove_player(room, player)
            try:
                await ws.close()
            except Exception:
                pass