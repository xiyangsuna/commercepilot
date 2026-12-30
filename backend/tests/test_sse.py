import asyncio
import json
from app import db
from app.live_router import collect_events, event_stream, format_sse_event
from app.agents.analysis_graph import run_analysis
from tests.fakes import FakeProvider, install_fake


def _parse(text):
    ev = {}
    for line in text.strip().splitlines():
        if line.startswith("id:"):
            ev["id"] = int(line[3:].strip())
        elif line.startswith("event:"):
            ev["event"] = line[6:].strip()
        elif line.startswith("data:"):
            ev["data"] = json.loads(line[5:].strip())
    return ev


def test_sse_collect_and_resume(client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    result = run_analysis("宠物用品能做吗", "both")
    aid = result["id"]
    all_events = collect_events(aid, after_seq=0)
    assert len(all_events) == len(db.list_trace(aid)) >= 5
    first = _parse(all_events[0])
    assert first["id"] == 1 and first["data"]["seq"] == 1
    # 断线重连：after_seq 续传不重不漏
    resumed = collect_events(aid, after_seq=3)
    ids = [_parse(e)["id"] for e in resumed]
    assert ids == list(range(4, len(all_events) + 1))
    types = {_parse(e)["event"] for e in all_events}
    assert "plan" in types and "decision" in types


def test_sse_stream_terminates_with_done(client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    result = run_analysis("宠物用品能做吗", "both")
    async def main():
        chunks = []
        async for chunk in event_stream(result["id"], after_seq=0, poll_s=0.01):
            chunks.append(chunk)
        return chunks
    chunks = asyncio.run(main())
    assert chunks[-1].startswith("id:") and "event: done" in chunks[-1]
    assert any("event: plan" in c for c in chunks)
