import asyncio
import math
import time
from dataclasses import dataclass

from fastapi import FastAPI, WebSocket, WebSocketDisconnect

# ---------- Настройки игры ----------
WIDTH, HEIGHT = 5120, 3840
RADIUS = 20
SPEED = 250
TICK_RATE = 30

VIEW_W, VIEW_H = 1024, 768   # внутреннее разрешение canvas, согласовано с game.js


@dataclass
class Player:
    id: int
    ws: WebSocket
    x: float
    y: float
    dx: float = 0.0
    dy: float = 0.0


players: dict[int, Player] = {}
next_id = 1


def spawn_position(player_id: int) -> tuple[float, float]:
    cx, cy = WIDTH / 2, HEIGHT / 2
    col = (player_id - 1) % 5 - 2
    row = ((player_id - 1) // 5) % 5 - 2
    return cx + col * 90, cy + row * 90


async def game_loop():
    last = time.monotonic()
    while True:
        await asyncio.sleep(1 / TICK_RATE)
        now = time.monotonic()
        dt = now - last
        last = now

        current = list(players.values())
        for p in current:
            p.x = min(max(p.x + p.dx * SPEED * dt, RADIUS), WIDTH - RADIUS)
            p.y = min(max(p.y + p.dy * SPEED * dt, RADIUS), HEIGHT - RADIUS)

        if not current:
            continue

        state = {
            "type": "state",
            "players": [
                {"id": p.id, "x": round(p.x, 1), "y": round(p.y, 1)}
                for p in current
            ],
        }
        await asyncio.gather(
            *(p.ws.send_json(state) for p in current),
            return_exceptions=True,
        )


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
    """Регистрирует ТОЛЬКО WebSocket. Страница /game — в app.py, чтобы Jinja2 рендерил шаблон."""

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        global next_id
        await ws.accept()

        sx, sy = spawn_position(next_id)
        player = Player(id=next_id, ws=ws, x=sx, y=sy)
        next_id += 1
        players[player.id] = player

        await ws.send_json({
            "type": "hello",
            "id": player.id,
            "world": {"width": WIDTH, "height": HEIGHT, "radius": RADIUS},
        })

        try:
            while True:
                try:
                    data = await ws.receive_json()
                except ValueError:
                    continue
                player.dx, player.dy = _read_input(data)
        except WebSocketDisconnect:
            pass
        finally:
            players.pop(player.id, None)