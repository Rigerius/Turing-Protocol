"""Один фоновый диспетчер запросов к Ollama на весь сервер."""
import asyncio
import json
import logging
import os
import time
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parent
SYSTEM = (ROOT/'ml'/'rules.md').read_text(encoding='utf-8')
logger = logging.getLogger("uvicorn.error")


class AgentDirector:
    def __init__(self, config=None, transport=None):
        self.config = config or json.loads((ROOT/'ai_config.json').read_text(encoding='utf-8'))
        self.config = dict(self.config)
        if config is None:
            self.config['base_url'] = os.getenv('OLLAMA_URL', self.config['base_url'])
            self.config['model'] = os.getenv('OLLAMA_MODEL', self.config['model'])
        self.rooms = []
        self.transport = transport
        self.task = None
        self.available_after = 0
        self.last_error = ""

    def register(self, room):
        self.rooms.append(room)

    def unregister(self, room):
        if room in self.rooms:
            self.rooms.remove(room)

    async def start(self):
        self.client = httpx.AsyncClient(timeout=float(self.config['timeout']),trust_env=False,transport=self.transport)
        self.task = asyncio.create_task(self.run())

    async def close(self):
        self.task.cancel()
        try:
            await self.task
        except asyncio.CancelledError:
            pass
        await self.client.aclose()

    def candidates(self, room, actor, brain):
        current = (int(actor.x//room.world.tile),int(actor.y//room.world.tile))
        reserved = {}
        for other in room.brains.values():
            if other is brain:
                continue
            for goal in (other.goal, other.pending_goal[0] if other.pending_goal else None):
                if goal is not None:
                    reserved[goal] = reserved.get(goal,0)+1
        cells = sorted(brain.targets,key=lambda p:(reserved.get(p,0),brain.visits.get(p,0),
            abs(p[0]-current[0])+abs(p[1]-current[1])))
        return [p for p in cells if p!=current and p!=brain.goal][:6]

    async def decide(self, room, actor, brain):
        candidates = self.candidates(room,actor,brain)
        if not candidates:
            brain.next_request = time.monotonic()+2
            return
        obs = room.observation(actor)
        personal = {'self':obs['self'], 'phase':obs['match']['phase'],
                    'visible_people':[{'id':p['id'],'x':p['x'],'y':p['y']} for p in obs['players'] if p['id']!=actor.id],
                    'recent_goals':brain.history, 'current_goal':brain.goal,
                    'current_action':brain.social.mode if brain.social.mode!='none' else 'move',
                    'planning_for':'after_current_action',
                    'candidates':[{'index':i,'cell':p,'visits':brain.visits.get(p,0)} for i,p in enumerate(candidates)]}
        schema = {'type':'object','properties':{'target_index':{'type':'integer','minimum':0,'maximum':len(candidates)-1},
                  'reason':{'type':'string'}},'required':['target_index','reason'],'additionalProperties':False}
        brain.status = 'thinking'
        started = time.monotonic()
        logger.info("AI REQUEST actor=%s candidates=%s",actor.id,len(candidates))
        response = await self.client.post(self.config['base_url'].rstrip('/')+'/api/chat',json={
            'model':self.config['model'],'stream':False,'think':False,'keep_alive':'10m','format':schema,
            'messages':[{'role':'system','content':SYSTEM},{'role':'user','content':json.dumps(personal,ensure_ascii=False)}],
            'options':{'temperature':.45,'num_ctx':2048,'num_predict':96}})
        response.raise_for_status()
        result = json.loads(response.json()['message']['content'])
        if not isinstance(result,dict):
            raise ValueError('Модель должна вернуть объект JSON с целью')
        index = result.get('target_index')
        if type(index) is not int or not 0<=index<len(candidates) or not isinstance(result.get('reason'),str):
            raise ValueError('Некорректный JSON цели от модели')
        if (room not in self.rooms or room.players.get(actor.id) is not actor
                or room.brains.get(actor.id) is not brain):
            return
        now = time.monotonic()
        brain.apply_decision(room,actor,candidates[index],result['reason'][:180],now,round((now-started)*1000))
        brain.next_request = now+float(self.config.get('prefetch_delay', .2))
        self.last_error = ''
        logger.info("AI RESULT actor=%s chosen=%s latency_ms=%s active_goal=%s path_points=%s pending=%s",
                    actor.id,candidates[index],brain.latency_ms,brain.goal,len(brain.path),brain.pending_goal)

    async def run(self):
        while True:
            now = time.monotonic()
            ready = [(b.next_request,room,i,b)
                     for room in self.rooms
                     if any(p.ws is not None and p.kind=='human' for p in room.players.values())
                     for i,b in room.brains.items()
                     if i in room.players and b.next_request<=now and b.pending_goal is None]
            if not ready or now<self.available_after:
                await asyncio.sleep(.1)
                continue
            _,room,i,brain = min(ready,key=lambda item:(item[3].goal is not None,
                item[3].remaining_seconds(item[1].players[item[2]]), item[0]))
            try:
                await self.decide(room,room.players[i],brain)
            except (httpx.HTTPError,ValueError,KeyError,TypeError) as error:
                logger.exception("AI ERROR actor=%s",i)
                self.last_error = f'{type(error).__name__}: {str(error)[:160]}'
                brain.status = 'unavailable'
                brain.last_error = 'Ollama недоступна или ответ неверен. Проверьте адрес и модель.'
                brain.next_request = time.monotonic()+10
                self.available_after = time.monotonic()+3
