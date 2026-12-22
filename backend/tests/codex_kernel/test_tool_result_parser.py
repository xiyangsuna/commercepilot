"""工具结果契约测试（P1 §1.8）：P0 真实样本 fixture + 漂移/异常形态。

P0 事故 fixture：Wall time/Output:{"result":...} 包装必须解析命中；
格式漂移样本走结构化错误（诚实收尾），绝不静默重试 delegate。
"""
import json
import os

from app.codex_kernel import tool_result_parser as parser

_FIXTURES = json.load(open(os.path.join(
    os.path.dirname(__file__), "fixtures", "tool_outputs.json"),
    encoding="utf-8"))


def test_p0_walltime_result_wrapper_parses():
    """P0 事故形态：Wall time/Output/result 包装解析命中。"""
    r = parser.parse_delegate_output(_FIXTURES["delegate_walltime_result"])
    assert r.ok, r.error
    assert "conclusion" in r.data
    assert r.gate and r.gate["provenance"]["source"] == "delegate_qoder"


def test_p0_tool_walltime_result_parses():
    r = parser.parse_tool_output(_FIXTURES["tool_walltime_result"])
    assert r.ok, r.error
    assert r.data is not None


def test_p0_mcp_item_results_parse():
    for key in ("mcp_result_qoder-selection", "mcp_result_qoder-support",
                "mcp_result_qoder-chat"):
        r = parser.parse_delegate_output(_FIXTURES[key])
        assert r.ok, (key, r.error)
        assert r.data.get("credits") is not None


def test_empty_output():
    r = parser.parse_tool_output("")
    assert not r.ok and r.error_kind == "empty"
    r = parser.parse_tool_output(None)
    assert not r.ok and r.error_kind == "empty"


def test_tool_error_shape():
    r = parser.parse_tool_output('{"error": {"message": "boom"}}')
    assert not r.ok and r.error_kind == "tool_error"
    r = parser.parse_tool_output(
        {"isError": True, "content": [{"type": "text", "text": "失败"}]})
    assert not r.ok and r.error_kind == "tool_error"


def test_oversized_output_still_parses():
    big = "x" * 200000
    gate = json.dumps({"status": "ok",
                       "data": {"conclusion": big, "credits": 1.5},
                       "provenance": {"source": "delegate_qoder",
                                      "data_time": "2026-12-21T00:00:00Z",
                                      "content_hash": "abc"}})
    wrapped = f'Wall time: 1.0 seconds\nOutput:\n{{"result":{json.dumps(gate)}}}'
    r = parser.parse_delegate_output(wrapped)
    assert r.ok and len(r.data["conclusion"]) == 200000
    assert len(r.raw_excerpt) <= 1200


def test_format_drift_structured_error():
    """未来版本改包装（未知前缀/纯文本）→ format_drift，不猜不重试。"""
    r = parser.parse_delegate_output(
        "Elapsed: 3s\nResult payload follows:\n<not-json>")
    assert not r.ok and r.error_kind == "format_drift"
    r = parser.parse_delegate_output('{"result": "纯文本结果"}')
    assert not r.ok and r.error_kind == "format_drift"


def test_direct_gate_json():
    gate = json.dumps({"status": "ok", "data": {"conclusion": "结论"},
                       "provenance": {"source": "delegate_qoder",
                                      "data_time": "t",
                                      "content_hash": "h"}})
    r = parser.parse_delegate_output(gate)
    assert r.ok and r.data["conclusion"] == "结论"


def test_content_array_shape():
    inner = json.dumps({"status": "ok", "data": {"conclusion": "c"},
                        "provenance": {"source": "delegate_qoder",
                                       "data_time": "t",
                                       "content_hash": "h"}})
    r = parser.parse_delegate_output(
        {"content": [{"type": "text", "text": inner}]})
    assert r.ok and r.data["conclusion"] == "c"
