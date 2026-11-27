"""Наблюдение за AFK. Решение подходить принимает модель, не этот класс."""

import math
import random
import time


class SocialBehavior:
    def __init__(self):
        self.observed = {}
        self.target = None
        self.origin = None
        self.wait_until = 0
        self.approach_until = 0
        self.cooldown = {}

    def observe(self, players, now):
        visible = {p["id"] for p in players}
        for pid in list(self.observed):
            if pid not in visible:
                self.observed.pop(pid)
        for p in players:
            if p.get("kind") != "human" or p["health"] <= 0:
                continue
            old = self.observed.get(p["id"])
            if not old or math.dist(old[:2], (p["x"], p["y"])) > 10:
                self.observed[p["id"]] = (p["x"], p["y"], now)

    def afk(self, pid, now):
        return (
            pid in self.observed
            and now - self.observed[pid][2] >= 6
            and now > self.cooldown.get(pid, 0)
        )

    def begin(self, target, now):
        self.target = target["id"]
        self.origin = (target["x"], target["y"])
        self.approach_until = now + 15
        self.wait_until = 0

    def done(self, target, position, now):
        if self.target is None:
            return True
        done = (
            not target
            or math.dist(self.origin, (target["x"], target["y"])) > 15
            or now > self.approach_until
        )
        if target and math.dist(position, (target["x"], target["y"])) < 65:
            if not self.wait_until:
                self.wait_until = now + random.uniform(2, 6)
            done = done or now >= self.wait_until
        if done:
            self.cooldown[self.target] = now + random.uniform(20, 40)
            self.target = None
        return done
