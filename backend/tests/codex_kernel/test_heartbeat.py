"""心跳单测：3.5s 触发/审批 15s 保活/终态停/文案真实状态。"""
import time

from app.codex_kernel.heartbeat import HeartbeatManager, should_emit


def test_should_emit_rules():
    assert should_emit(10.0, 6.0, "running") is True       # 4s ≥ 3.5
    assert should_emit(10.0, 7.0, "running") is False      # 3s < 3.5
    assert should_emit(20.0, 9.0, "waiting_approval") is True   # 11s ≥ 10
    assert should_emit(20.0, 15.0, "waiting_approval") is False  # 5s < 10
    assert should_emit(100.0, 0.0, "terminal") is False


def test_heartbeat_emits_and_stops():
    emitted = []
    mgr = HeartbeatManager(
        emit_fn=lambda rid, et, p: emitted.append((rid, et, p)),
        interval=0.2, approval_interval=0.4, tick_s=0.05)
    state = {"v": "running"}
    mgr.start("run_hb", lambda: state["v"])
    time.sleep(0.55)
    assert len(emitted) >= 2
    assert all(et == "host_heartbeat" for _r, et, _p in emitted)
    assert "已等待" in emitted[0][2]["label"]
    # touch 重置计时
    mgr.touch("run_hb")
    n = len(emitted)
    time.sleep(0.12)
    assert len(emitted) == n
    # 终态停
    state["v"] = "terminal"
    time.sleep(0.3)
    n2 = len(emitted)
    time.sleep(0.3)
    assert len(emitted) == n2
    mgr.stop("run_hb")


def test_heartbeat_approval_keepalive_label():
    emitted = []
    mgr = HeartbeatManager(
        emit_fn=lambda rid, et, p: emitted.append(p),
        interval=0.1, approval_interval=0.2, tick_s=0.05)
    mgr.start("run_ap", lambda: "waiting_approval")
    time.sleep(0.45)
    assert emitted and "等待审批" in emitted[0]["label"]
    mgr.stop("run_ap")
