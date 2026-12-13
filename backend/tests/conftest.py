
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
    # v0.2：测试全离线——真实源默认禁用（回退演示），真实路径由各测试 monkeypatch 注入假源
    monkeypatch.setenv("SHOPME_OFFLINE", "1")
    monkeypatch.delenv("SHOPME_API_KEY", raising=False)
    monkeypatch.delenv("SORFTIME_KEY", raising=False)
    monkeypatch.delenv("SORFTIME_ACCOUNT_SK", raising=False)
    from app import db
    from app.agents import graph, pipeline_graph
    graph.reset_graph()
    pipeline_graph.reset_pipeline_graph()
    db.init_db()
    from app.services.knowledge import load_seed_playbooks
    load_seed_playbooks()
    from app.services.support import seed_tickets
    seed_tickets()
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        yield c
    graph.reset_graph()
    pipeline_graph.reset_pipeline_graph()
