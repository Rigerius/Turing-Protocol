"""python -m ml.client --count 2 [--policy ollama --model qwen3:4b]"""

import argparse
import asyncio
import json
import logging
import math
import os
import time
from urllib.parse import urlencode
from websockets.asyncio.client import connect
from ml.legacy.navigation import Navigator
from ml.legacy.policy import choose_goal

log = logging.getLogger("agent")


async def run_agent(args, name, index):
    while True:
        try:
            query = urlencode({"kind": "agent", "name": name})
            async with connect(
                args.url + "?" + query,
                additional_headers={"Authorization": "Bearer " + args.token},
                max_size=2**20,
                proxy=None,
            ) as ws:
                hello = json.loads(await ws.recv())
                if hello.get("type") != "hello":
                    raise ValueError(hello)
                nav = Navigator(hello["world"])
                state = None
                path = []
                goal = None
                task = None
                next_choice = 0
                previous = None
                stuck = 0
                seen = set()
                log.info("%s connected id=%s", name, hello["id"])
                try:
                    async for raw in ws:
                        msg = json.loads(raw)
                        if msg.get("type") != "state":
                            continue
                        state = msg
                        me = msg["self"]
                        x, y = me["x"], me["y"]
                        cell = nav.cell(x, y)
                        now = time.monotonic()
                        visible = {
                            p["id"] for p in msg["players"] if p["id"] != me["id"]
                        }
                        if visible != seen:
                            log.info(
                                "%s sees=%s phase=%s",
                                name,
                                sorted(visible),
                                msg["match"]["phase"],
                            )
                            seen = visible
                        if msg["match"]["status"] != "running":
                            await ws.send(
                                json.dumps({"type": "input", "dx": 0, "dy": 0})
                            )
                            continue
                        if (
                            previous
                            and math.hypot(x - previous[0], y - previous[1]) < 0.4
                            and path
                        ):
                            stuck += 1
                        else:
                            stuck = 0
                        previous = x, y
                        if task and task.done():
                            try:
                                new_goal, reason = task.result()
                                new_path = nav.route(cell, new_goal)
                                if new_path:
                                    goal = new_goal
                                    path = new_path
                                    log.info(
                                        "%s LLM goal=%s reason=%s", name, goal, reason
                                    )
                            except Exception as e:
                                log.warning(
                                    "%s LLM unavailable/invalid (%s); patrol fallback",
                                    name,
                                    type(e).__name__,
                                )
                            task = None
                        if stuck >= 12:
                            # Replan around currently visible actors; choose another goal if needed.
                            occupied = nav.occupied_cells([
                                p for p in msg["players"]
                                if p["id"] != me["id"]
                            ])
                            path = nav.route(cell, goal, occupied) if goal else []
                            if not path or stuck >= 24:
                                path = []
                                goal = None
                                stuck = 0
                        if not path:
                            if goal:
                                nav.visits[goal] = nav.visits.get(goal, 0) + 1
                            candidates = nav.candidates(cell, index)
                            if candidates:
                                goal = candidates[index % min(3, len(candidates))]
                                path = nav.route(cell, goal)
                                log.info("%s patrol goal=%s", name, goal)
                                if (
                                    args.policy == "ollama"
                                    and task is None
                                    and now >= next_choice
                                ):
                                    task = asyncio.create_task(
                                        choose_goal(
                                            args.ollama_url,
                                            args.model,
                                            state,
                                            candidates,
                                        )
                                    )
                                    next_choice = now + 20
                        while (
                            path
                            and math.hypot(
                                nav.center(path[0])[0] - x, nav.center(path[0])[1] - y
                            )
                            < 5
                        ):
                            path.pop(0)
                        dx = dy = 0
                        if path:
                            tx, ty = nav.center(path[0])
                            dist = math.hypot(tx - x, ty - y)
                            # Reduce speed near the center to avoid overshooting at 10 Hz.
                            scale = min(1, dist / max(1, me["speed"] * 0.12))
                            dx = (tx - x) / max(dist, 1) * scale
                            dy = (ty - y) / max(dist, 1) * scale
                        await ws.send(json.dumps({"type": "input", "dx": dx, "dy": dy}))
                finally:
                    if task:
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("%s disconnected: %s; retry in 3s", name, e)
            await asyncio.sleep(3)


async def main(args):
    await asyncio.gather(
        *(run_agent(args, f"{args.name}-{i+1}", i) for i in range(args.count))
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url", default="ws://127.0.0.1:8000/ws")
    p.add_argument("--token", default=os.getenv("AGENT_TOKEN", ""))
    p.add_argument("--name", default="agent")
    p.add_argument("--count", type=int, choices=range(1, 9), default=1)
    p.add_argument("--policy", choices=["patrol", "ollama"], default="patrol")
    p.add_argument("--model", default="qwen3:4b")
    p.add_argument(
        "--ollama-url", default=os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
    )
    args = p.parse_args()
    if not args.token:
        p.error("Set AGENT_TOKEN to the same value as on the server")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    try:
        asyncio.run(main(args))
    except KeyboardInterrupt:
        pass
