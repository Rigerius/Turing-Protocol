"""Four-way A*: map knowledge is geometry, never hidden player coordinates."""

import heapq
import math


class Navigator:
    def __init__(self, world):
        self.world = world
        self.cols = world["cols"]
        self.rows = world["rows"]
        self.tile = world["tile_size"]
        self.walls = world["walls"]
        self.visits = {}
        self.hitbox_width = world["hitbox"]["width"]
        self.hitbox_height = world["hitbox"]["height"]

    def cell(self, x, y):
        return int(x // self.tile), int(y // self.tile)

    def center(self, cell):
        return (cell[0] + 0.5) * self.tile, (cell[1] + 0.5) * self.tile

    def free(self, cell):
        x, y = self.center(cell)
        left, right = x-self.hitbox_width/2, x+self.hitbox_width/2
        top, bottom = y-self.hitbox_height/2, y+self.hitbox_height/2
        if left < 0 or top < 0 or right > self.cols*self.tile or bottom > self.rows*self.tile:
            return False
        epsilon = 1e-6
        return not any(
            self.walls[r*self.cols+c]
            for r in range(math.floor(top/self.tile), math.floor((bottom-epsilon)/self.tile)+1)
            for c in range(math.floor(left/self.tile), math.floor((right-epsilon)/self.tile)+1)
        )

    def occupied_cells(self, players):
        occupied = set()
        for p in players:
            left = math.floor((p["x"]-self.hitbox_width)/self.tile-.5)
            right = math.ceil((p["x"]+self.hitbox_width)/self.tile-.5)
            top = math.floor((p["y"]-self.hitbox_height)/self.tile-.5)
            bottom = math.ceil((p["y"]+self.hitbox_height)/self.tile-.5)
            for r in range(max(0,top), min(self.rows-1,bottom)+1):
                for c in range(max(0,left), min(self.cols-1,right)+1):
                    x,y = self.center((c,r))
                    if (abs(x-p["x"]) < self.hitbox_width
                            and abs(y-p["y"]) < self.hitbox_height):
                        occupied.add((c,r))
        return occupied

    def neighbours(self, cell):
        c, r = cell
        return [
            p for p in ((c - 1, r), (c + 1, r), (c, r - 1), (c, r + 1)) if self.free(p)
        ]

    def route(self, start, goal, blocked=()):
        if not self.free(start) or not self.free(goal):
            return []
        blocked = set(blocked) - {start}
        frontier = [(0, start)]
        cost = {start: 0}
        prev = {start: None}
        while frontier:
            _, cell = heapq.heappop(frontier)
            if cell == goal:
                path = []
                while cell is not None:
                    path.append(cell)
                    cell = prev[cell]
                return path[::-1]
            for nxt in self.neighbours(cell):
                if nxt in blocked:
                    continue
                score = cost[cell] + 1
                if score < cost.get(nxt, math.inf):
                    cost[nxt] = score
                    prev[nxt] = cell
                    heapq.heappush(
                        frontier,
                        (score + abs(nxt[0] - goal[0]) + abs(nxt[1] - goal[1]), nxt),
                    )
        return []

    def candidates(self, start, seed=0):
        # Reachable room-like waypoints spread across the map; least visited first.
        result = []
        for r in range(5, self.rows, 7):
            for c in range(5, self.cols, 7):
                cell = c, r
                if cell != start and self.free(cell):
                    result.append(cell)
        result.sort(
            key=lambda p: (
                self.visits.get(p, 0),
                -abs(p[0] - start[0]) - abs(p[1] - start[1]),
                (p[0] * 13 + p[1] * 7 + seed) % 17,
            )
        )
        return [p for p in result if self.route(start, p)][:8]
