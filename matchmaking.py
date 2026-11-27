"""Служебный подбор: одна активная партия на аккаунт, четыре человеческих места."""
import hmac
import os
from pathlib import Path
from fastapi import FastAPI, Depends, Header, HTTPException
import room_repository as repo

TOKEN = os.getenv("SERVICE_TOKEN") or Path(os.getenv("SECRET_FILE", "/run/turing/key")).read_text().strip()


def authorized(authorization: str = Header(default="")):
    if not hmac.compare_digest(authorization, "Bearer " + TOKEN):
        raise HTTPException(403, "Служебная авторизация обязательна")


app = FastAPI(dependencies=[Depends(authorized)])


@app.post("/room")
def room(data: dict):
    try:
        return repo.allocate(data.get("user_id"))
    except ValueError as error:
        raise HTTPException(409, str(error))


@app.post("/save/{room_id}")
def save(room_id: str, data: dict):
    return {"ok":repo.save_snapshot(room_id, data)}


@app.post("/finish/{room_id}")
def finish(room_id: str, data: dict):
    players = data.get("players", [])
    if not isinstance(players,list) or any(not isinstance(p,dict) for p in players):
        raise HTTPException(400,"Некорректные результаты")
    try:
        repo.finish_room(room_id, players, data.get("snapshot"))
    except ValueError as error:
        raise HTTPException(404,str(error))
    return {"ok":True}
