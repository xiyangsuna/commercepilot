"""P0-7/P0-8 证据脚本：商家导出样本 CSV → 导入 → outcome 回填 → 复盘报表。

全部为构造的测试数据（非真实商家数据）。运行：
    cd backend && python evidence/review-watchlist/run_evidence.py
产物：import-report.json / review-report-sample.json / summary.md
"""
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent.parent
sys.path.insert(0, str(BACKEND))
os.environ["COMMERCEPILOT_DB_PATH"] = str(
    Path(tempfile.mkdtemp()) / "evidence.db")
os.environ["SHOPME_OFFLINE"] = "1"

from app import cases, db  # noqa: E402
from app.automation import get_last_push_status, push_with_retry  # noqa: E402
from app.services import review, sales, watchlist  # noqa: E402


def main():
    db.init_db()

    # 1) 导入两份商家导出样本（淘宝列名 + 拼多多列名），再重复导入验证去重
    taobao = (HERE / "sample_sales_taobao.csv").read_bytes()
    pdd = (HERE / "sample_sales_pdd.csv").read_bytes()
    r1 = sales.import_sales_csv(taobao, source="evidence-taobao-sample")
    r2 = sales.import_sales_csv(pdd, source="evidence-pdd-sample")
    r3 = sales.import_sales_csv(taobao, source="evidence-taobao-sample")
    import_report = {"taobao_first": r1, "pdd": r2, "taobao_repeat": r3}
    (HERE / "import-report.json").write_text(
        json.dumps(import_report, ensure_ascii=False, indent=2),
        encoding="utf-8")

    # 2) 沉淀 4 个 go 结论案例并回填 outcome（3 盈利 1 亏损）
    outcomes = [
        ("车载香氛", "车载香氛固体香薰", 9, 132.0),
        ("座椅收纳", "座椅缝隙收纳盒", 6, 77.4),
        ("宠物喂食器", "宠物智能喂食器", 3, -142.0),
        ("后备箱收纳", "后备箱收纳箱", 2, 61.8),
    ]
    for i, (kw, product, units, profit) in enumerate(outcomes):
        cid = cases.save_case_from_analysis({
            "id": f"evidence-{i}", "question": f"{kw} 入场时机",
            "keyword": kw, "conclusion": "建议入场（测试数据）",
            "candidate": {"verdict": "go"},
            "confidence": {"score": 0.7}})
        cases.record_outcome(cid, True, listed_at="2026-12-05",
                             product=product, actual_units=units,
                             actual_gross_profit=profit,
                             note="证据样本回填（测试数据）")

    # 3) watchlist + 热点商家化排序（样本热点为构造数据）
    watchlist.add_item("category", "汽车用品")
    watchlist.add_item("keyword", "宠物")
    sample_hotspots = [
        {"id": "s1", "topic": "美妆新品发布", "category": "美妆",
         "heat": 99, "velocity": 2.0, "market": "domestic", "brands": []},
        {"id": "s2", "topic": "车载香氛成冬季爆款", "category": "汽车用品",
         "heat": 61, "velocity": 3.4, "market": "domestic", "brands": []},
        {"id": "s3", "topic": "宠物喂食器销量暴涨", "category": "宠物用品",
         "heat": 55, "velocity": 2.8, "market": "domestic", "brands": []},
    ]
    ranked = watchlist.rank_hotspots(sample_hotspots)

    # 4) 推送重试演示（假通道前两次失败第三次成功）
    calls = {"n": 0}

    def flaky(payload):
        calls["n"] += 1
        if calls["n"] < 3:
            raise ConnectionError("证据样本模拟推送失败")
        return {"mode": "direct", "any_sent": True}

    push_rec = push_with_retry(flaky, {"date": "2026-12-13"},
                               sleep=lambda s: None)

    report = review.review_report()
    report["evidence_note"] = "本报表全部基于构造测试数据，非真实商家经营数据"
    report["watchlist_ranked_sample"] = ranked
    report["push_retry_sample"] = push_rec
    report["push_status"] = get_last_push_status()
    (HERE / "review-report-sample.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8")

    hr = report["hit_rate"]
    lines = [
        "# P0-7/P0-8 证据汇总（测试数据）",
        "",
        "> 全部数据为构造的商家导出样本与回填样本，非真实经营数据。",
        "",
        "## 导入",
        f"- 淘宝样本首次导入：成功 {r1['imported']}，失败 {len(r1['failed'])}"
        f"（坏行演示），去重 {r1['deduped']}",
        f"- 拼多多样本导入：成功 {r2['imported']}",
        f"- 淘宝样本重复导入：成功 {r3['imported']}，去重跳过 {r3['deduped']}",
        "",
        "## 复盘",
        f"- go 结论命中率：{hr['hit_rate']}（样本 {hr['sample_size']}，"
        f"命中 {hr['hits']}）",
        "- 品类毛利排行：",
    ]
    for g in report["category_profit_ranking"]:
        lines.append(
            f"  - {g['category']}：销量 {g['quantity']}，金额 {g['amount']}，"
            f"退款率 {g['refund_rate']:.1%}，毛利 {g['gross_profit']}")
    lines += [
        "",
        "## 热点商家化（样本热点）",
        f"- watchlist 命中 {ranked['matched_count']} 条，排序首条："
        f"{ranked['items'][0]['topic']}"
        f"（命中词 {[t['term'] for t in ranked['items'][0]['watchlist_match']['matched_terms']]}，"
        f"一键分析 keyword={ranked['items'][0]['analysis_params']['keyword']}）",
        "",
        "## 推送重试",
        f"- 假通道两次失败后成功：status={push_rec['status']}，"
        f"attempts={push_rec['attempts']}",
        "",
        "明细见 import-report.json 与 review-report-sample.json。",
    ]
    (HERE / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
