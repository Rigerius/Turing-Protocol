"""Один агент: наблюдение, кандидаты модели, маршрут и выполнение решения."""

import math
import random
import time
from types import SimpleNamespace
from ml.movement import route, smooth, clear_segment
from ml.social import SocialBehavior


class Bot:
    def __init__(self, world):
        self.world = world.fork()
        self.state = None
        self.path = []
        self.current = None
        self.pending = []
        self.social = SocialBehavior()
        self.visits = {}
        self.history = []
        self.last_plan = 0
        self.last_position = None
        self.stuck = 0
        self.failed_plans = 0
        self.memory = []
        self.reason = "Ожидает модель"
        self.latency = 4
        self.outbox = []
        self.last_chat = -100
        self.last_fallback = 0
        self.last_strike = -100
        self.last_damage = -100
        self.hurt_by = None
        self.blocked_goals = {}
        self.last_threat = None
        self.urgent = True
        self.model_at = -100
        self.pause_until = 0
        self.retreat_until = 0
        self.cover_until = 0
        self.cover_enemies = []
        self.seen_speech = set()
        self.facing = None
        self.last_seen = {}
        self.fled_damage_at = -100
        self.next_shelter_visit = 0
        self.next_pickup_at = 0
        self.pickup_ready_at = None
        self.last_food = -100
        self.known_items = {}
        self.last_door_state = None

    def observe(self, state):
        opened=frozenset(d["lock"] for d in state.get("doors",[]) if d["open"])
        if opened != self.last_door_state:
            self.world.set_open_doors(opened)
            self.last_door_state=opened
            self.path=[]
            self.last_plan=0
        for item in state.get("items",[]): self.known_items[item["id"]]=dict(item)
        for ident,item in list(self.known_items.items()):
            if math.dist((state["self"]["x"],state["self"]["y"]),(item["x"],item["y"]))<96 and not any(i["id"]==ident for i in state["items"]):
                del self.known_items[ident]
        if any(m.get("id") not in self.seen_speech for m in state.get("messages",[])): self.urgent=True
        if self.state and state["self"]["health"] < self.state["self"]["health"]:
            self.last_damage = time.monotonic()
            self.hurt_by = state["self"].get("attacker")
            self.urgent = True
            self.pending = []
        if self.state and self.state["match"]["phase"] != state["match"]["phase"]:
            self.urgent = True
            self.current = None
            self.pending = []
            self.path = []
            self.outbox = []
        now = time.monotonic()
        previous_phase = self.state["match"]["phase"] if self.state else None
        for q in state["players"]:
            if q.get("kind") == "human" and q["health"] > 0 and not q.get("escaped"):
                self.last_seen[q["id"]] = (q["x"],q["y"],now)
        self.last_seen = {k:v for k,v in self.last_seen.items() if now-v[2]<6}
        self.state = state
        self.social.observe(state["players"], time.monotonic())
        threats = tuple(q["id"] for q in state["players"] if q.get("kind") == "human" and q["health"] > 0 and not q.get("escaped"))
        if threats != self.last_threat:
            self.urgent = True
            self.last_threat = threats

    def wants(self,item):
        p=self.state["self"];kind=item["kind"]
        inventory=p["inventory"]
        count=sum(i.get("count",1) for i in inventory if i["kind"]==kind)
        limits={"food":3 if p.get("stamina",100)<60 else 2,"water":3,"medkit":1,"bandage":2 if p["health"]<70 else 1,"knife":1,"armor":0,"key":1,"keycard":3}
        if kind=="keycard" and (item.get("door") in self.world.opened_doors or any(i.get("door")==item.get("door") for i in inventory)):return False
        room=len(inventory)<6 or kind in ("food","water","medkit","bandage") and any(i["kind"]==kind and i.get("count",1)<3 for i in inventory)
        return room and count<limits.get(kind,0)

    def door_candidate(self):
        p=self.state["self"]
        cards={i.get("door") for i in p["inventory"] if i["kind"]=="keycard"}
        choices=[]
        for d in self.state.get("doors",[]):
            if d["open"] or d["lock"] not in cards:continue
            x,y,w,h=d["x"],d["y"],d["w"],d["h"]
            points=[(x-48,y+h/2),(x+w+48,y+h/2),(x+w/2,y-48),(x+w/2,y+h+48)]
            for px,py in points:
                if not self.world.blocked(px,py):choices.append({"action":"open","id":d["lock"],"x":px,"y":py})
        return min(choices,key=lambda c:math.dist((p["x"],p["y"]),(c["x"],c["y"])),default=None)

    def candidates(self):
        s = self.state
        p = s["self"]
        position = (p["x"], p["y"])
        now = time.monotonic()
        phase = s["match"]["phase"]
        social = []
        nearby = [q for q in s["players"] if q.get("kind")=="human" and q["health"]>0 and not q.get("escaped")]
        fresh = [m for m in s.get("messages",[]) if m.get("id") not in self.seen_speech]
        if phase in ("day","night") and nearby and fresh and now-self.last_chat>10:
            social.append({"action":"say","context":fresh[-1]["text"]})
        if phase=="day" and nearby and not fresh and now-self.last_chat>30:
            social.append({"action":"say","context":"Можно коротко сказать соседям о поиске припасов или двери. Только наблюдаемые факты."})
        if phase == "day":
            social.append({"action":"wait","seconds":random.randint(1,3)})
        points = [tuple(c) for c in self.world.map["waypoints"]]
        points.sort(
            key=lambda c: (
                self.visits.get(c, 0),
                math.dist(position, self.world.center(c)),
            )
        )
        result = []
        for c in points:
            if math.dist(position, self.world.center(c)) < 100 or self.blocked_goals.get(c,0) > now:
                continue
            candidate = {
                "action": "move",
                "x": self.world.center(c)[0],
                "y": self.world.center(c)[1],
            }
            if (self.current and candidate == self.current) or any(
                candidate == q[0] for q in self.pending
            ):
                continue
            result.append(candidate)
            if len(result) == 5:
                break
        for item in s["items"]:
            if now < self.next_pickup_at:
                continue
            if self.wants(item):
                result.append({"action":"pickup",**item})
        door=self.door_candidate()
        if door: result.insert(0,door)
        can_attack = phase == "night" and now>=self.retreat_until
        for other in s["players"]:
            if (
                other.get("kind") != "human"
                or other["health"] <= 0
                or other.get("escaped")
            ):
                continue
            if can_attack:
                result.append(
                    {
                        "action": "attack",
                        "target": other["id"],
                        "x": other["x"],
                        "y": other["y"],
                        "health": other["health"],
                    }
                )
            if phase == "day" and self.social.afk(other["id"], now):
                result.append(
                    {
                        "action": "approach",
                        "target": other["id"],
                        "x": other["x"],
                        "y": other["y"],
                    }
                )
        if now - self.last_damage < 10:
            enemy = next((q for q in s["players"] if q["id"] == self.hurt_by), None)
            if enemy:
                escapes = sorted(points, key=lambda c: math.dist(self.world.center(c),(enemy["x"],enemy["y"])) - math.dist(position,self.world.center(c)), reverse=True)
                for c in escapes[:2]:
                    x,y = self.world.center(c)
                    result.insert(0, {"action":"flee", "x":x, "y":y, "from":enemy["id"]})
        for shelter in s.get("shelters",[]):
            if phase != "day" or shelter["sprite"] != "locker": continue
            obj=next(o for o in self.world.map["props"] if o["id"]==shelter["id"])
            x,y=obj["access"]
            if math.dist(position,(x,y))<200:
                result.append({"action":"inspect","id":obj["id"],"x":x,"y":y})
        # Combat candidates must not disappear behind the item limit.
        result.sort(key=lambda a: 0 if a["action"] in ("attack", "flee") else 1)
        return result[:22] + social

    def plan(self):
        p = self.state["self"]
        goal = self.current
        if not goal or "x" not in goal:
            self.path = []
            return
        others = [
            SimpleNamespace(**q)
            for q in self.state["players"]
            if q["id"] != p["id"] and q["health"] > 0 and not q.get("escaped")
        ]
        start = (int(p["x"] // 32), int(p["y"] // 32))
        end = (int(goal["x"] // 32), int(goal["y"] // 32))
        entries = sorted(
            [(start[0] + x, start[1] + y) for x in range(-2, 3) for y in range(-2, 3)],
            key=lambda c: math.dist((p["x"], p["y"]), self.world.center(c)),
        )
        entry = next(
            (
                c
                for c in entries
                if not self.world.solid(*c)
                and clear_segment(
                    self.world, (p["x"], p["y"]), self.world.center(c), others
                )
            ),
            None,
        )
        ends = sorted(
            [(end[0] + x, end[1] + y) for x in range(-2, 3) for y in range(-2, 3)],
            key=lambda c: math.dist((goal["x"], goal["y"]), self.world.center(c)),
        )
        end = next(
            (
                c
                for c in ends
                if not self.world.solid(*c)
                and all(
                    math.dist(self.world.center(c), (q.x, q.y)) > 30 for q in others
                )
            ),
            None,
        )
        if entry is None or end is None:
            self.path = []
            self.failed_plans += 1
            self.last_plan = time.monotonic()
            return
        cells = route(self.world, entry, end, others=others)
        self.path = (
            smooth(self.world, (p["x"], p["y"]), [entry] + cells, others)
            if cells or entry == end
            else []
        )
        self.failed_plans = 0 if self.path else self.failed_plans + 1
        self.last_plan = time.monotonic()

    def activate(self, decision, reason):
        self.current = dict(decision)
        self.pickup_ready_at = None
        self.reason = reason
        self.path = []
        if "x" in decision:
            cell = (int(decision["x"] // 32), int(decision["y"] // 32))
            self.visits[cell] = self.visits.get(cell, 0) + 1
        if decision["action"] == "approach":
            target = next(
                (q for q in self.state["players"] if q["id"] == decision["target"]),
                None,
            )
            if target:
                self.social.begin(target, time.monotonic())
        self.plan()

    def accept(self, decision, reason, next_actions=()):
        self.model_at = time.monotonic()
        now = time.monotonic()
        if decision["action"]=="pickup" and now<self.next_pickup_at:
            return
        if now < self.retreat_until or now < self.cover_until:
            return  # Late inference must not cancel a strike retreat or transformation cover.
        if decision["action"] == "say":
            text = decision.get("text", "").strip()[:100]
            if text and now-self.last_chat>10:
                self.outbox.append({"type":"say","text":text})
                self.last_chat = now
                self.pause_until = now+random.uniform(1.2,2.4)
                self.seen_speech.update(m.get("id") for m in self.state.get("messages",[]))
            return
        if decision["action"] == "wait":
            self.pause_until = now+min(3,max(1,decision.get("seconds",2)))
            return
        if decision["action"] == "attack" and (self.state["match"]["phase"] != "night"):
            return
        # Срочные действия прерывают старое движение; новый маршрут заранее готовится.
        if (
            not self.current
            or decision["action"] in ("attack", "flee")
            or self.current["action"] == "attack"
        ):
            if self.current and self.current["action"] == decision["action"] == "attack" and self.current["target"] == decision["target"]:
                self.current.update(decision)
            else:
                self.activate(decision, reason)
            self.pending = []
        else:
            self.pending.append((decision, reason))
        self.pending.extend((d, reason) for d in next_actions)
        self.pending = self.pending[:3]
        self.history = (self.history + [decision])[-4:]

    def finish(self):
        self.current = None
        self.path = []
        if self.pending:
            goal, reason = self.pending.pop(0)
            self.activate(goal, reason)

    def step(self):
        commands = self.outbox
        self.outbox = []
        if (
            not self.state
            or self.state["self"]["health"] <= 0
            or self.state["match"]["phase"] == "finished"
        ):
            return []
        p=self.state["self"]
        if p.get("stamina",100)<45 and time.monotonic()-self.last_food>3:
            food=next((i for i in p["inventory"] if i["kind"] in ("food","water")),None)
            if food:
                commands.append({"type":"use","id":food["id"]})
                self.last_food=time.monotonic()
        if p["health"]<=70 and time.monotonic()-self.last_food>3:
            medicine=next((i for i in p["inventory"] if i["kind"] in ("medkit","bandage")),None)
            if medicine:
                commands.append({"type":"use","id":medicine["id"]})
                self.last_food=time.monotonic()
        return commands + self._step()

    def retreat(self, enemies, seconds, reason):
        p = self.state["self"]
        points = [self.world.center(tuple(c)) for c in self.world.map["waypoints"]
                  if not self.world.solid(*c)]
        # Prefer nearby cover behind a wall, then distance from witnesses.
        def score(point):
            travel = math.dist((p["x"],p["y"]),point)
            if travel < 100: return -10000
            hidden = sum(not self.world.line_clear(*point,q["x"],q["y"],walls_only=True) for q in enemies)
            distance = min((math.dist(point,(q["x"],q["y"])) for q in enemies),default=300)
            cell=(int(point[0]//32),int(point[1]//32))
            return hidden*500 + min(distance,650)-travel*.8-min(200,self.visits.get(cell,0)*35)
        self.pending=[]
        for x,y in sorted(points,key=score,reverse=True)[:8]:
            cell=(int(x//32),int(y//32))
            if self.blocked_goals.get(cell,0)>time.monotonic():continue
            self.activate({"action":"flee","x":x,"y":y},reason)
            if self.path:
                self.retreat_until=time.monotonic()+seconds
                return
        self.current=None
        self.path=[]

    def continue_activity(self, now):
        # Navigation fallback is explicit: it does not pretend to be an LLM answer.
        s = self.state
        p = s["self"]
        if self.current or now - self.last_fallback < .5:
            return
        self.last_fallback = now
        if self.pending:
            goal, reason = self.pending.pop(0)
            self.activate(goal, reason)
            return
        points = [tuple(c) for c in self.world.map["waypoints"]
                  if self.blocked_goals.get(tuple(c),0) < now
                  and math.dist((p["x"],p["y"]), self.world.center(c)) > 100]
        if points:
            points.sort(key=lambda c:(self.visits.get(c,0), math.dist((p["x"],p["y"]),self.world.center(c))))
            x,y=self.world.center(random.choice(points[:4]))
            self.activate({"action":"move","x":x,"y":y}, "Осматривает карту, пока модель выбирает план")

    def _step(self):
        if not self.state:
            return []
        p = self.state["self"]
        now = time.monotonic()
        position = (p["x"], p["y"])
        if p["health"] <= 0 or self.state["match"]["phase"] not in ("day", "night"):
            return [{"type": "input", "dx": 0, "dy": 0}]
        if self.failed_plans >= 3 or self.stuck > 60:
            if self.current and "x" in self.current:
                cell=(int(self.current["x"]//32), int(self.current["y"]//32))
                self.blocked_goals[cell]=now+20
            self.failed_plans = 0
            self.stuck = 0
            self.finish()
            self.urgent = True
        phase = self.state["match"]["phase"]
        humans = [q for q in self.state["players"] if q.get("kind")=="human" and q["health"]>0 and not q.get("escaped")]
        remaining = self.state["match"]["remaining"]
        if phase=="night" and self.last_damage>self.fled_damage_at:
            self.fled_damage_at=self.last_damage
            self.retreat(humans,random.uniform(7,11),"Ранен ножом — отходит, затем возвращается к поиску")
        if now>=self.retreat_until and self.current and self.current["action"]=="flee" and now>=self.cover_until:
            self.current=None;self.path=[];self.pending=[]
        if remaining<=8 and now>=self.cover_until:
            self.cover_enemies=[dict(q) for q in humans]
            self.cover_until=now+remaining+4
            self.current=None
            self.pending=[]
            self.pause_until=0
        if now<self.cover_until:
            # Continue walking between safe points; do not wait at the first one.
            if humans:self.cover_enemies=[dict(q) for q in humans]
            reached=self.current and "x" in self.current and math.dist(position,(self.current["x"],self.current["y"]))<65
            if not self.current or reached or not self.path and now-self.last_plan>1:
                self.retreat(self.cover_enemies,max(.1,self.cover_until-now),"Двигается вдали от игроков перед сменой фазы")
        if now < self.pause_until and now>=self.cover_until and phase=="day" and now-self.last_damage>5:
            return [{"type":"input","dx":0,"dy":0}]
        if (phase=="night" and now>=self.retreat_until and now>=self.cover_until
                and (not self.current or self.current["action"] not in ("attack","flee"))):
            # Only actually visible targets; prefer isolated, nearby humans.
            if humans:
                target=min(humans,key=lambda q:math.dist(position,(q["x"],q["y"]))+100*sum(math.dist((q["x"],q["y"]),(h["x"],h["y"]))<160 for h in humans if h!=q))
                self.activate({"action":"attack","target":target["id"],"x":target["x"],"y":target["y"]},"Короткая вылазка к видимой цели")
        if now<self.retreat_until and now>=self.cover_until and not self.current:
            # Reached cover: wait out the cooldown instead of orbiting the victim.
            return [{"type":"input","dx":0,"dy":0}]
        if phase=="night" and not humans and now>=self.retreat_until and now>=self.cover_until and now>=self.next_shelter_visit and (not self.current or self.current["action"]=="move"):
            # Visit possible hiding places, never query who is hidden inside.
            shelters=[o for o in self.world.map["props"] if o["sprite"] in ("locker","bush")
                      and 100<math.dist(position,o.get("access",[o["x"],o["y"]]))<650]
            if shelters:
                if self.last_seen:
                    shelters.sort(key=lambda o:min(math.dist(o.get("access",[o["x"],o["y"]]),(v[0],v[1])) for v in self.last_seen.values()))
                    shelters=shelters[:3]
                obj=random.choice(shelters)
                x,y=obj.get("access",[obj["x"],obj["y"]])
                self.activate({"action":"move","x":x,"y":y},"Проверяет проход рядом с возможным укрытием")
            self.next_shelter_visit=now+random.uniform(12,20)
        if (phase=="day" and now>=self.next_pickup_at and now>=self.cover_until
                and (not self.current or self.current["action"]=="move")):
            nearby_loot=[i for i in self.state["items"] if self.wants(i) and math.dist(position,(i["x"],i["y"]))<220]
            if nearby_loot:
                target=min(nearby_loot,key=lambda i:math.dist(position,(i["x"],i["y"])))
                self.activate({"action":"pickup",**target},"Собирает припасы на глазах у людей")
        if phase=="day" and now>=self.cover_until and (not self.current or self.current["action"]=="move"):
            door=self.door_candidate()
            if door:self.activate(door,"Открывает найденной картой доступ в здание")
            elif p.get("stamina",100)<55 or p["health"]<70:
                needed=("food","water") if p.get("stamina",100)<55 else ("medkit","bandage")
                known=[i for i in self.known_items.values() if i["kind"] in needed and self.wants(i)]
                if known:
                    item=min(known,key=lambda i:math.dist(position,(i["x"],i["y"])))
                    self.activate({"action":"move","x":item["x"],"y":item["y"]},"Ищет замеченные ранее нужные припасы")
        self.continue_activity(now)
        action = self.current
        if not action:
            return [{"type": "input", "dx": 0, "dy": 0}]
        command = None
        if action["action"] == "use":
            command = {"type": "use", "id": action["id"]}
            self.finish()
        elif action["action"] in ("attack", "approach"):
            target = next(
                (
                    q
                    for q in self.state["players"]
                    if q["id"] == action["target"] and q["health"] > 0
                ),
                None,
            )
            if not target and action["action"] == "attack":
                seen=self.last_seen.pop(action["target"],None)
                self.pending=[]
                self.finish()
                if seen:
                    self.activate({"action":"move","x":seen[0],"y":seen[1]},"Проверяет последнее замеченное место")
                return [{"type":"input","dx":0,"dy":0}]
            if not target or (
                action["action"] == "approach"
                and self.social.done(target, position, now)
            ):
                self.finish()
                return [{"type": "input", "dx": 0, "dy": 0}]
            action["x"], action["y"] = target["x"], target["y"]
            distance = math.dist(position, (target["x"], target["y"]))
            if action["action"] == "approach" and distance < 65:
                return [{"type": "input", "dx": 0, "dy": 0}]
            reach = 54
            if action["action"] == "attack" and distance <= reach and self.world.line_clear(p["x"],p["y"],target["x"],target["y"]):
                commands = [{"type":"input","dx":0,"dy":0}]
                if p.get("attack_remaining",0) <= 0 and now-self.last_strike > .3:
                    commands.append({"type":"attack","target":target["id"]})
                    self.last_strike=now

                return commands
            if now - self.last_plan > 1:
                self.plan()
        elif action["action"] == "open":
            door=next((d for d in self.state.get("doors",[]) if d["lock"]==action["id"] and not d["open"]),None)
            if not door:self.finish()
            elif math.hypot(max(door["x"]-p["x"],0,p["x"]-door["x"]-door["w"]),max(door["y"]-p["y"],0,p["y"]-door["y"]-door["h"]))<90:
                command={"type":"interact","id":action["id"]}
                self.finish()
        elif action["action"] == "inspect":
            if math.dist(position,(action["x"],action["y"]))<40:
                command={"type":"interact","id":action["id"]}
                self.pause_until=now+random.uniform(1,2)
                self.finish()
        elif action["action"] == "pickup":
            if now<self.next_pickup_at or not self.wants(action) or not any(i["id"]==action["id"] for i in self.state["items"]):
                self.finish()
            elif (math.dist(position,(action["x"],action["y"]))<p.get("pickup_radius",96)-6
                  and self.world.line_clear(p["x"],p["y"],action["x"],action["y"],walls_only=True)):
                if self.pickup_ready_at is None:
                    self.pickup_ready_at=now+(random.uniform(.6,1.1) if random.random()<.65 else 0)
                if now<self.pickup_ready_at:
                    return [{"type":"input","dx":0,"dy":0}]
                command={"type":"pickup","id":action["id"]}
                self.next_pickup_at=now+random.uniform(3,7)
                self.finish()
        while self.path and math.dist(position, self.path[0]) < 10:
            self.path.pop(0)
        if not self.path and self.current:
            if (
                self.current["action"] in ("move", "flee")
                and math.dist(position, (self.current["x"], self.current["y"])) < 50
            ):
                self.finish()
            elif now - self.last_plan > 1:
                self.plan()
        if self.last_position and math.dist(position, self.last_position) < 2:
            self.stuck += 1
        else:
            self.stuck = 0
        self.last_position = position
        if self.stuck > 12 and now - self.last_plan > 1:
            self.plan()
        dx = dy = 0
        if self.current and self.current["action"] in ("attack", "approach"):
            goal=self.current
            if clear_segment(self.world,position,(goal["x"],goal["y"])) and math.dist(position,(goal["x"],goal["y"])) < 120:
                dx,dy=goal["x"]-p["x"],goal["y"]-p["y"]
                length=max(1,math.hypot(dx,dy))
                return [{"type":"input","dx":dx/length,"dy":dy/length}]
        if self.path:
            dx, dy = self.path[0][0] - p["x"], self.path[0][1] - p["y"]
            length = max(10, math.hypot(dx, dy))
            dx /= length
            dy /= length
        return ([command] if command else []) + [{"type": "input", "dx": dx, "dy": dy}]
