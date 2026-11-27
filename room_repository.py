"""Атомарный подбор и результаты в одной PostgreSQL-БД."""
from datetime import datetime, timezone
import secrets
from sqlalchemy import select, func, text, delete
from database import SessionLocal
from models import User, GameRoomRecord, Match, Profile, MatchResult, RoomMember, ActiveRoom

CAPACITY = 4


def _lock(db):
    # Все операции подбора/завершения используют один транзакционный DB-lock.
    # Он защищает и выбор последнего места, и создание привязки аккаунта.
    if db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(734921011)"))
    elif db.bind.dialect.name != "sqlite":
        raise RuntimeError("Нужна PostgreSQL; SQLite допустима только в последовательных тестах")


def _match(db, room):
    match = db.get(Match, room.id)
    if match is None:
        match = Match(id=room.id, status=room.status, snapshot={})
        db.add(match)
        db.flush()
    return match


def _data(db, room):
    match = _match(db, room)
    members = list(db.scalars(select(RoomMember.user_id).where(RoomMember.room_id == room.id).order_by(RoomMember.joined_at, RoomMember.user_id)))
    return {"id":room.id, "status":room.status, "host_user_id":room.host_user_id,
            "started_at":room.started_at.timestamp() if room.started_at else None,
            "snapshot":match.snapshot or {}, "members":members}


def _import_legacy(db):
    # Не теряем места из снимков, сделанных предыдущим серверным комплектом.
    for room in db.scalars(select(GameRoomRecord).where(GameRoomRecord.status != "finished")):
        snapshot = _match(db, room).snapshot or {}
        for player in snapshot.get("players", []):
            uid = player.get("user_id")
            if type(uid) is not int or db.get(User, uid) is None:
                continue
            if db.get(RoomMember, (room.id, uid)) is None:
                db.add(RoomMember(room_id=room.id, user_id=uid))
            active = db.get(ActiveRoom, uid)
            if active is None:
                db.add(ActiveRoom(user_id=uid, room_id=room.id))
            elif active.room_id != room.id:
                raise ValueError("Аккаунт уже записан в две незавершённые партии; требуется разрешить конфликт")
        db.flush()


def allocate(user_id):
    with SessionLocal.begin() as db:
        _lock(db)
        if type(user_id) is not int or db.get(User, user_id) is None:
            raise ValueError("Нужен существующий аккаунт")
        _import_legacy(db)
        active = db.get(ActiveRoom, user_id)
        if active:
            room = db.get(GameRoomRecord, active.room_id)
            if room and room.status != "finished":
                return _data(db, room)
            db.delete(active)
            db.flush()
        # При наличии истории места привязка не может быть обойдена удалением сокета.
        existing = db.scalar(select(GameRoomRecord).join(RoomMember, RoomMember.room_id == GameRoomRecord.id)
                             .where(RoomMember.user_id == user_id, GameRoomRecord.status != "finished")
                             .order_by(GameRoomRecord.created_at))
        if existing:
            db.add(ActiveRoom(user_id=user_id, room_id=existing.id))
            return _data(db, existing)
        room = None
        for candidate in db.scalars(select(GameRoomRecord).where(GameRoomRecord.status == "running").order_by(GameRoomRecord.created_at, GameRoomRecord.id)):
            count = db.scalar(select(func.count()).select_from(RoomMember).where(RoomMember.room_id == candidate.id))
            if count < CAPACITY:
                room = candidate
                break
        if room is None:
            room = GameRoomRecord(id=secrets.token_hex(16), status="running", host_user_id=user_id,
                                  started_at=datetime.now(timezone.utc))
            db.add(room)
            db.flush()
            _match(db, room)
        db.add(RoomMember(room_id=room.id, user_id=user_id))
        db.add(ActiveRoom(user_id=user_id, room_id=room.id))
        db.flush()
        return _data(db, room)


def save_snapshot(room_id, snapshot):
    with SessionLocal.begin() as db:
        _lock(db)
        room = db.get(GameRoomRecord, room_id)
        if room is None or room.status == "finished":
            return False
        _match(db, room).snapshot = snapshot
        return True


def finish_room(room_id, players, snapshot=None):
    with SessionLocal.begin() as db:
        _lock(db)
        room = db.get(GameRoomRecord, room_id)
        if room is None:
            raise ValueError("Партия не найдена")
        match = _match(db, room)
        if room.status == "finished":
            return
        room.status = match.status = "finished"
        if snapshot is not None:
            match.snapshot = snapshot
        db.execute(delete(ActiveRoom).where(ActiveRoom.room_id == room_id))
        members = set(db.scalars(select(RoomMember.user_id).where(RoomMember.room_id == room_id)))
        for result in players:
            uid = result.get("user_id")
            if type(uid) is not int or uid not in members:
                continue
            key = f"{room_id}:{uid}"
            if db.get(MatchResult, key):
                continue
            profile = db.get(Profile, uid)
            if profile is None:
                profile = Profile(user_id=uid, wins=0, losses=0, elo=1000)
                db.add(profile)
            won = bool(result.get("won"))
            profile.wins += int(won)
            profile.losses += int(not won)
            profile.elo += round(24*(int(won)-1/(1+10**((1000-profile.elo)/400))))
            db.add(MatchResult(id=key, user_id=uid, won=won))
            db.flush()
