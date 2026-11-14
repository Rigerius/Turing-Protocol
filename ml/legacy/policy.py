"""LLM selects one server-map goal; movement/pathfinding is deterministic."""

import json
from pathlib import Path
import httpx

RULES = (Path(__file__).resolve().parents[1] / "rules.md").read_text(encoding="utf-8")


async def choose_goal(base_url, model, observation, candidates):
    schema = {
        "type": "object",
        "properties": {
            "target_index": {
                "type": "integer",
                "minimum": 0,
                "maximum": len(candidates) - 1,
            },
            "reason": {"type": "string"},
        },
        "required": ["target_index", "reason"],
        "additionalProperties": False,
    }
    # Only the current personal observation is passed. No global actor list.
    payload = {
        "model": model,
        "stream": False,
        "think": False,
        "format": schema,
        "messages": [
            {"role": "system", "content": RULES},
            {
                "role": "user",
                "content": json.dumps(
                    {"observation": observation, "candidate_cells": candidates},
                    ensure_ascii=False,
                ),
            },
        ],
        "options": {"temperature": 0.2, "num_predict": 200},
    }
    async with httpx.AsyncClient(timeout=15, trust_env=False) as client:
        response = await client.post(base_url.rstrip("/") + "/api/chat", json=payload)
        response.raise_for_status()
    answer = json.loads(response.json()["message"]["content"])
    index = answer["target_index"]
    if type(index) is not int or not 0 <= index < len(candidates):
        raise ValueError("Invalid goal index")
    return tuple(candidates[index]), str(answer.get("reason", ""))[:300]
