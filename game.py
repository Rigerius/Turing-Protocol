import asyncio
import math
import time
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
    visible: int = 150
    speed: int = 200
    user_id: int | None = None


@dataclass
class GameRoom:
    id: str
    players: dict[int, Player] = field(default_factory=dict)
    host_user_id: int | None = None
    started: bool = False

    def info(self):
        host_id = next(
            (p.id for p in self.players.values()
             if p.user_id is not None and p.user_id == self.host_user_id),
            None,
        )
        return {
            "id": self.id,
            "status": "running" if self.started else "lobby",
            "host_id": host_id,
            "host_user_id": self.host_user_id,
            "player_count": len(self.players),
        }


players: dict[int, Player] = {}
rooms: dict[str, GameRoom] = {}
room_lock = asyncio.Lock()
next_id = 1


def room_from_record(record):
    return GameRoom(
        id=record["id"],
        players=players if record["id"] == "default" else {},
        host_user_id=record["host_user_id"],
        started=record["status"] == "running",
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
                    new_x = p.x + p.dx * SPEED * dt
                    if not is_wall(new_x, p.y):
                        p.x = new_x

                    new_y = p.y + p.dy * SPEED * dt
                    if not is_wall(p.x, new_y):
                        p.y = new_y

                    p.x = min(max(p.x, PLAYER_HALF_WIDTH), WIDTH - PLAYER_HALF_WIDTH)
                    p.y = min(max(p.y, PLAYER_HALF_HEIGHT), HEIGHT - PLAYER_HALF_HEIGHT)

            state = {
                "type": "state",
                "players": [
                    {"id": p.id, "x": round(p.x, 1), "y": round(p.y, 1)}
                    for p in current
                ],
                "match": room.info(),
            }
            outgoing.extend((room, p, state) for p in current)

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
                    "width": WIDTH,
                    "height": HEIGHT,
                    "hitbox": {
                        "width": PLAYER_HITBOX_WIDTH,
                        "height": PLAYER_HITBOX_HEIGHT,
                    },
                },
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