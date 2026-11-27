"""Одно подключение по конфигурации; отдельная сессия на операцию."""
import os
from sqlalchemy import create_engine, inspect, String, JSON
from sqlalchemy.orm import declarative_base, sessionmaker

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+psycopg://turing:turing_pass@db:5432/turing_db")
engine = create_engine(DATABASE_URL, pool_pre_ping=True,
    connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {})
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
Base = declarative_base()


def initialize():
    import models
    inspector = inspect(engine)
    for table in Base.metadata.sorted_tables:
        if not inspector.has_table(table.name):
            continue
        columns = {c["name"]: c for c in inspector.get_columns(table.name)}
        missing = set(table.columns.keys()) - set(columns)
        if missing:
            raise RuntimeError(f"Несовместимая таблица {table.name}: нет {sorted(missing)}. Нужна миграция или отдельная новая БД; данные не удалены.")
        if table.name == "matches" and (not isinstance(columns["id"]["type"], String)
                                       or not isinstance(columns["snapshot"]["type"], JSON)):
            raise RuntimeError("Таблица matches от другой версии. Нужна миграция или новая БД; данные не удалены.")
    Base.metadata.create_all(engine)
