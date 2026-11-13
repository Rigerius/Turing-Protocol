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