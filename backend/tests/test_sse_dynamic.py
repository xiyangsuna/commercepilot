"""deep2-dynamic（R 线）：全局实时流快照差分与事件格式化。"""
import asyncio
import json

from app import live_router as sse


def test_live_snapshot_real_sources():
    snap = sse.live_snapshot()
    assert set(snap) >= {"counts", "tasks", "agent", "loop", "alerts", "hotspots", "ts"}
    assert snap["counts"]["approvals_total"] >= 0
    assert isinstance(snap["tasks"]["by_status"], dict)


def test_diff_no_change_no_events():
    snap = sse.live_snapshot()
    assert sse.diff_snapshots(snap, snap) == []


def test_diff_counts_change_event():
    snap = sse.live_snapshot()
    cur = json.loads(json.dumps(snap))
    cur["counts"]["pending_tickets"] += 1
    events = sse.diff_snapshots(snap, cur)
    assert events and events[0][0] == "approvals.count_changed"
    assert events[0][1]["counts"]["pending_tickets"] == snap["counts"]["pending_tickets"] + 1


def test_diff_loop_and_hotspots_events():
    snap = sse.live_snapshot()
    cur = json.loads(json.dumps(snap))
    cur["loop"] = {"runs": [{"run_id": "r1", "status": "running", "steps": 3, "rounds": 2}]}
    cur["hotspots"] = {"signature": "x:1", "top": []}
    types = [t for t, _ in sse.diff_snapshots(snap, cur)]
    assert "loop.round" in types and "hotspots.changed" in types


def test_format_live_event():
    text = sse.format_live_event(7, "tasks.changed", {"tasks": {"by_status": {}}})
    assert text.startswith("id: 7\nevent: tasks.changed\n")
    data = json.loads(text.split("data: ")[1])
    assert data["seq"] == 7 and data["type"] == "tasks.changed"


def test_live_stream_first_event_snapshot():
    async def first():
        gen = sse.live_event_stream(poll_s=0.01, max_polls=1)
        return await gen.__anext__()
    text = asyncio.run(first())
    assert "event: snapshot" in text
    data = json.loads(text.split("data: ")[1])
    assert "counts" in data["snapshot"]
