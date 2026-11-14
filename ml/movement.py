"""Поиск маршрута и его сглаживание. Решение, куда идти, принимает LLM."""

import heapq
import math

from map_utils import (
    PLAYER_HITBOX_WIDTH,
    PLAYER_HITBOX_HEIGHT,
    actors_overlap,
)


def route(world, start, goal, occupied=(), others=()):
    queue = [(0, start)]
    costs, parent = {start: 0}, {}
    blocked = set(occupied) - {start}
    if goal in blocked:
        return []
    # The map is fixed: cache geometric edges, but never cache moving people.
    if not hasattr(world, '_nav_edges'):
        world._nav_edges = {}
    others = tuple(others)

    while queue:
        _, cell = heapq.heappop(queue)

        if cell == goal:
            result = []

            while cell != start:
                result.append(cell)
                cell = parent[cell]

            return result[::-1]

        x, y = cell

        for nxt in (
            (x + 1, y),
            (x - 1, y),
            (x, y + 1),
            (x, y - 1),
        ):
            if world.solid(*nxt) or nxt in blocked:
                continue

            a, b = world.center(cell), world.center(nxt)
            edge = (cell, nxt)
            if edge not in world._nav_edges:
                world._nav_edges[edge] = clear_segment(world, a, b)
                world._nav_edges[(nxt, cell)] = world._nav_edges[edge]
            static_clear = world._nav_edges[edge]
            if not static_clear:
                continue
            if others and not clear_segment(world, a, b, others, check_walls=False):
                continue

            cost = costs[cell] + 1

            if cost < costs.get(nxt, math.inf):
                costs[nxt], parent[nxt] = cost, cell

                heapq.heappush(
                    queue,
                    (
                        cost
                        + abs(nxt[0] - goal[0])
                        + abs(nxt[1] - goal[1]),
                        nxt,
                    ),
                )

    return []


def clear_segment(world, start, end, others=(), check_walls=True):
    """Проверяем весь хитбокс, не срезая углы стен."""
    left = min(start[0], end[0]) - PLAYER_HITBOX_WIDTH
    right = max(start[0], end[0]) + PLAYER_HITBOX_WIDTH
    top = min(start[1], end[1]) - PLAYER_HITBOX_HEIGHT
    bottom = max(start[1], end[1]) + PLAYER_HITBOX_HEIGHT

    others = [
        p for p in others
        if left <= p.x <= right and top <= p.y <= bottom
    ]

    if not check_walls and not others:
        return True

    steps = max(1, math.ceil(math.dist(start, end) / 4))

    for i in range(1, steps + 1):
        x = start[0] + (end[0] - start[0]) * i / steps
        y = start[1] + (end[1] - start[1]) * i / steps

        if check_walls and world.blocked(x, y):
            return False

        if any(
            actors_overlap(x, y, p.x, p.y)
            for p in others
        ):
            return False

    return True


def smooth(world, start, cells, others=()):
    points = [
        ((x + .5) * world.tile, (y + .5) * world.tile)
        for x, y in cells
    ]
    result = []

    while points:
        index = next(
            (
                i
                for i in range(len(points) - 1, -1, -1)
                if clear_segment(world, start, points[i], others)
            ),
            None,
        )

        if index is None:
            return []

        start = points[index]
        result.append(start)
        points = points[index + 1:]

    return result