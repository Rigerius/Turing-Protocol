from datetime import datetime, timezone
import secrets

from database import SessionLocal
from models import GameRoomRecord, User


def _data(room):
    return {
        "id": room.id,
        "status": room.status,
        "host_user_id": room.host_user_id,
    }


def ensure_default():
    with SessionLocal() as db:
        room = db.get(GameRoomRecord, "default")
        if room is None:
            room = GameRoomRecord(id="default", status="running")
            db.add(room)
            db.commit()
        return _data(room)


def get_room(room_id):
    with SessionLocal() as db:
        room = db.get(GameRoomRecord, room_id)
        return _data(room) if room is not None else None


def create_room(host_user_id):
    with SessionLocal() as db:
        room = GameRoomRecord(
            id=secrets.token_hex(16),
            status="lobby",
            host_user_id=host_user_id,
        )
        db.add(room)
        db.commit()
        return _data(room)


def user_exists(user_id):
    if type(user_id) is not int:
        return False
    with SessionLocal() as db:
        return db.get(User, user_id) is not None


def start_room(room_id, user_id):
    with SessionLocal() as db:
        room = db.get(GameRoomRecord, room_id)
        if room is None or room.host_user_id != user_id:
            return False
        room.status = "running"
        if room.started_at is None:
            room.started_at = datetime.now(timezone.utc)
        db.commit()
        return True


def set_host(room_id, user_id):
    with SessionLocal() as db:
        room = db.get(GameRoomRecord, room_id)
        if room is None:
            raise ValueError("Партия не найдена в БД")
        room.host_user_id = user_id
        db.commit()