import asyncio
import json
import math
import time
import httpx
from game import GameRoom
from ml.ollama_service import AgentDirector


def room():
    r=GameRoom(debug=True,owner_id=1);r.configure(1,1);r.start(r.players[1])
    return r,r.players[1],r.players[-1],r.brains[-1]


def test_prefetched_goal_does_not_interrupt_and_starts_without_waiting():
    r,h,a,b=room();h.x,h.y=1800,1400;a.x,a.y=20.5*32,24.5*32
    now=time.monotonic();b.apply_decision(r,a,(22,24),'current',now,1)
    current=list(b.path)
    b.apply_decision(r,a,(24,26),'next',now+.01,1)
    assert b.goal==(22,24) and b.path==current and b.pending_goal[0]==(24,26)
    for i in range(30):
        r.tick(1/30,now+i/30)
        if b.goal==(24,26):
            assert math.hypot(a.dx,a.dy)>0
            break
    else:raise AssertionError('next goal not activated')


def test_director_prepares_two_decisions_in_lobby_then_stops_queueing():
    async def run():
        r,h,a,b=room();r.match.started_at=None
        calls=[]
        def reply(req):
            body=json.loads(req.content);calls.append(body)
            return httpx.Response(200,json={'message':{'content':'{"target_index":0,"reason":"plan ahead"}'}})
        d=AgentDirector({'base_url':'http://test','model':'test','timeout':1,'prefetch_delay':0},httpx.MockTransport(reply))
        d.register(r);await d.start()
        try:
            await asyncio.sleep(.25)
            assert len(calls)==2 and b.goal and b.pending_goal
            assert b.pending_goal[0]!=b.goal
            pos=(a.x,a.y);r.tick(.1,time.monotonic());assert (a.x,a.y)==pos
            await asyncio.sleep(.15);assert len(calls)==2
        finally:await d.close()
    asyncio.run(run())


def test_approach_stationary_person_and_leave_when_person_moves():
    r,h,a,b=room();h.x,h.y=30.5*32,16.5*32;a.x,a.y=33.5*32,16.5*32
    now=time.monotonic();old=a.x
    for i in range(75):r.tick(1/30,now+i/30)
    assert b.social.mode=='wait' and a.x<old-30
    assert math.dist((a.x,a.y),(h.x,h.y))>=26
    h.x-=20
    for i in range(75,85):r.tick(1/30,now+i/30)
    assert b.social.mode=='none'


def test_social_wait_timeout_and_no_immediate_retrigger():
    r,h,a,b=room();h.x,h.y=30.5*32,16.5*32;a.x,a.y=33.5*32,16.5*32
    now=time.monotonic()
    modes=[]
    for i in range(210):
        r.tick(1/30,now+i/30);modes.append(b.social.mode)
    assert 'wait' in modes and modes[-1]=='none'
    assert b.social.cooldown>now+7


def test_hidden_player_cannot_trigger_social_reaction():
    r,h,a,b=room();h.x,h.y=4.5*32,7.5*32;a.x,a.y=6.5*32,7.5*32
    now=time.monotonic()
    for i in range(100):r.tick(1/30,now+i/30)
    assert b.social.mode=='none' and not b.social.tracks


def test_mirror_clockwise_and_counterclockwise():
    for sign in (-1,1):
        r,h,a,b=room();a.x,a.y=32.5*32,22.5*32;center=(a.x,a.y);now=time.monotonic()
        triggered=False
        for i in range(100):
            angle=sign*1.8*i/30
            h.x,h.y=center[0]+65*math.cos(angle),center[1]+65*math.sin(angle)
            r.tick(1/30,now+i/30)
            assert not r.world.blocked(a.x,a.y)
            if b.social.mode=='mirror':
                assert b.social.omega*sign>0;triggered=True
        assert triggered
        assert math.dist(center,(a.x,a.y))>4
        for i in range(100,130):r.tick(1/30,now+i/30)
        assert b.social.mode=='none'


def test_social_reaction_resumes_original_llm_route():
    r,h,a,b=room();h.x,h.y=30.5*32,16.5*32;a.x,a.y=33.5*32,16.5*32
    now=time.monotonic()
    b.goal=(40,20);b.path=[]
    b.social.mode='wait';b.social.target_id=1;b.social.stopped_at=(h.x,h.y)
    b.social.until=now+.2
    r.tick(1/30,now)
    assert b.was_social and b.goal==(40,20)
    for i in range(1,20):r.tick(1/30,now+i/30)
    assert b.social.mode=='none' and b.goal==(40,20) and b.path
    assert math.hypot(a.dx,a.dy)>0


def test_one_corner_is_not_circling():
    from ml.social import SocialBehavior
    social=SocialBehavior()
    track=[]
    for i in range(12):
        x=600+min(i,5)*6;y=600+max(0,i-5)*6
        track.append((i*.15,x,y,650,650))
    assert social.circle_speed(track) is None
