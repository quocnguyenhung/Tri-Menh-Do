"""Vercel Python Serverless Function entrypoint for Tri Mệnh Đồ."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.db import Database
from backend.handlers import AppContext
from backend.mailer import Mailer
from backend.settings import load_settings
from server import make_handler_class

_settings = load_settings()
_db = Database(_settings.db_path, slots_total=_settings.slots_total)
_mailer = Mailer(_settings, _db)
_ctx = AppContext(_settings, _db, _mailer)

# Vercel looks for a subclass of BaseHTTPRequestHandler named `handler`
handler = make_handler_class(_ctx)
