from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy import create_engine, text
from sqlalchemy.engine.url import make_url
import os

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+psycopg://turing:turing_pass@localhost:5432/turing_db"
)

def ensure_database_exists():
    url = make_url(DATABASE_URL)
    db_name = url.database
    maintenance_url = url.set(database="postgres")
    temp_engine = create_engine(maintenance_url, isolation_level="AUTOCOMMIT")
    with temp_engine.connect() as conn:
        if not conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :dbname"), {"dbname": db_name}).scalar():
            conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    temp_engine.dispose()

ensure_database_exists()

engine = create_engine(DATABASE_URL)

SessionLocal = sessionmaker(bind=engine)

Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()