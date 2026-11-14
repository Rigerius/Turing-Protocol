"""Память агента и выполнение цели, полученной от Ollama.
Без ответа модели новая стратегическая цель не придумывается локальным ботом.
"""
import math
from ml.movement import route, smooth, clear_segment
from ml.social import SocialBehavior
from map_utils import PLAYER_HITBOX_WIDTH, PLAYER_HITBOX_HEIGHT, actors_overlap


class Bot:
    def __init__(self, world, seed):
        self.world = world
        self.path = []
        self.goal = None
        self.reason = "Ожидает решение модели"
        self.status = "waiting"
        self.last_error = ""
        self.next_request = 0
        self.last_decision = 0
        self.latency_ms = None
        self.decisions = 0
        self.visits = {}
        self.history = []
        self.targets = [tuple(p) for p in world.map['waypoints']]
        self.next_check = 0
        self.last_position = None
        self.pause_until = 0
        self.generation = 0
        self.pending_goal = None
        self.social = SocialBehavior()
        self.blocked_checks = 0
        self.was_social = False

    def route(self, start, goal, occupied=(), others=()):
        return route(self.world,start,goal,occupied,others)

    def plan(self, room, actor):
        t = self.world.tile
        start = (int(actor.x//t),int(actor.y//t))
        others = [p for p in room.players.values() if p.id != actor.id]
        occupied = set()
        reach_x = math.ceil(PLAYER_HITBOX_WIDTH/t)
        reach_y = math.ceil(PLAYER_HITBOX_HEIGHT/t)
        for p in others:
            c,r = int(p.x//t),int(p.y//t)
            for dx in range(-reach_x,reach_x+1):
                for dy in range(-reach_y,reach_y+1):
                    cell = (c+dx,r+dy)
                    x,y = self.world.center(cell)
                    if actors_overlap(x,y,p.x,p.y):
                        occupied.add(cell)
        gx,gy = self.goal
        nearby = [(gx+dx,gy+dy) for dx in range(-2,3) for dy in range(-2,3)]
        nearby.sort(key=lambda c:(c[0]-gx)**2+(c[1]-gy)**2)
        destination = next((c for c in nearby if c not in occupied
                            and not self.world.blocked(*self.world.center(c))),None)
        # Connect the exact feet position to a clear grid node. Snapping to the
        # current cell center can pin a character between nearby players.
        entries = [(start[0]+dx,start[1]+dy) for dx in range(-2,3) for dy in range(-2,3)]
        entries.sort(key=lambda c:math.dist((actor.x,actor.y),self.world.center(c)))
        entry = next((c for c in entries if c not in occupied and
                      clear_segment(self.world,(actor.x,actor.y),self.world.center(c),others)),None)
        cells = self.route(entry,destination,occupied,others) if entry is not None and destination is not None else []
        self.path = []
        if entry is not None and destination is not None and (cells or entry == destination):
            self.path = smooth(self.world,(actor.x,actor.y),[entry]+cells,others)
        if not self.path:
            # A crowd can block all cell centers while leaving a horizontal or
            # vertical exit. Make a short safe sidestep, then replan the same goal.
            points = [(actor.x+dx*t,actor.y+dy*t)
                      for dx,dy in ((-1,0),(1,0),(0,-1),(0,1),(-2,0),(2,0),(0,-2),(0,2))]
            points = [p for p in points if clear_segment(self.world,(actor.x,actor.y),p,others)]
            if points:
                point = min(points,key=lambda p:math.dist(p,self.world.center(self.goal)))
                self.path = [point]

    def activate(self, room, actor, goal, reason):
        self.goal, self.reason = goal, reason
        self.visits[goal] = self.visits.get(goal,0)+1
        self.history = (self.history+[list(goal)])[-4:]
        self.plan(room,actor)

    def apply_decision(self, room, actor, goal, reason, now, latency_ms):
        self.last_decision, self.latency_ms = now, latency_ms
        self.decisions += 1
        self.status, self.last_error = "ready", ""
        if self.goal is None or (not self.path and self.social.mode=='none'):
            self.activate(room,actor,goal,reason)
        else:
            self.pending_goal = (goal,reason)

    def remaining_seconds(self, actor):
        points = [(actor.x,actor.y)]+self.path
        length = sum(math.dist(a,b) for a,b in zip(points,points[1:]))
        return length/max(1,actor.speed*actor.factor)

    def update(self, room, actor, now, dt=1/30):
        actor.last_input = now
        actor.dx = actor.dy = 0
        if self.social.update(room,actor,now,dt):
            self.was_social = True
            return
        if self.was_social:
            self.was_social = False
            if self.goal is not None:
                self.plan(room,actor)
        if not self.goal or now < self.pause_until:
            return
        if now >= self.next_check:
            self.next_check = now+.6+(abs(actor.id)%7)*.03
            position = (actor.x,actor.y)
            if self.path and self.last_position and math.dist(position,self.last_position)<4:
                self.blocked_checks += 1
                if self.blocked_checks>=3 and self.pending_goal is not None:
                    goal,reason = self.pending_goal
                    self.pending_goal = None
                    self.activate(room,actor,goal,reason)
                    self.blocked_checks = 0
                else:
                    self.plan(room,actor)
            elif not self.path and math.dist(position,self.world.center(self.goal))>12:
                self.plan(room,actor)
            if self.last_position and math.dist(position,self.last_position)>=4:
                self.blocked_checks = 0
            self.last_position = position
        while self.path and math.dist((actor.x,actor.y),self.path[0])<2:
            self.path.pop(0)
        if not self.path and self.pending_goal is not None:
            goal,reason = self.pending_goal
            self.pending_goal = None
            self.activate(room,actor,goal,reason)
            self.next_request = min(self.next_request,now)
        if not self.path:
            return
        x,y = self.path[0]
        dx,dy = x-actor.x,y-actor.y
        distance = math.hypot(dx,dy)
        step = max(distance,actor.speed*actor.factor*dt)
        actor.dx,actor.dy = dx/step,dy/step
