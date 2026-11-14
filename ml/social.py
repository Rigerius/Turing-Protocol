"""Короткие реакции на видимых людей. Это локальные рефлексы, не ответы LLM."""
import math
from collections import deque
from ml.movement import clear_segment


class SocialBehavior:
    def __init__(self):
        self.tracks = {}
        self.next_scan = 0
        self.mode = 'none'
        self.target_id = None
        self.until = 0
        self.cooldown = 0
        self.point = None
        self.center = None
        self.angle = 0
        self.omega = 0

    def near_object(self, world, x, y):
        c, r = int(x/world.tile), int(y/world.tile)
        return any(world.solid(c+dx,r+dy) for dx in range(-2,3) for dy in range(-2,3))

    def finish(self, now):
        self.mode = 'none'
        self.target_id = None
        self.cooldown = now+8

    def observe(self, room, actor, now):
        seen = {}
        for p in room.players.values():
            if p.kind != 'human' or p.id == actor.id:
                continue
            if math.hypot(p.x-actor.x,p.y-actor.y)>room.vision(actor):
                continue
            if not room.world.line_clear(actor.x,actor.y,p.x,p.y):
                continue
            seen[p.id] = p
            track = self.tracks.setdefault(p.id,deque(maxlen=18))
            track.append((now,p.x,p.y,actor.x,actor.y))
        for key in list(self.tracks):
            if key not in seen:
                del self.tracks[key]  # Do not track motion behind walls.
        return seen

    def circle_speed(self, track):
        if len(track)<8 or track[-1][0]-track[0][0]<1:
            return None
        # Detect turning in the person's trajectory, including a small circle nearby.
        points = [s[1:3] for s in track]
        vectors = [(b[0]-a[0],b[1]-a[1]) for a,b in zip(points,points[1:])]
        vectors = [(x,y) for x,y in vectors if math.hypot(x,y)>1]
        if len(vectors)<6:
            return None
        headings = [math.atan2(y,x) for x,y in vectors]
        turns = [math.atan2(math.sin(b-a),math.cos(b-a)) for a,b in zip(headings,headings[1:])]
        total = sum(turns)
        length = sum(math.hypot(x,y) for x,y in vectors)
        width = max(p[0] for p in points)-min(p[0] for p in points)
        height = max(p[1] for p in points)-min(p[1] for p in points)
        if length<35 or not 20<max(width,height)<220:
            return None
        if sum(abs(d)>.08 for d in turns)<4:
            return None  # One ordinary corner is not playful circling.
        if abs(total)<1.2 or abs(total)<.8*sum(abs(d) for d in turns):
            return None
        return max(-2.5,min(2.5,total/(track[-1][0]-track[0][0])))

    def update(self, room, actor, now, dt):
        if now>=self.next_scan:
            self.next_scan = now+.15
            seen = self.observe(room,actor,now)
            if self.mode != 'none':
                p = seen.get(self.target_id)
                if not p or now>=self.until:
                    self.finish(now)
                elif self.mode=='mirror':
                    recent = [s for s in self.tracks[p.id] if now-s[0]<.6]
                    if len(recent)>=3 and math.dist(recent[0][1:3],recent[-1][1:3])<4:
                        self.finish(now)
                elif self.mode in ('approach','wait'):
                    track = self.tracks[p.id]
                    if len(track)>=2 and math.dist(track[-1][1:3],self.stopped_at)>12:
                        self.finish(now)
            if self.mode=='none' and now>=self.cooldown:
                for player_id,p in seen.items():
                    track = self.tracks[player_id]
                    omega = self.circle_speed(track)
                    if omega is not None:
                        # A small loop in the same direction and at a similar angular tempo.
                        self.mode,self.target_id = 'mirror',player_id
                        self.center = (actor.x-24,actor.y)
                        self.angle,self.omega,self.until = 0,omega,now+4
                        break
                    recent = [s for s in track if now-s[0]<=1.5]
                    if len(recent)<8 or recent[-1][0]-recent[0][0]<1:
                        continue
                    if max(math.dist(recent[0][1:3],s[1:3]) for s in recent)>6:
                        continue
                    if not self.near_object(room.world,p.x,p.y):
                        continue
                    vx,vy = actor.x-p.x,actor.y-p.y
                    length = max(math.hypot(vx,vy),1)
                    point = (p.x+vx/length*42,p.y+vy/length*42)
                    others = [q for q in room.players.values() if q.id!=actor.id]
                    if not clear_segment(room.world,(actor.x,actor.y),point,others):
                        continue
                    self.mode,self.target_id,self.point = 'approach',player_id,point
                    self.stopped_at = (p.x,p.y)
                    self.until = now+6  # includes approaching; never follows indefinitely
                    break
        if self.mode=='none':
            return False
        actor.dx = actor.dy = 0
        if self.mode=='wait':
            return True
        if self.mode=='mirror':
            self.angle += self.omega*dt
            point = (self.center[0]+24*math.cos(self.angle),self.center[1]+24*math.sin(self.angle))
        else:
            point = self.point
        dx,dy = point[0]-actor.x,point[1]-actor.y
        distance = math.hypot(dx,dy)
        if distance<3 and self.mode=='approach':
            self.mode = 'wait'
            self.until = min(self.until,now+2.5)
            return True
        scale = max(distance,actor.speed*actor.factor*dt)
        if scale:
            actor.dx,actor.dy = dx/scale,dy/scale
        # Same collision path as human input; abort a reaction if the next step is unsafe.
        if not room.free(actor,actor.x+actor.dx*actor.speed*actor.factor*dt,actor.y+actor.dy*actor.speed*actor.factor*dt):
            self.finish(now)
            actor.dx = actor.dy = 0
        return True
