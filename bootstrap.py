"""Однократная инициализация общей БД и секретов."""
import os
import secrets
from pathlib import Path
from database import initialize


def main():
    root = Path(os.getenv("SECRET_DIR", "/run/turing"))
    root.mkdir(parents=True, exist_ok=True)
    for name in ("key", "admin_password"):
        path = root / name
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            continue
        with os.fdopen(fd, "w") as stream:
            stream.write(secrets.token_hex(32))
    initialize()


if __name__ == "__main__":
    main()
