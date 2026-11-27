"""Запускается отдельным контейнером. Агенты управляют сервером только через WS."""

import asyncio
import contextlib
import json
import logging
import random
import os
import time
from pathlib import Path
import httpx
import websockets
from database import SessionLocal
from models import AgentMemory
from map_utils import World
from ml.agent import Bot

TOKEN = os.getenv("SERVICE_TOKEN") or Path("/run/turing/key").read_text().strip()
SERVER = os.getenv("GAME_URL", "http://web:8000")
INFERENCE = os.getenv("INFERENCE_URL", "http://inference:8004")
CONFIG=json.loads((Path(__file__).resolve().parents[1]/"ai_config.json").read_text())
WORLD = World()
log = logging.getLogger("agents")


def remember(name, room, episode=None):
    with SessionLocal() as db:
        if episode:
            db.add(AgentMemory(agent=name, room=room, episode=episode))
            db.commit()
            # Память ограничена: последняя сотня событий на персонажа.
            old = (
                db.query(AgentMemory)
                .filter_by(agent=name, room=room)
                .order_by(AgentMemory.id.desc())
                .offset(100)
                .all()
            )
            for row in old:
                db.delete(row)
            db.commit()
        rows = (
            db.query(AgentMemory)
            .filter_by(agent=name, room=room)
            .order_by(AgentMemory.id.desc())
            .limit(8)
            .all()
        )
        return [r.episode for r in reversed(rows)]


async def run_agent(room, number):
    name = f"{room}:{number}" if room.startswith("debug-") else f"online-agent:{number}"
    log.info("AGENT START room=%s slot=%s stage=construct_bot", room, number)
    bot = Bot(WORLD)
    log.info("AGENT START room=%s slot=%s stage=load_memory", room, number)
    bot.memory = await asyncio.to_thread(remember, name, room)
    log.info("AGENT START room=%s slot=%s stage=connect_ws", room, number)
    async with httpx.AsyncClient(timeout=180, trust_env=False) as client:
        async with websockets.connect(
            SERVER.replace("http", "ws", 1)
            + f"/ws?kind=agent&room={room}&slot={number}",
            additional_headers={"Authorization": "Bearer " + TOKEN},
            max_size=2**22,
        ) as ws:
            log.info("AGENT CONNECTED room=%s slot=%s", room, number)
            send_lock = asyncio.Lock()
            bot_lock = asyncio.Lock()

            async def send(data):
                async with send_lock:
                    await ws.send(json.dumps(data))

            async def receive():
                async for raw in ws:
                    data = json.loads(raw)
                    if data["type"] == "state":
                        async with bot_lock:
                            bot.observe(data)

            async def move():
                while True:
                    # Этот цикл независим от запроса модели; сервер работает в другом процессе.
                    if bot.state:
                        async with bot_lock:
                            commands = await asyncio.to_thread(bot.step)
                        for command in commands:
                            await send(command)
                    await asyncio.sleep(0.05)

            async def decide():
                while True:
                    if (
                        not bot.state
                        or bot.state["self"]["health"] <= 0
                        or bot.state["match"]["phase"]
                        not in ("day", "night")
                    ):
                        await asyncio.sleep(0.5)
                        continue
                    if (
                        bot.state["match"]["phase"] in ("day", "night")
                        and not bot.urgent
                        and len(bot.pending) > 1
                        and (not bot.current or bot.current["action"] != "attack")
                    ):
                        await asyncio.sleep(0.3)
                        continue
                    bot.urgent = False
                    async with bot_lock:
                        candidates = bot.candidates()
                    if not candidates:
                        await asyncio.sleep(max(.5,float(CONFIG.get("decision_interval",2))) + random.uniform(0,.5))
                        continue
                    state = bot.state
                    observation = {
                        "self": state["self"],
                        "recent_attacker": bot.hurt_by if time.monotonic() - bot.last_damage < 10 else None,
                        "phase": state["match"]["phase"],
                        "visible_people": state["players"],
                        "candidates": candidates,
                        "current_action": bot.current,
                        "memory": [
                            {
                                "action": {
                                    k: v
                                    for k, v in m.get("action", {}).items()
                                    if k != "text"
                                },
                                "reason": str(m.get("reason", ""))[:120],
                                "health_after": m.get("health_after"),
                                "phase": m.get("phase"),
                            }
                            for m in bot.memory[-max(1,min(8,int(CONFIG.get("max_memory",6)))):]
                        ],
                        "messages": [
                            {
                                "player": m["player"],
                                "name": m.get("name", ""),
                                "text": m["text"][:180],
                            }
                            for m in state.get("messages", [])[-6:]
                        ],
                        "transformation_witnesses": sorted(bot.witnesses),
                        "retreat_remaining": max(0,bot.retreat_until-time.monotonic()),
                        "seconds_left": state["match"]["remaining"],
                    }
                    started = time.monotonic()
                    await send(
                        {"type": "ai_status", "status": "Думает во время движения"}
                    )
                    try:
                        request = asyncio.create_task(client.post(INFERENCE + "/invoke", json=observation))
                        try:
                            while not request.done():
                                await asyncio.wait([request], timeout=.3)
                                if bot.state["match"]["phase"] != state["match"]["phase"] or bot.last_damage > started:
                                    request.cancel()
                                    break
                            if request.cancelled() or request.cancelling():
                                continue
                            response = await request
                        finally:
                            if not request.done(): request.cancel()
                            await asyncio.gather(request, return_exceptions=True)
                        response.raise_for_status()
                        answer = response.json()
                        index = answer["choice"]
                        if type(index) != int or not 0 <= index < len(candidates):
                            raise ValueError("Invalid model choice")
                        if bot.state["match"]["phase"] != state["match"]["phase"] or bot.state["self"]["health"] <= 0:
                            continue
                        next_actions = [
                            candidates[i]
                            for i in answer.get("next", [])
                            if type(i) == int
                            and 0 <= i < len(candidates)
                            and i != index
                            and candidates[i]["action"] in ("move", "pickup", "use")
                        ]
                        chosen = dict(candidates[index])
                        if chosen["action"] in ("attack", "approach") and not any(q["id"] == chosen["target"] and q["health"] > 0 and not q.get("escaped") for q in bot.state["players"]):
                            continue
                        if chosen["action"] == "pickup" and not any(i["id"] == chosen["id"] for i in bot.state["items"]):
                            continue
                        if chosen["action"] == "say":
                            chosen["text"] = str(answer.get("speech", ""))[:100]
                        async with bot_lock:
                            await asyncio.to_thread(bot.accept, chosen, answer["reason"], next_actions[:2])
                        bot.latency = time.monotonic() - started
                        episode = {
                            "action": chosen,
                            "observed_messages": state.get("messages", [])[-3:],
                            "reason": answer["reason"],
                            "health_before": state["self"]["health"],
                            "health_after": bot.state["self"]["health"],
                            "phase": state["match"]["phase"],
                        }
                        bot.memory = await asyncio.to_thread(
                            remember, name, room, episode
                        )
                        await send(
                            {
                                "type": "ai_status",
                                "status": f"{answer['model']}: {answer['reason']} ({bot.latency:.1f} с)",
                            }
                        )
                    except (httpx.HTTPError, ValueError, KeyError):
                        await send(
                            {
                                "type": "ai_status",
                                "status": "Модель недоступна; выполняет прежнее решение",
                            }
                        )
                        await asyncio.sleep(3)
                    await asyncio.sleep(max(.5,float(CONFIG.get("decision_interval",2))) + random.uniform(0,.5))

            tasks = [
                asyncio.create_task(receive()),
                asyncio.create_task(move()),
                asyncio.create_task(decide()),
            ]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for completed in done:
                    completed.result()
                log.warning("AGENT LOOP ENDED room=%s slot=%s", room, number)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)


async def main():
    jobs = {}
    async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
        try:
            while True:
                try:
                    response = await client.get(
                        SERVER + "/internal/rooms",
                        headers={"Authorization": "Bearer " + TOKEN},
                    )
                    response.raise_for_status()
                    wanted = {
                        (r["id"], i) for r in response.json() for i in range(r["count"])
                    }
                    for key, task in list(jobs.items()):
                        if key not in wanted or task.done():
                            if task.done() and not task.cancelled():
                                error = task.exception()
                                if error is not None:
                                    log.error("AGENT FAILED room=%s slot=%s", key[0], key[1],
                                              exc_info=(type(error), error, error.__traceback__))
                                else:
                                    log.warning("AGENT FINISHED room=%s slot=%s", key[0], key[1])
                            task.cancel()
                            await asyncio.gather(task, return_exceptions=True)
                            del jobs[key]
                    for key in wanted:
                        if key not in jobs:
                            jobs[key] = asyncio.create_task(run_agent(*key))
                except (httpx.HTTPError, ValueError):
                    log.warning("Waiting for game server")
                await asyncio.sleep(2)
        finally:
            for task in jobs.values():
                task.cancel()
            await asyncio.gather(*jobs.values(), return_exceptions=True)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
