"""Vercel Python ASGI entrypoint for the AI Project Coordinator FastAPI backend."""
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"

for path_entry in (str(BACKEND_DIR), str(ROOT_DIR)):
    if path_entry not in sys.path:
        sys.path.insert(0, path_entry)

from app.main import app  # noqa: E402, F401
