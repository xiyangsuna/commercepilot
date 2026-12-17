#!/usr/bin/env python3
"""汇总韧性验收证据：records/*.json → obstacle-matrix.json + resilience-summary.md。

指标口径：
- 绕路成功率 = detour_completed / 全部障碍任务（单路阻断下绕开完成）
- 任务完成率 = (detour_completed + bounded_close) / 全部（终态明确且
  0 中断 0 无声放弃；bounded_close 是穷尽后的合法收尾）
- 平均尝试路线数 = routes_attempted 均值（distinct route_id；legacy
  口径为修复尝试数）
- 用户触点数 = touchpoints_required 合计（与上一轮 touchpoint 口径一致）
- 路线切换事件覆盖率 = 有 route.switched 或路线尝试记录的任务 / 全部
回归结果由 regression/ 下的复跑产物并入（10 问题 + 21 矩阵）。
"""
import glob
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))


def load_records():
    recs = []
    for path in sorted(glob.glob(os.path.join(HERE, "records", "*.json"))):
        with open(path) as f:
            recs.append(json.load(f))
    order = {f"O{i}": i for i in range(1, 20)}
    order.update({f"L{i}": 100 + i for i in range(1, 10)})
    recs.sort(key=lambda r: order.get(r.get("id", ""), 999))
    return recs


def metrics(recs):
    total = len(recs)
    detour = [r for r in recs if r.get("outcome") == "detour_completed"]
    bounded = [r for r in recs if r.get("outcome") == "bounded_close"]
    failed = [r for r in recs if r.get("outcome") not in
              ("detour_completed", "bounded_close")]
    routes = [r.get("routes_attempted") or 0 for r in recs]
    covered = [r for r in recs if r.get("route_switch_visible")]
    return {
        "total_tasks": total,
        "detour_completed": len(detour),
        "bounded_close": len(bounded),
        "failed": len(failed),
        "detour_success_rate": round(len(detour) / total, 4) if total else 0,
        "task_completion_rate": round((len(detour) + len(bounded)) / total, 4)
        if total else 0,
        "avg_routes_attempted": round(sum(routes) / total, 2) if total else 0,
        "avg_attempts_total": round(
            sum(r.get("attempts_total") or 0 for r in recs) / total, 2)
        if total else 0,
        "user_touchpoints_total": sum(
            r.get("touchpoints_required") or 0 for r in recs),
        "user_touchpoints_one_click": sum(
            r.get("touchpoints_one_click") or 0 for r in recs),
        "route_switch_coverage": round(len(covered) / total, 4) if total else 0,
        "stalls_total": sum(r.get("stalls_over_60s") or 0 for r in recs),
        "passed": sum(1 for r in recs if r.get("pass")),
    }


def load_regression():
    out = {}
    for name in ("ten-questions-rerun.json", "scenario-matrix-rerun.json",
                 "pytest-regression.json"):
        path = os.path.join(HERE, "regression", name)
        if os.path.exists(path):
            with open(path) as f:
                out[name] = json.load(f)
    return out


def main():
    recs = load_records()
    m = metrics(recs)
    regression = load_regression()
    matrix = {
        "generated_from": "pytest 障碍层（test_agent_resilience.py，真实 PG）"
                          " + 活体层（试用栈真跑 harness.py）",
        "standard": "每任务期望绕路完成或有界收尾；0 中断（终态明确）、"
                    "0 无声放弃（事件流无 >60s 空洞且终态事件存在）",
        "metrics": m,
        "tasks": recs,
        "regression": regression,
    }
    with open(os.path.join(HERE, "obstacle-matrix.json"), "w") as f:
        json.dump(matrix, f, ensure_ascii=False, indent=1)

    lines = [
        "# 韧性验收汇总（agent-resilience）",
        "",
        "## 指标",
        "",
        f"- 障碍任务总数：{m['total_tasks']}（通过 {m['passed']}）",
        f"- 绕路成功率：{m['detour_success_rate']:.1%}"
        f"（绕路完成 {m['detour_completed']} / {m['total_tasks']}）",
        f"- 任务完成率：{m['task_completion_rate']:.1%}"
        f"（绕路完成 {m['detour_completed']} + 有界收尾 {m['bounded_close']}"
        f"；失败 {m['failed']}）",
        f"- 平均尝试路线数：{m['avg_routes_attempted']}"
        f"（平均总尝试 {m['avg_attempts_total']} 次）",
        f"- 用户触点数：{m['user_touchpoints_total']}"
        f"（其中一键可完成 {m['user_touchpoints_one_click']}）",
        f"- 路线切换事件覆盖率：{m['route_switch_coverage']:.1%}",
        f"- >60s 事件空洞（卡死）总数：{m['stalls_total']}",
        "",
        "## 逐项结果",
        "",
        "| ID | 任务 | 阻断 | 结果 | 路线数 | 路线类型 | 触点 | 终态 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in recs:
        lines.append(
            f"| {r.get('id')} | {r.get('name')} | {r.get('blockage')} "
            f"| {r.get('outcome')} | {r.get('routes_attempted')} "
            f"| {','.join(r.get('route_types') or []) or '-'} "
            f"| {r.get('touchpoints_required')} "
            f"| {r.get('final_status')} |")
    lines += ["", "## 上一轮回归", ""]
    if regression:
        for name, data in regression.items():
            summary = data.get("summary") or data
            lines.append(f"- {name}: {json.dumps(summary, ensure_ascii=False)[:300]}")
    else:
        lines.append("- （回归产物未生成）")
    lines += [
        "",
        "## 口径说明",
        "",
        "- 故障注入只用测试替身/真实未配置状态，不改生产代码加后门；"
        "注入的是故障不是假数据，结论仍走证据硬门（O14 验证全阻断不编造）。",
        "- 路线口径优先 route.* 事件（route.planned/switched/attempted/"
        "exhausted）；无 route 事件的任务（网关重试/看门狗/模型回退）"
        "以 route_basis_note 标注其恢复机制。",
        "- 有界收尾 = 路线穷尽后行动卡（缺什么/为什么/已尝试路线/下一步），"
        "计入任务完成但不计入绕路成功。",
    ]
    with open(os.path.join(HERE, "resilience-summary.md"), "w") as f:
        f.write("\n".join(lines) + "\n")
    print(json.dumps(m, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
