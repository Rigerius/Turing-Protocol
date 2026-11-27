"""Сервис auth: регистрация, пароли и профиль; внешний вход через app.py."""

import hashlib
import hmac
import os
import re
import secrets
from fastapi import FastAPI, HTTPException
from sqlalchemy.exc import IntegrityError
from database import SessionLocal
from models import User, Profile

app = FastAPI()


def encode(password):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt.encode(), 260000
    ).hex()
    return f"pbkdf2${salt}${digest}"


def verify(password, stored):
    if not isinstance(stored, str) or not isinstance(password, str) or len(password) > 128:
        return False
    try:
        if stored.startswith("pbkdf2$"):
            _, salt, digest = stored.split("$")
            actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 260000).hex()
        else:
            digest, actual = stored, hashlib.sha256(password.encode()).hexdigest()
        return hmac.compare_digest(actual.encode("utf-8"), digest.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def admin_password():
    from pathlib import Path
    value = os.getenv("ADMIN_PASSWORD")
    if value:
        return value
    return Path(os.getenv("ADMIN_PASSWORD_FILE", "/run/turing/admin_password")).read_text().strip()


@app.post("/register")
def register(data: dict):
    name, password, email = (
        str(data.get("username", "")).strip(),
        str(data.get("password", "")),
        str(data.get("email", "")).strip(),
    )
    if (
        not re.fullmatch(r"[\w-]{3,32}", name)
        or name.lower() == "admin"
        or not 6 <= len(password) <= 128
    ):
        raise HTTPException(
            400, "Имя: 3–32 символа; пароль: 6–128. Имя admin зарезервировано."
        )
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or len(email) > 254:
        raise HTTPException(400, "Укажите корректную почту")
    with SessionLocal() as db:
        user = User(username=name, password=encode(password))
        db.add(user)
        try:
            db.flush()
            db.add(Profile(user_id=user.id, email=email))
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "Имя уже занято")
    return {"ok": True}


@app.post("/login")
def login(data: dict):
    name, password = str(data.get("username", "")), str(data.get("password", ""))
    if len(password) > 128:
        raise HTTPException(401, "Неверное имя или пароль")
    if name == "admin" and hmac.compare_digest(
        password.encode("utf-8"), admin_password().encode("utf-8")
    ):
        return {"id": 0, "username": "admin", "admin": True}
    with SessionLocal() as db:
        user = db.query(User).filter_by(username=name).first()
        if not user or len(password) > 128 or not verify(password, user.password):
            raise HTTPException(401, "Неверное имя или пароль")
        if user.username.lower() == "admin":
            raise HTTPException(403, "Зарезервированный аккаунт")
        if not user.password.startswith("pbkdf2$"):
            user.password = encode(password)
            db.commit()
        return {"id": user.id, "username": user.username, "admin": False}


@app.get("/profile/{user_id}")
def profile(user_id: int):
    if user_id == 0:
        return {"username": "admin", "wins": 0, "losses": 0, "elo": 1000, "email": ""}
    with SessionLocal() as db:
        user = db.get(User, user_id)
        if not user:
            raise HTTPException(404, "Аккаунт не найден")
        p = db.get(Profile, user_id)
        return {
            "username": user.username,
            "email": p.email if p else "",
            "wins": p.wins if p else 0,
            "losses": p.losses if p else 0,
            "elo": p.elo if p else 1000,
        }
