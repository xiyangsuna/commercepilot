
import os, sys
from pathlib import Path
import pytest

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path/"test.db"))
    monkeypatch.setenv("COMMERCEPILOT_CHECKPOINT_PATH", str(tmp_path/"ckpt.db"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    from app import db
    from app.agents import graph
    graph.reset_graph()
    db.init_db()
    from app.services.support import seed_tickets
    seed_tickets()
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        yield c
    graph.reset_graph()
