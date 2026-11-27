from datetime import datetime, timezone
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String

from database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    username = Column(String, unique=True, nullable=False)
    password = Column(String, nullable=False)

class GameRoomRecord(Base):
    __tablename__ = "game_rooms"

    id = Column(String(32), primary_key=True)
    status = Column(String(16), nullable=False, default="lobby")
    host_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    started_at = Column(DateTime(timezone=True), nullable=True)

from sqlalchemy import JSON, Boolean


class Profile(Base):
    __tablename__ = "profiles"
    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    email = Column(String, default="")
    wins = Column(Integer, default=0)
    losses = Column(Integer, default=0)
    elo = Column(Integer, default=1000)


class Match(Base):
    __tablename__ = "matches"
    id = Column(String, primary_key=True)
    status = Column(String, default="running")
    snapshot = Column(JSON, default=dict)


class AgentMemory(Base):
    __tablename__ = "agent_memory"
    id = Column(Integer, primary_key=True)
    agent = Column(String, index=True)
    room = Column(String, index=True)
    episode = Column(JSON)


class MatchResult(Base):
    __tablename__ = "match_results"
    id = Column(String, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    won = Column(Boolean)


class RoomMember(Base):
    """Место навсегда занято в рамках конкретной партии, даже после смерти."""
    __tablename__ = "room_members"
    room_id = Column(String(32), ForeignKey("game_rooms.id"), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    joined_at = Column(DateTime(timezone=True), nullable=False,
                       default=lambda: datetime.now(timezone.utc))


class ActiveRoom(Base):
    """Одна незавершённая партия на аккаунт."""
    __tablename__ = "active_rooms"
    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    room_id = Column(String(32), ForeignKey("game_rooms.id"), nullable=False, index=True)
