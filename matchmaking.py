"""Каждая новая партия — отдельная запись; результаты идемпотентны при повторном HTTP-запросе."""

import uuid
from fastapi import FastAPI
from database import SessionLocal
from models import Match, Profile, MatchResult

app = FastAPI()


@app.post("/room")
async def room():
    """Создаёт новую партию. Какую комнату занять, решает web по числу игроков."""
    with SessionLocal() as db:
        current = Match(id=uuid.uuid4().hex, status="running", snapshot={})
        db.add(current)
        db.commit()
        return {"id": current.id, "snapshot": current.snapshot}


@app.post("/save/{room_id}")
async def save(room_id: str, data: dict):
    with SessionLocal() as db:
        match = db.get(Match, room_id)
        if match:
            match.snapshot = data
            db.commit()
    return {"ok": True}


@app.post("/finish/{room_id}")
async def finish(room_id: str, data: dict):
    with SessionLocal() as db:
        match = db.get(Match, room_id)
        if not match or match.status == "finished":
            return {"ok": True}
        match.status = "finished"
        for result in data.get("players", []):
            uid = result.get("user_id")
            if not uid:
                continue
            key = f"{room_id}:{uid}"
            if db.get(MatchResult, key):
                continue
            won = bool(result.get("won"))
            p = db.get(Profile, uid)
            if not p:
                p = Profile(user_id=uid, wins=0, losses=0, elo=1000)
                db.add(p)
            p.wins += int(won)
            p.losses += int(not won)
            # Elo против условного противника с рейтингом 1000.
            p.elo += round(24 * (int(won) - 1 / (1 + 10 ** ((1000 - p.elo) / 400))))
            db.add(MatchResult(id=key, user_id=uid, won=won))
        db.commit()
    return {"ok": True}
