import asyncio
import json
import math
import time
import httpx
import pytest
from game import GameRoom, SPEED
from ml.ollama_service import AgentDirector

CONFIG={'base_url':'http://ollama.test','model':'qwen3:1.7b','decision_interval':8,'timeout':1}


def room():
    r=GameRoom(debug=True,owner_id=1);r.configure(1,1);r.start(r.players[1])
    return r


def test_waits_for_real_decision():
    r=room();a=r.players[-1];old=(a.x,a.y)
    now=time.monotonic()
    for i in range(60):r.tick(1/30,now+i/30)
    assert (a.x,a.y)==old and r.brains[-1].decisions==0


@pytest.mark.parametrize('stamina',[100,60,10])
def test_exact_same_speed_for_human_and_agent(stamina):
    r=room();human,agent=r.players[1],r.players[-1]
    human.x,human.y=20.5*32,25.5*32
    agent.x,agent.y=20.5*32,27.5*32
    human.stamina=agent.stamina=stamina
    brain=r.brains[-1];brain.apply_decision(r,agent,(27,27),'speed test',time.monotonic(),1)
    assert human.speed==agent.speed==SPEED==200
    hx,ax=human.x,agent.x;now=time.monotonic()
    for i in range(15):
        human.dx=1;human.last_input=now+i/30
        r.tick(1/30,now+i/30)
    assert math.isclose(human.x-hx,agent.x-ax,abs_tol=1e-6)
    assert math.isclose(agent.x-ax,SPEED*agent.factor*.5,abs_tol=1e-6)


def test_arbitrary_angle_without_cutting_corners():
    r=room();a=r.players[-1];a.x,a.y=18.5*32,20.5*32
    b=r.brains[-1];now=time.monotonic();b.apply_decision(r,a,(23,26),'diagonal',now,1)
    r.tick(1/30,now)
    angle=math.degrees(math.atan2(a.dy,a.dx))
    assert abs(angle-round(angle/45)*45)>2,angle
    for i in range(90):
        r.tick(1/30,now+i/30)
        assert not r.world.blocked(a.x,a.y)


def test_model_response_controls_goal_and_private_observation():
    async def run():
        r=room();b=r.brains[-1];a=r.players[-1]
        r.players[1].x,r.players[1].y=1800,1400
        def handler(request):
            body=json.loads(request.content)
            assert body['model']=='qwen3:1.7b' and body['think'] is False
            assert body['stream'] is False and body['keep_alive']=='10m'
            obs=json.loads(body['messages'][1]['content'])
            assert obs['visible_people']==[]
            assert len(obs['candidates'])<=6
            return httpx.Response(200,json={'message':{'content':json.dumps({'target_index':2,'reason':'Исследовать дальнюю зону'})}})
        d=AgentDirector(CONFIG,httpx.MockTransport(handler));d.register(r)
        d.client=httpx.AsyncClient(transport=d.transport)
        candidates=d.candidates(r,a,b)
        await d.decide(r,a,b)
        assert b.goal==candidates[2] and b.decisions==1 and b.status=='ready' and b.path
        assert b.reason=='Исследовать дальнюю зону'
        await d.client.aclose()
    asyncio.run(run())


def test_reset_discards_pending_decision():
    async def run():
        r=room();b=r.brains[-1];a=r.players[-1]
        async def handler(request):
            r.reset_debug()
            return httpx.Response(200,json={'message':{'content':'{"target_index":0,"reason":"old"}'}})
        d=AgentDirector(CONFIG,httpx.MockTransport(handler));d.register(r)
        d.client=httpx.AsyncClient(transport=d.transport)
        await d.decide(r,a,b)
        assert b.decisions==0 and r.brains[-1].decisions==0
        await d.client.aclose()
    asyncio.run(run())


def test_slow_inference_does_not_block_physics_and_only_one_request():
    async def run():
        r=room();r.configure(1,3);r.start(r.players[1]);human=r.players[1]
        calls=0;active=0;maximum=0
        async def handler(request):
            nonlocal calls,active,maximum
            calls+=1;active+=1;maximum=max(maximum,active)
            await asyncio.sleep(.2)
            active-=1
            return httpx.Response(200,json={'message':{'content':'{"target_index":0,"reason":"Исследование"}'}})
        d=AgentDirector(CONFIG,httpx.MockTransport(handler));d.register(r);await d.start()
        human.x,human.y=20.5*32,24.5*32;old=human.x
        try:
            for _ in range(80):
                human.dx=1;human.last_input=time.monotonic()
                r.tick(.01,time.monotonic());await asyncio.sleep(.01)
            assert human.x>old+100 and maximum==1 and calls>=3
            assert all(b.decisions>=1 for b in r.brains.values())
        finally:await d.close()
    asyncio.run(run())


@pytest.mark.parametrize('content',['{"target_index":99,"reason":"bad"}','{"target_index":true,"reason":"bad"}','not json'])
def test_invalid_response_never_moves_agent(content):
    async def run():
        r=room();d=AgentDirector(CONFIG,httpx.MockTransport(lambda req:httpx.Response(200,json={'message':{'content':content}})))
        d.register(r);await d.start()
        try:
            await asyncio.sleep(.05)
            b=r.brains[-1]
            assert b.decisions==0 and not b.path and b.status=='unavailable'
            assert d.last_error
        finally:await d.close()
    asyncio.run(run())


def test_full_app_debug_receives_llm_decision_and_moves(monkeypatch):
    from fastapi.testclient import TestClient
    from app import app
    from database import Base,engine
    from ml import ollama_service
    original=AgentDirector.__init__
    requests=[]
    def handler(request):
        body=json.loads(request.content);requests.append(body)
        return httpx.Response(200,json={'message':{'content':'{"target_index":4,"reason":"Модель выбрала исследование"}'}})
    def init(self,config=None,transport=None):
        original(self,CONFIG,httpx.MockTransport(handler))
    monkeypatch.setattr(ollama_service.AgentDirector,'__init__',init)
    Base.metadata.drop_all(engine)
    with TestClient(app) as client:
        client.post('/login',data={'username':'admin','password':'admin228'})
        with client.websocket_connect('/ws/debug') as ws:
            ws.receive_json();ws.send_json({'type':'configure','humans':1,'agents':1})
            ws.send_json({'type':'start'})
            start=None;decision=False;moved=False
            for _ in range(60):
                s=ws.receive_json()
                if s['type']!='state':continue
                bot=next((p for p in s['players'] if p['id']==-1),None)
                if bot and start is None:start=(bot['x'],bot['y'])
                if s['ai'] and s['ai'][0]['decisions']>0:
                    decision=True
                    assert s['ai'][0]['reason']=='Модель выбрала исследование'
                if decision and bot and start and math.dist(start,(bot['x'],bot['y']))>10:
                    moved=True;break
            assert requests and decision and moved
    Base.metadata.drop_all(engine)
