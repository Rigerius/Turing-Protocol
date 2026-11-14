import json
import math
from collections import deque
from pathlib import Path

MAP_PATH = Path(__file__).resolve().parent / "static/map_2.json"
PLAYER_HITBOX_WIDTH = 36
PLAYER_HITBOX_HEIGHT = 10
PLAYER_HALF_WIDTH = PLAYER_HITBOX_WIDTH / 2
PLAYER_HALF_HEIGHT = PLAYER_HITBOX_HEIGHT / 2


def actors_overlap(x, y, other_x, other_y):
    return (abs(x - other_x) < PLAYER_HITBOX_WIDTH
            and abs(y - other_y) < PLAYER_HITBOX_HEIGHT)


class World:
    def __init__(self, path=MAP_PATH):
        self.map = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        self.cols, self.rows = self.map["width"], self.map["height"]
        self.tile = self.map["tilewidth"]
        if self.cols <= 0 or self.rows <= 0 or self.tile <= 0:
            raise ValueError("Invalid map dimensions")
        if self.tile != self.map["tileheight"]:
            raise ValueError("Only square tiles are supported")
        layers = {layer["name"]: layer for layer in self.map["layers"]
                  if layer.get("type") == "tilelayer"}
        if "walls" not in layers:
            raise ValueError("Map must contain the walls tile layer")
        self.walls = layers["walls"]["data"]
        if len(self.walls) != self.cols * self.rows:
            raise ValueError("Invalid walls layer size")
        self.width, self.height = self.cols * self.tile, self.rows * self.tile

        # Без spawn_cell используем район прежнего спавна текущей игры.
        anchor = self.map.get("spawn_cell", [
            int((self.width / 2 - 50) // self.tile),
            int((self.height / 2 - 180) // self.tile),
        ])
        cells = [(c, r) for r in range(self.rows) for c in range(self.cols)]
        cells.sort(key=lambda cell: (cell[0] - anchor[0])**2 + (cell[1] - anchor[1])**2)
        self._spawn_cell = next((cell for cell in cells
                                 if not self.blocked(*self.center(cell))), None)
        if self._spawn_cell is None:
            raise ValueError("No free spawn cell")
        self._reachable = self._reachable_cells(self._spawn_cell)
        self.map["spawn_cell"] = list(self._spawn_cell)

        # В старой карте может не быть целей для Bot. JSON на диске не меняем.
        if not self.map.get("waypoints"):
            candidates = sorted(self._reachable, key=lambda cell: (cell[1], cell[0]))
            candidates = [cell for cell in candidates if cell != self._spawn_cell]
            step = max(1, math.ceil(len(candidates) / 32))
            self.map["waypoints"] = [list(cell) for cell in candidates[::step]]
        else:
            for cell in self.map["waypoints"]:
                if (not isinstance(cell, (list, tuple)) or len(cell) != 2
                        or any(type(value) is not int for value in cell)
                        or tuple(cell) not in self._reachable):
                    raise ValueError(f"Invalid or unreachable waypoint: {cell!r}")

    def center(self, cell):
        return (cell[0] + 0.5) * self.tile, (cell[1] + 0.5) * self.tile

    def solid(self, col, row):
        return not (0 <= col < self.cols and 0 <= row < self.rows) or bool(
            self.walls[row * self.cols + col]
        )

    def blocked(self, x, y):
        if not math.isfinite(x) or not math.isfinite(y):
            return True
        left, right = x - PLAYER_HALF_WIDTH, x + PLAYER_HALF_WIDTH
        top, bottom = y - PLAYER_HALF_HEIGHT, y + PLAYER_HALF_HEIGHT
        if left < 0 or right > self.width or top < 0 or bottom > self.height:
            return True
        epsilon = 1e-6
        return any(self.solid(col, row)
                   for row in range(math.floor(top / self.tile),
                                    math.floor((bottom - epsilon) / self.tile) + 1)
                   for col in range(math.floor(left / self.tile),
                                    math.floor((right - epsilon) / self.tile) + 1))

    def _reachable_cells(self, start):
        seen = {start}
        queue = deque([start])
        while queue:
            c, r = queue.popleft()
            for cell in ((c+1, r), (c-1, r), (c, r+1), (c, r-1)):
                if cell not in seen and not self.blocked(*self.center(cell)):
                    # Проверяем не только центр, но и переход всем хитбоксом.
                    x, y = self.center((c, r))
                    tx, ty = self.center(cell)
                    steps = max(1, math.ceil(self.tile / 4))
                    if any(self.blocked(x+(tx-x)*i/steps, y+(ty-y)*i/steps)
                           for i in range(1, steps+1)):
                        continue
                    seen.add(cell)
                    queue.append(cell)
        return seen

    def line_clear(self, x, y, tx, ty):
        # Grid traversal: every crossed tile is checked, even at diagonal corners.
        col, row = int(x // self.tile), int(y // self.tile)
        end_col, end_row = int(tx // self.tile), int(ty // self.tile)
        dx, dy = tx - x, ty - y
        sx, sy = (1 if dx > 0 else -1), (1 if dy > 0 else -1)
        delta_x = self.tile / abs(dx) if dx else math.inf
        delta_y = self.tile / abs(dy) if dy else math.inf
        max_x = ((col + (dx > 0)) * self.tile - x) / dx if dx else math.inf
        max_y = ((row + (dy > 0)) * self.tile - y) / dy if dy else math.inf
        while True:
            if self.solid(col, row):
                return False
            if (col, row) == (end_col, end_row):
                return True
            if abs(max_x - max_y) < 1e-10:
                if self.solid(col + sx, row) or self.solid(col, row + sy):
                    return False
                col += sx
                row += sy
                max_x += delta_x
                max_y += delta_y
            elif max_x < max_y:
                col += sx
                max_x += delta_x
            else:
                row += sy
                max_y += delta_y

    def spawn(self, actors=()):
        actors = tuple(actors)
        ac, ar = self._spawn_cell
        cells = sorted(self._reachable,
                       key=lambda cell: ((cell[0]-ac)**2 + (cell[1]-ar)**2,
                                         cell[1], cell[0]))
        for cell in cells:
            x, y = self.center(cell)
            if not self.blocked(x, y) and all(
                not actors_overlap(x, y, actor.x, actor.y) for actor in actors
            ):
                return x, y
        raise ValueError("No free spawn")

    def public(self):
        return {
            "width": self.width, "height": self.height,
            "hitbox": {"width": PLAYER_HITBOX_WIDTH, "height": PLAYER_HITBOX_HEIGHT},
            "tile_size": self.tile, "cols": self.cols, "rows": self.rows,
            "walls": list(self.walls),
        }