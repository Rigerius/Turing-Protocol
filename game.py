import asyncio
import math
import time
from dataclasses import dataclass
import json
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

# Настройки игры
WIDTH, HEIGHT = 5120, 3840
RADIUS = 16
SPEED = 200
TICK_RATE = 30
VIEW_W, VIEW_H = 1024, 768
collision_map = None
TILE_SIZE = 32

try:
    with open("static/map_1.json", "r") as f:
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
def is_wall(x, y, radius):
    if not collision_map:
        return False

    left_col = int((x - radius) // TILE_SIZE)
    right_col = int((x + radius) // TILE_SIZE)
    top_row = int((y - radius) // TILE_SIZE)
    bottom_row = int((y + radius) // TILE_SIZE)

    for col in range(left_col, right_col + 1):
        for row in range(top_row, bottom_row + 1):
            if col < 0 or col >= collision_map["width"] or row < 0 or row >= collision_map["height"]:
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


players: dict[int, Player] = {}
next_id = 1


def spawn_position():
    cx, cy = WIDTH / 2, HEIGHT / 2
    res = (cx - 50, cy)
    return res


async def game_loop():
    last = time.monotonic()
    while True:
        await asyncio.sleep(1 / TICK_RATE)
        now = time.monotonic()
        dt = now - last
        last = now

        current = list(players.values())
        for p in current:
            new_x = p.x + p.dx * SPEED * dt
            if not is_wall(new_x, p.y, RADIUS):
                p.x = new_x

            new_y = p.y + p.dy * SPEED * dt
            if not is_wall(p.x, new_y, RADIUS):
                p.y = new_y

            p.x = min(max(p.x, RADIUS), WIDTH - RADIUS)
            p.y = min(max(p.y, RADIUS), HEIGHT - RADIUS)

        if not current:
            continue

        state = {
            "type": "state",
            "players": [
                {"id": p.id, "x": round(p.x, 1), "y": round(p.y, 1)}
                for p in current
            ],
        }

        results = await asyncio.gather(
            *(p.ws.send_json(state) for p in current),
            return_exceptions=True,
        )
        for p, res in zip(current, results):
            if isinstance(res, Exception):
                players.pop(p.id, None)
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


def setup_game(app: FastAPI):
    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        global next_id
        await ws.accept()

        sx, sy = spawn_position()
        player = Player(id=next_id, ws=ws, x=sx, y=sy)
        next_id += 1
        players[player.id] = player

        try:
            await ws.send_json({
                "type": "hello",
                "id": player.id,
                "x": player.x,
                "y": player.y,
                "world": {
                    "width": WIDTH,
                    "height": HEIGHT,
                    "radius": RADIUS,
                },
            })

            while True:
                try:
                    data = await ws.receive_json()
                except ValueError:
                    continue
                if not isinstance(data, dict):
                    continue

                player.dx, player.dy = _read_input(data)

        except WebSocketDisconnect:
            pass
        except Exception as e:
            print(e)
        finally:
            player.dx = 0.0
            player.dy = 0.0
            players.pop(player.id, None)
            try:
                await ws.close()
            except Exception:
                pass