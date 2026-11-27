"""Сервис инференса. Игровой цикл никогда не ждёт загрузку модели."""

import asyncio
import json
import os
from pathlib import Path
import httpx
from fastapi import FastAPI, HTTPException

app = FastAPI()
semaphore = asyncio.Semaphore(1)
CONFIG = json.loads((Path(__file__).parent / "ai_config.json").read_text())
MODEL = os.getenv("OLLAMA_MODEL", CONFIG["model"])
URL = os.getenv("OLLAMA_URL", CONFIG.get("server_url", "http://host.docker.internal:11434")).rstrip("/")
RULES = (Path(__file__).parent / "ml/rules.md").read_text()
SCHEMA = {
    "type": "object",
    "properties": {
        "choice": {"type": "integer"},
        "reason": {"type": "string"},
        "speech": {"type": "string", "maxLength": 240},
        "next": {
            "type": "array",
            "items": {"type": "integer"},
            "maxItems": 2,
            "uniqueItems": True,
        },
    },
    "required": ["choice", "reason", "next", "speech"],
    "additionalProperties": False,
}


@app.get("/health")
def health():
    return {"model": MODEL, "provider": "ollama", "server": URL}


@app.post("/invoke")
async def invoke(data: dict):
    if len(json.dumps(data, ensure_ascii=False)) > 24000:
        raise HTTPException(400, "Observation too large")
    try:
        await asyncio.wait_for(semaphore.acquire(), timeout=2)
    except asyncio.TimeoutError:
        raise HTTPException(503, "Модель занята; агент продолжает действие")
    try:
        try:
            async with httpx.AsyncClient(timeout=float(CONFIG.get("request_timeout",45)), trust_env=False) as client:
                body = {
                    "model": MODEL,
                    "stream": False,
                    "keep_alive": "30m",
                    "format": SCHEMA,
                    "messages": [
                        {"role": "system", "content": RULES},
                        {
                            "role": "user",
                            "content": json.dumps(
                                data, ensure_ascii=False, separators=(",", ":")
                            ),
                        },
                    ],
                    "options": {
                        "num_ctx": 4096,
                        "num_predict": 140,
                        "temperature": 0.6,
                    },
                }
                if MODEL.startswith("qwen3"):
                    body["think"] = False
                response = await client.post(URL + "/api/chat", json=body)
                response.raise_for_status()
                answer = json.loads(response.json()["message"]["content"])
                if not isinstance(answer, dict):
                    raise ValueError("Answer must be an object")
                if not isinstance(answer.get("speech", ""), str):
                    raise ValueError("Speech must be text")
                choice = answer.get("choice")
                if type(choice) != int or not 0 <= choice < len(
                    data.get("candidates", [])
                ):
                    raise ValueError("Bad choice")
                following = answer.get("next", [])
                if not isinstance(following, list) or any(
                    type(i) != int or not 0 <= i < len(data["candidates"])
                    for i in following
                ):
                    raise ValueError("Bad plan")
                return {
                    "choice": choice,
                    "next": following[:2],
                    "reason": str(answer.get("reason", ""))[:250],
                    "model": MODEL,
                    "speech": str(answer.get("speech", ""))[:240],
                }
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            raise HTTPException(
                503, "Модель недоступна или ответ не прошёл проверку"
            ) from exc

    finally:
        semaphore.release()
