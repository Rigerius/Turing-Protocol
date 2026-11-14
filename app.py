import asyncio
import hashlib
import os
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware

from database import Base, engine, get_db
from game import game_loop, setup_game, initialize_rooms, rooms
from ml.ollama_service import AgentDirector
from models import User


@asynccontextmanager
async def lifespan(app: FastAPI):
    await initialize_rooms()
    room = rooms["default"]

    director = AgentDirector()
    app.state.director = director

    director.register(room)

    try:
        await director.start()
    except BaseException:
        director.unregister(room)
        raise

    game_task = asyncio.create_task(
        game_loop(),
        name="game-loop",
    )

    try:
        yield
    finally:
        try:
            await director.close()
        finally:
            director.unregister(room)
            game_task.cancel()

            try:
                await game_task
            except asyncio.CancelledError:
                pass


app = FastAPI(title="Turing Protocol", lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=os.environ["SESSION_SECRET"],)
app.mount("/static", StaticFiles(directory="static"), name="static")

templates = Jinja2Templates(directory="templates")
Base.metadata.create_all(bind=engine)


def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode()).hexdigest()


def current_user(request: Request, db: Session):
    user_id = request.session.get("user_id")
    if not user_id:
        return None
    return db.query(User).filter(User.id == user_id).first()


def base_context(request: Request, db: Session, **extra):
    return {
        "request": request,
        "current_year": datetime.now().year,
        "user": current_user(request, db),
        **extra,
    }


@app.get("/", response_class=HTMLResponse)
def index(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(request, "index.html", base_context(request, db))


@app.get("/register", response_class=HTMLResponse)
def register_page(request: Request, ok: int = 0, db: Session = Depends(get_db)):
    return templates.TemplateResponse(request, "register.html", base_context(request, db, ok=ok))


@app.post("/register", response_class=HTMLResponse)
def register_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    if db.query(User).filter(User.username == username).first():
        return templates.TemplateResponse(
            request, "register.html",
            base_context(request, db,
                         error="Пользователь с таким именем уже существует",
                         username=username),
            status_code=400,
        )
    user = User(username=username, password=hash_password(password))
    db.add(user)
    db.commit()
    return RedirectResponse(url="/register?ok=1", status_code=303)


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(request, "login.html", base_context(request, db))


@app.post("/login", response_class=HTMLResponse)
def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.username == username).first()
    if not user or user.password != hash_password(password):
        return templates.TemplateResponse(
            request, "login.html",
            base_context(request, db,
                         error="Неверное имя пользователя или пароль",
                         username=username),
            status_code=400,
        )
    request.session["user_id"] = user.id
    return RedirectResponse(url="/", status_code=303)


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse(url="/", status_code=303)


# ---------- игра ----------
@app.get("/game", response_class=HTMLResponse)
def game_page(request: Request, db: Session = Depends(get_db)):
    if not request.session.get("user_id"):
        return RedirectResponse(url="/login", status_code=303)
    return templates.TemplateResponse(request, "game.html", base_context(request, db))


setup_game(app)