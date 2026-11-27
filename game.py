"""Ultra: автоматические партии до четырёх аккаунтов, шкафы и броня."""
import math
import os
import time
from dataclasses import dataclass, field
from map_utils import World, actors_overlap
SPEED=200
PICKUP_RADIUS=96
STAMINA_PER_PIXEL=.6/SPEED
DAY_SECONDS=max(10,int(os.getenv("DAY_SECONDS","180")))
NIGHT_SECONDS=max(10,int(os.getenv("NIGHT_SECONDS","180")))
world=World()

@dataclass
class Player:
    id:int
    ws:object
    x:float
    y:float
    kind:str="human"
    user_id:int|None=None
    name:str=""
    dx:float=0
    dy:float=0
    health:int=100
    stamina:float=100
    armor:int=0
    inventory:list=field(default_factory=list)
    escaped:bool=False
    last_input:float=0
    last_attack:float=-100
    ai_status:str=""
    angle:float=0
    disconnected_at:float=0
    agent_slot:int|None=None
    hidden_in:str|None=None
    speech:str=""
    speech_at:float=-100
    attack_seq:int=0
    hit_seq:int=0
    hit_result:str=""
    last_hit:float=-100
    attacker:int|None=None
    last_damage:int=0
    last_absorbed:int=0
    @property
    def speed(self): return SPEED*(.6+.4*self.stamina/100)
    @property
    def factor(self): return 1
    @property
    def alive(self): return self.health>0 and not self.escaped

@dataclass
class GameRoom:
    id:str
    debug:bool=False
    players:dict=field(default_factory=dict)
    started:bool=False
    started_at:float=0
    finished:bool=False
    world:object=field(default_factory=lambda:world)
    items:list=field(default_factory=list)
    keys:set=field(default_factory=set)
    gate_open:bool=False
    tasks:dict=field(default_factory=lambda:{"power":0,"radio":0})
    lockers:dict=field(default_factory=dict)
    winners:set=field(default_factory=set)
    end_reason:str=""
    launch_prepared:bool=False
    loading:bool=False
    launch_at:float=0
    desired_bots:int=3
    message:str="Соберите четыре ключа и откройте западные ворота."
    serial:int=0
    had_humans:bool=False
    results:dict=field(default_factory=dict)
    host_user_id:int|None=None
    settings:dict=field(default_factory=lambda:{"day_seconds":DAY_SECONDS,"night_seconds":NIGHT_SECONDS,
        "day_vision":640,"night_vision":200,"knife_damage":25,"monster_damage":25,
        "knife_cooldown":1.2,"monster_cooldown":25})
    def __post_init__(self):
        if not self.items: self.items=self.world.spawn_items()
    def add(self,kind="human",user_id=None):
        if not self.debug and kind=="human":
            if type(user_id) is not int or user_id<=0: raise ValueError("Нужен аккаунт")
            existing=next((p for p in self.players.values() if p.kind=="human" and p.user_id==user_id),None)
            if existing: return existing
            if sum(p.kind=="human" for p in self.players.values())>=4: raise ValueError("Все места заняты")
        self.serial+=1
        x,y=self.world.spawn(p for p in self.players.values() if p.alive)
        n=sum(p.kind==kind for p in self.players.values())+1
        name=(("Бот" if kind=="agent" else "Игрок")+str(n)) if self.debug else f"Игрок {self.serial}"
        p=Player(self.serial,None,x,y,kind=kind,user_id=user_id,name=name,last_input=time.monotonic())
        self.players[p.id]=p
        if kind=="human": self.had_humans=True
        return p
    def clock(self):
        if self.finished: return {"phase":"finished","remaining":0,"day":0}
        if self.loading: return {"phase":"loading","remaining":max(0,math.ceil(self.launch_at-time.monotonic())) if self.launch_at else 0,"day":0}
        if not self.started: return {"phase":"lobby","remaining":0,"day":0}
        elapsed=max(0,time.time()-self.started_at)
        cycle=self.settings["day_seconds"]+self.settings["night_seconds"]
        offset=elapsed%cycle
        return {"phase":"day" if offset<self.settings["day_seconds"] else "night","day":int(elapsed//cycle)+1,
                "remaining":math.ceil((self.settings["day_seconds"] if offset<self.settings["day_seconds"] else cycle)-offset)}
    def start(self):
        if not self.started and not self.finished:
            self.started=True
            self.started_at=time.time()
    def prepare_start(self):
        if self.launch_prepared or self.finished: return
        self.launch_prepared=True
        self.loading=True
        self.launch_at=0
        for slot in range(self.desired_bots):
            if not any(p.kind=="agent" and p.agent_slot==slot for p in self.players.values()):
                self.add("agent").agent_slot=slot
    def configure(self,values):
        if not self.debug or not isinstance(values,dict): return
        bounds={"day_seconds":(10,1800),"night_seconds":(10,1800),"day_vision":(200,1000),"night_vision":(80,600),
            "knife_damage":(1,100),"monster_damage":(1,100),"knife_cooldown":(.3,15),"monster_cooldown":(20,120)}
        clock=self.clock()
        for key,(low,high) in bounds.items():
            value=values.get(key)
            if type(value) in (int,float) and math.isfinite(value): self.settings[key]=max(low,min(high,value))
        if self.started and not self.finished: self.set_phase(clock["phase"],clock["day"])
    def set_phase(self,phase,day=None):
        if not self.debug or phase not in ("day","night"): return
        cycle=self.settings["day_seconds"]+self.settings["night_seconds"]
        day=day or max(1,self.clock()["day"])
        self.started_at=time.time()-(day-1)*cycle-(self.settings["day_seconds"] if phase=="night" else 0)
    def vision(self,p):
        base=(560 if p.kind=="agent" else self.settings["night_vision"]) if self.clock()["phase"]=="night" else self.settings["day_vision"]
        return base*(.65+.35*p.stamina/100)
    def visible(self,p,x,y):
        return (p.x-x)**2+(p.y-y)**2<=self.vision(p)**2 and (p.kind!="agent" or self.world.line_clear(p.x,p.y,x,y,walls_only=True))
    def near_shelter(self,p,ident=None):
        choices=[o for o in self.world.map.get("props",[]) if o["sprite"]=="locker" and (ident is None or o["id"]==ident) and math.dist((p.x,p.y),(o["x"],o["y"]))<85]
        return next((o for o in sorted(choices,key=lambda o:math.dist((p.x,p.y),(o["x"],o["y"]))) if self.world.line_clear(p.x,p.y,*o.get("access",[o["x"],o["y"]]))),None)
    def concealed(self,p): return bool(p.hidden_in) and not self.lockers.get(p.hidden_in,False)
    def free(self,p,x,y):
        gate=self.world.map["exit"]
        return not self.world.blocked(x,y) and (self.gate_open or not (abs(y-gate["y"])<100 and x<gate["x"]+18)) and all(q.id==p.id or not q.alive or q.hidden_in or not actors_overlap(x,y,q.x,q.y) for q in self.players.values())
    def actor_packet(self,p):
        night=self.clock()["phase"]=="night"
        return {"id":p.id,"x":p.x,"y":p.y,"angle":p.angle,"name":"" if night else p.name,"health":p.health,
            "escaped":p.escaped,"hidden":bool(p.hidden_in),"speech":p.speech if time.monotonic()-p.speech_at<6 else "",
            "speech_id":p.speech_at,"monster":night and p.kind=="agent"}
    def state(self,p):
        viewer=p
        if p.escaped:
            gate=self.world.map["exit"]
            viewer=Player(p.id,None,gate["x"]+100,gate["y"])
        peers=[self.actor_packet(q) for q in self.players.values() if q.id==p.id or (not q.escaped and not self.concealed(q) and self.visible(viewer,q.x,q.y))]
        props=[o for o in self.world.map.get("props",[]) if o["sprite"]=="locker" and math.dist((viewer.x,viewer.y),o.get("access",[o["x"],o["y"]]))<self.vision(viewer)]
        now=time.monotonic()
        result={"type":"state","players":peers,
            "messages":[{"player":q["id"],"text":q["speech"],"id":q["speech_id"]} for q in peers if q["speech"] and q["id"]!=p.id],
            "shelters":[{"id":o["id"],"sprite":o["sprite"],"x":o["x"],"y":o["y"],"open":self.lockers.get(o["id"],False)} for o in props],
            "self":{**self.actor_packet(p),"inventory":p.inventory,"armor":p.armor,"vision":self.vision(viewer),"speed":p.speed,
                "stamina":round(p.stamina,1),"pickup_radius":PICKUP_RADIUS,"attacker":p.attacker if now-p.last_hit<10 else None,
                "hurt":now-p.last_hit<1,"hit_seq":p.hit_seq,"attack_seq":p.attack_seq,"hit_result":p.hit_result,
                "hit_damage":p.last_damage,"hit_absorbed":p.last_absorbed,
                "attack_remaining":max(0,self.settings["monster_cooldown" if p.kind=="agent" else "knife_cooldown"]-(now-p.last_attack))},
            "items":[i for i in self.items if self.visible(viewer,i["x"],i["y"]) and (not i.get("container") or self.lockers.get(i["container"],False))],
            "match":{**self.clock(),"id":self.id,"keys":sorted(self.keys),"gate_open":self.gate_open,"tasks":self.tasks,
                "message":self.message,"count":len(self.players),"won":p.escaped or p.id in self.winners,
                "end_reason":self.end_reason,"debug":self.debug}}
        if self.debug:
            result["settings"]=dict(self.settings)
            result["debug"]=[{"id":q.id,"name":q.name,"kind":q.kind,"health":q.health,"ai":q.ai_status} for q in self.players.values()]
        if p.kind=="agent":
            for packet in peers: packet["kind"]=self.players[packet["id"]].kind
            result["self"]["kind"]="agent"
        return result
    def snapshot(self):
        now=time.monotonic()
        common=("id","kind","user_id","name","health","x","y","inventory","armor","stamina","escaped","hidden_in","angle","attack_seq","hit_seq")
        def packet(p):
            cd=self.settings["monster_cooldown" if p.kind=="agent" else "knife_cooldown"]
            return {**{k:getattr(p,k) for k in common},"slot":p.agent_slot,
                "disconnected_since":time.time()-max(0,now-p.disconnected_at) if p.disconnected_at else None,
                "attack_ready_at":time.time()+max(0,cd-(now-p.last_attack))}
        return {"version":2,"started":self.started,"started_at":self.started_at,"finished":self.finished,
            "end_reason":self.end_reason,"message":self.message,"settings":dict(self.settings),"loading":self.loading,
            "desired_bots":self.desired_bots,"host_user_id":self.host_user_id,"lockers":self.lockers,
            "agents":[packet(p) for p in self.players.values() if p.kind=="agent"],
            "players":[packet(p) for p in self.players.values() if p.kind=="human" and p.user_id is not None],
            "items":self.items,"keys":list(self.keys),"gate_open":self.gate_open,"tasks":self.tasks,"results":self.results}
    def restore(self,s):
        if self.players: raise ValueError("Восстановление разрешено только в пустую комнату")
        for key in ("started","started_at","finished","end_reason","message","items","gate_open","tasks","results","lockers","host_user_id"):
            if key in s: setattr(self,key,s[key])
        self.desired_bots=max(0,min(16,int(s.get("desired_bots",self.desired_bots))))
        for key in self.settings:
            value=s.get("settings",{}).get(key)
            if type(value) in (int,float) and math.isfinite(value) and value>0: self.settings[key]=value
        self.keys=set(s.get("keys",[]))
        allowed={"key","knife","medkit","food","armor"}
        self.items=[i for i in self.items if i.get("kind") in allowed]
        for item in self.items:
            cell=(int(item["x"]//self.world.tile),int(item["y"]//self.world.tile))
            if self.world.blocked(item["x"],item["y"]) or cell not in self.world._reachable:
                nearest=min(self.world._reachable,key=lambda c:math.dist(self.world.center(c),(item["x"],item["y"])))
                item["x"],item["y"]=self.world.center(nearest)
        valid_shelters={o["id"] for o in self.world.map.get("props",[]) if o["sprite"]=="locker"}
        for kind,entries in (("human",s.get("players",[])),("agent",s.get("agents",[]))):
            for stored in entries:
                ident=stored.get("id",self.serial+1)
                if ident in self.players: ident=self.serial+1
                self.serial=max(self.serial,ident)
                p=Player(ident,None,float(stored["x"]),float(stored["y"]),kind=kind,user_id=stored.get("user_id"))
                for key in ("name","health","inventory","armor","escaped","angle","attack_seq","hit_seq"):
                    if key in stored: setattr(p,key,stored[key])
                p.agent_slot=stored.get("slot")
                p.hidden_in=stored.get("hidden_in") if stored.get("hidden_in") in valid_shelters else None
                p.stamina=max(0,min(100,float(stored.get("stamina",100))))
                p.inventory=[i for i in p.inventory if i.get("kind") in allowed]
                if kind=="agent": p.armor=0
                if self.world.blocked(p.x,p.y): p.x,p.y=self.world.spawn(q for q in self.players.values() if q.alive)
                elapsed=max(0,time.time()-stored["disconnected_since"]) if stored.get("disconnected_since") else 0
                p.disconnected_at=time.monotonic()-elapsed
                p.last_input=time.monotonic()
                cd=self.settings["monster_cooldown" if kind=="agent" else "knife_cooldown"]
                remaining=min(cd,max(0,stored.get("attack_ready_at",0)-time.time()))
                p.last_attack=time.monotonic()-(cd-remaining)
                self.players[p.id]=p
                if p.escaped: self.winners.add(p.id)
        self.had_humans=any(p.kind=="human" for p in self.players.values())
        self.loading=bool(s.get("loading",False)) and not self.finished
        self.launch_prepared=self.started and not self.loading
        if self.loading: self.prepare_start()
    def kill(self,p):
        p.health=0;p.hidden_in=None;p.dx=p.dy=0
        self.items.extend({**i,"x":p.x,"y":p.y} for i in p.inventory)
        p.inventory=[];self.message=f"{p.name} погиб."
        if p.user_id is not None: self.results[str(p.user_id)]={"user_id":p.user_id,"won":False}
    def finish(self,reason):
        self.finished=True;self.end_reason=self.message=reason
        for q in self.players.values():
            q.dx=q.dy=0
            if q.kind!="human": continue
            if q.escaped: self.winners.add(q.id)
            if q.user_id is not None: self.results[str(q.user_id)]={"user_id":q.user_id,"won":q.escaped}
    def check_end(self):
        humans=[q for q in self.players.values() if q.kind=="human"]
        if humans and all(not q.alive for q in humans):
            self.finish("Партия завершена: есть спасшиеся." if any(q.escaped for q in humans) else "Партия завершена: никто не спасся.")
    def action(self,p,data):
        action=data.get("type")
        if not isinstance(action,str): return "Некорректная команда"
        if action=="start": return "Партия запускается автоматически"
        if action=="attack" and type(data.get("target")) is not int: return "Некорректная цель"
        if action in ("pickup","use","drop") and not isinstance(data.get("id"),str): return "Некорректный предмет"
        if not self.started or self.finished or self.loading or not p.alive: return "Сейчас действие недоступно"
        if action=="say":
            text=data.get("text")
            if not isinstance(text,str) or not text.strip(): return "Введите реплику"
            if p.hidden_in: return "В укрытии нужно соблюдать тишину"
            if time.monotonic()-p.speech_at<5: return "Подождите пять секунд"
            p.speech=" ".join(text.split())[:100];p.speech_at=time.monotonic();return ""
        if action=="hide":
            if p.hidden_in:
                if not self.free(p,p.x,p.y): return "Выход загорожен — подождите"
                p.hidden_in=None;return ""
            shelter=self.near_shelter(p,data.get("id"))
            if not shelter: return "Подойдите к шкафу"
            if any(q.hidden_in==shelter["id"] for q in self.players.values()): return "Укрытие занято"
            if not self.lockers.get(shelter["id"]): return "Сначала откройте шкаф: E"
            p.hidden_in=shelter["id"];self.lockers[shelter["id"]]=False;p.dx=p.dy=0;p.speech="";return ""
        if p.hidden_in and action!="input": return "Сначала выйдите из укрытия: H"
        if action=="input":
            try: dx,dy=float(data.get("dx",0)),float(data.get("dy",0))
            except (TypeError,ValueError,OverflowError): return "Некорректное направление"
            if not math.isfinite(dx) or not math.isfinite(dy): return "Некорректное направление"
            length=max(1,math.hypot(dx,dy));p.dx,p.dy=(0,0) if p.hidden_in else (dx/length,dy/length)
            if dx or dy: p.angle=math.atan2(dy,dx)
            p.last_input=time.monotonic();return ""
        if action=="pickup":
            item=next((i for i in self.items if i["id"]==data["id"]),None)
            if not item or math.hypot(p.x-item["x"],p.y-item["y"])>PICKUP_RADIUS or not self.world.line_clear(p.x,p.y,item["x"],item["y"],walls_only=True): return "Предмет далеко"
            if item.get("container") and not self.lockers.get(item["container"]): return "Сначала откройте шкаф"
            if item["kind"]=="key" and p.kind=="human": self.keys.add(item["key"]);self.items.remove(item);return ""
            if len(p.inventory)>=6: return "Инвентарь заполнен"
            p.inventory.append({k:v for k,v in item.items() if k not in ("x","y","container")});self.items.remove(item);return ""
        if action in ("use","drop"):
            item=next((i for i in p.inventory if i["id"]==data["id"]),None)
            if not item: return "Предмет не найден"
            kind=item["kind"]
            if action=="drop": self.items.append({**item,"x":p.x,"y":p.y});p.inventory.remove(item)
            elif kind in ("medkit","food","armor"):
                if p.kind=="agent" and kind!="food": return "Агенты не могут лечиться или носить броню"
                if kind=="medkit": p.health=min(100,p.health+60)
                if kind=="food": p.stamina=min(100,p.stamina+45)
                if kind=="armor": p.armor=60
                p.inventory.remove(item)
            return ""
        if action=="attack":
            if self.clock()["phase"]!="night": return "Оружие можно использовать только ночью"
            if p.kind!="agent" and not any(i["kind"]=="knife" for i in p.inventory): return "Нужен нож"
            now=time.monotonic();prefix="monster" if p.kind=="agent" else "knife"
            if now-p.last_attack<self.settings[prefix+"_cooldown"]: return "Перезарядка"
            p.last_attack=now;p.attack_seq+=1;p.hit_result="miss";p.last_damage=p.last_absorbed=0
            target=self.players.get(data["target"])
            if not target or target.id==p.id or not target.alive or self.concealed(target) or (p.kind=="agent" and target.kind=="agent") or math.dist((p.x,p.y),(target.x,target.y))>60 or not self.world.line_clear(p.x,p.y,target.x,target.y): return "Промах"
            damage=max(0,int(self.settings[prefix+"_damage"]));absorbed=min(max(0,target.armor),damage)
            target.armor-=absorbed;target.health=max(0,target.health-(damage-absorbed))
            target.last_hit=now;target.hit_seq+=1;target.attacker=p.id
            p.hit_result="hit";p.last_damage=damage-absorbed;p.last_absorbed=absorbed
            if target.health<=0: self.kill(target)
            return ""
        if action=="interact":
            shelter=self.near_shelter(p,data.get("id"))
            if shelter:
                ident=shelter["id"];self.lockers[ident]=not self.lockers.get(ident,False)
                if self.lockers[ident]:
                    for q in self.players.values():
                        if q.hidden_in==ident: q.hidden_in=None
                return ""
            gate=self.world.map["exit"]
            if math.hypot(p.x-gate["x"],p.y-gate["y"])<100:
                if len(self.keys)<4: return "Нужны все четыре ключа"
                self.gate_open=True;self.message="Ворота открыты! Подойдите к западному выходу.";return ""
            return "Рядом нет объекта"
        return "Неизвестное действие"
    def tick(self,dt,now):
        if self.finished: return
        if self.loading:
            ready=all(any(p.kind=="agent" and p.agent_slot==slot and p.ws is not None for p in self.players.values()) for slot in range(self.desired_bots))
            if not ready: self.launch_at=0
            elif not self.launch_at: self.launch_at=now+3
            elif now>=self.launch_at:
                self.loading=False;self.started=True;self.started_at=time.time()
                for p in self.players.values(): p.dx=p.dy=0
            return
        if not self.started: return
        dt=min(max(0,dt),.1)
        for p in self.players.values():
            if p.disconnected_at and now-p.disconnected_at>120 and p.alive: self.kill(p)
            if now-p.last_input>.7: p.dx=p.dy=0
            if not p.alive or p.hidden_in: continue
            old_x,old_y=p.x,p.y;speed=p.speed;steps=max(1,math.ceil(speed*dt/4))
            for _ in range(steps):
                x=p.x+p.dx*speed*dt/steps
                if self.free(p,x,p.y): p.x=x
                y=p.y+p.dy*speed*dt/steps
                if self.free(p,p.x,y): p.y=y
            p.stamina=max(0,p.stamina-math.hypot(p.x-old_x,p.y-old_y)*STAMINA_PER_PIXEL)
            gate=self.world.map["exit"]
            if p.kind=="human" and self.gate_open and abs(p.y-gate["y"])<90 and p.x<gate["x"]-10:
                p.escaped=True;self.winners.add(p.id);p.dx=p.dy=0
                if p.user_id is not None: self.results[str(p.user_id)]={"user_id":p.user_id,"won":True}
                self.message=f"{p.name} сбежал!"
        self.check_end()
