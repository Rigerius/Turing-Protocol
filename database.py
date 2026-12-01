"""Одна PostgreSQL-база для сервисов. SQLite используется только в тестах."""

import os
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql+psycopg://turing:turing_pass@db:5432/turing_db"
)
engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    connect_args=(
        {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
    ),
)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
Base = declarative_base()


def initialize():
    import models

    Base.metadata.create_all(engine)


def save_snapshot(room_id, snapshot):
    """Прямой SQL-путь Game Server → Game DB, вне игрового тика."""
    from models import Match

    with SessionLocal() as db:
        match = db.get(Match, room_id)
        if match is not None and match.status == "running":
            match.snapshot = snapshot
            db.commit()
