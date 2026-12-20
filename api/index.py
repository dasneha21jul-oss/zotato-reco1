"""Vercel serverless entrypoint: serves zomato_reco's FastAPI app under /api."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from zomato_reco.main import create_app  # noqa: E402

app = create_app()
app.root_path = "/api"
