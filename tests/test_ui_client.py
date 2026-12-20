"""Phase 5: UI stays an HTTP client (no catalog/retriever imports)."""

from __future__ import annotations

import ast
from pathlib import Path


def test_ui_app_is_http_client_only() -> None:
    path = Path(__file__).resolve().parents[1] / "ui" / "app.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported.add(node.module.split(".")[0])
    assert "zomato_reco" not in imported
    assert "httpx" in imported or "requests" in imported
