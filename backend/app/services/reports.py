
from datetime import date
from .hotspots import top_hotspots
from .brands import list_brands
from .selection import analyze
from .support import sla
from . import perf_cache
from .. import db

_daily_sel_cache = perf_cache.TTLCache(ttl=600.0)


def _daily_candidates():
    """日报选品候选（deep2-perf：10 分钟缓存，与 dashboard KPI 同口径）。"""
    hit = _daily_sel_cache.get("daily")
    if hit is not None:
        return hit
    return _daily_sel_cache.set(
        "daily", analyze("宠物用品", "both", 10000)["candidates"])

def daily_report():
    hs=top_hotspots("all",5); brands=list_brands("all")["items"][:5]
    sel=_daily_candidates()
    go=[c for c in sel if c["verdict"]=="go"]
    tickets=db.list_tickets(); s=sla(tickets)
    lines=[f"# CommercePilot 每日运营报告 {date.today().isoformat()}","",
           "> 演示数据声明：本报告含 is_demo=true 的演示数据，结论基于演示品类库与公开源证据，真实接入数据另行标注。","",
           "## 热点 Top"]
    for h in hs:
        ev=h["evidence"][0] if h["evidence"] else {"source":"无","url":""}
        lines.append(f"- {h['topic']}（热度 {h['heat']}，速度 {h['velocity']}）[证据来源：{ev['source']} {ev['url']}，is_demo={str(h['is_demo']).lower()}]")
    lines+=["","## 品牌 SOV"]
    for b in brands:
        lines.append(f"- {b['name']}：SOV {b['sov']:.1%}，声量 {b['volume']} [证据来源：演示品牌库，is_demo=true]")
    lines+=["","## 选品 Go 清单"]
    for c in go[:5]:
        lines.append(f"- {c['name']}（{c['market']}）：总分 {c['total_score']}，毛利率 {c['profit']['margin_rate']:.1%} [证据来源：演示品类库测算，is_demo=true]")
    lines+=["","## 客服 SLA",f"- 平均首次响应 {s['avg_first_response_minutes']} 分钟，超时 {s['timeout_count']} 单，共 {s['total']} 单 [证据来源：工单系统]"]
    return {"date": date.today().isoformat(), "markdown": "\n".join(lines)}


# ================= 深度优化（模块 D）：卡片 payload / 周报 =================
from datetime import datetime, timedelta, timezone
from urllib.parse import quote as _quote


def _card_action_value(action, topic, keyword, market):
    return {"action": action, "topic": topic, "keyword": keyword,
            "market": market, "source": "hotspot_card"}


def build_feishu_hotspot_card(item: dict, explanation: dict = None) -> dict:
    """飞书交互卡片：热点条目 + 去选品/忽略/加 watchlist 三按钮。

    按钮 value 携带结构化动作，回调侧以 dispatch_card_action 分发。
    """
    topic = item.get("topic") or item.get("title") or ""
    params = item.get("analysis_params") or {}
    keyword = params.get("keyword") or topic
    market = params.get("market") or item.get("market") or "domestic"
    why = (explanation or item.get("explanation") or {}).get("summary", "")
    body = (f"**{topic}**\n热度 {item.get('heat')}｜速度 {item.get('velocity')}"
            f"｜类目 {item.get('category') or '—'}")
    if why:
        body += f"\n为什么推给你：{why}"
    buttons = []
    for action, label, btype in (("to_selection", "去选品", "primary"),
                                 ("ignore", "忽略", "default"),
                                 ("add_watchlist", "加 watchlist", "default")):
        buttons.append({"tag": "button",
                        "text": {"tag": "plain_text", "content": label},
                        "type": btype,
                        "value": _card_action_value(action, topic, keyword, market)})
    return {"msg_type": "interactive",
            "card": {"config": {"wide_screen_mode": True},
                     "header": {"template": "blue",
                                "title": {"tag": "plain_text",
                                          "content": "热点日报 · 可操作"}},
                     "elements": [{"tag": "markdown", "content": body},
                                  {"tag": "action", "actions": buttons}]}}


def build_dingtalk_hotspot_card(item: dict, base_url: str = "",
                                explanation: dict = None) -> dict:
    """钉钉 actionCard：三按钮以 actionURL 回调分发端点。"""
    topic = item.get("topic") or item.get("title") or ""
    params = item.get("analysis_params") or {}
    keyword = params.get("keyword") or topic
    market = params.get("market") or item.get("market") or "domestic"
    why = (explanation or item.get("explanation") or {}).get("summary", "")
    text = [f"### 热点：{topic}", "",
            f"热度 {item.get('heat')}｜速度 {item.get('velocity')}｜类目 {item.get('category') or '—'}"]
    if why:
        text += ["", f"为什么推给你：{why}"]
    base = (base_url or "").rstrip("/")

    def url(action):
        return (f"{base}/api/hotspots/deep/card-action?action={action}"
                f"&topic={_quote(topic)}&keyword={_quote(keyword)}"
                f"&market={market}")

    return {"msgtype": "actionCard",
            "actionCard": {"title": f"热点日报：{topic}",
                           "text": "\n".join(text), "btnOrientation": "1",
                           "btns": [{"title": "去选品", "actionURL": url("to_selection")},
                                    {"title": "忽略", "actionURL": url("ignore")},
                                    {"title": "加 watchlist", "actionURL": url("add_watchlist")}]}}


def build_hotspot_card_payloads(item: dict, base_url: str = "") -> dict:
    return {"topic": item.get("topic") or item.get("title") or "",
            "feishu": build_feishu_hotspot_card(item),
            "dingtalk": build_dingtalk_hotspot_card(item, base_url=base_url),
            "actions": ["to_selection", "ignore", "add_watchlist"],
            "note": "payload 按 connectors 既有卡片格式构造；真实发送需配置 webhook"}


def weekly_review_report(days: int = 7) -> dict:
    """周复盘报告：命中率 + 归因摘要 + 类目强弱 + 客服周报 + 沉淀记录。"""
    from . import review as review_svc
    from .sales import sales_summary
    now = datetime.now(timezone.utc)
    date_from = (now - timedelta(days=days)).date().isoformat()
    date_to = now.date().isoformat()
    hr = review_svc.hit_rate()
    cat = review_svc.category_review()
    support = review_svc.support_weekly(days)
    sales = sales_summary(date_from, date_to)
    attributions = []
    predictions = review_svc.list_predictions(limit=500)
    for p in predictions[:50]:
        att = review_svc.attribution_for_product(p["product"],
                                                 predictions=predictions)
        if att.get("computable"):
            attributions.append(att)
    conclusions = review_svc.list_conclusions(limit=20)
    lines = [f"# CommercePilot 周复盘报告（{date_from} ~ {date_to}）", "",
             "> 口径：销售/预测数据以系统内登记为准；样本数据须在导入时标注来源，"
             "本报告不区分演示与真实之外的口径，缺项在各节明示。", "",
             "## 结论命中率",
             f"- 命中率：{hr['hit_rate'] if hr['hit_rate'] is not None else '不可算'}"
             f"（样本 {hr['sample_size']}，go 结论 {hr['go_cases']}，{hr['note']}）",
             "", "## 销售概览（窗口内）",
             f"- 记录 {sales['record_count']} 条，销量 {sales['total_quantity']}，"
             f"金额 ¥{sales['total_amount']}，退款率 {sales['refund_rate']:.1%}",
             "", "## 利润偏差归因"]
    if attributions:
        for a in attributions:
            f = a["factors"]
            lines.append(
                f"- {a['product']}：预测 ¥{a['predicted_profit']} → 实际 "
                f"¥{a['actual_profit']}，偏差 ¥{a['variance']}；价格 {f['price']} / "
                f"销量 {f['volume']} / 退货 {f['return']} / 广告 {f['ad']} / "
                f"其他 {f['other_residual']}；主导因素：{a['dominant_label']}")
    else:
        lines.append("- 无可算归因（需先登记预测并有销售/成本/广告数据，缺项见归因接口）")
    lines += ["", "## 类目复盘"]
    for c in cat["categories"]:
        lines.append(
            f"- {c['category']}（{c['strength']}）：毛利 "
            f"{'¥' + str(c['gross_profit']) if c['gross_profit'] is not None else '不可算'}，"
            f"毛利率 {c['gross_margin_rate']}，命中率 {c['hit_rate']}"
            f"（样本 {c['hit_sample_size']}），退款率 {c['refund_rate']:.1%}")
    lines.append(f"- 未映射到类目的已回填案例：{cat['unmapped_cases']}")
    lines += ["", "## 客服周报",
              f"- 工单 {support['total_tickets']} 单，平均首次响应 "
              f"{support['avg_first_response_minutes']} 分钟，超时 {support['timeout_count']} 单",
              "", "## 结论沉淀"]
    written = [c for c in conclusions if c["status"] == "written"]
    if written:
        for c in written[:5]:
            lines.append(f"- 已沉淀：{c['title']}（playbook #{c['playbook_id']}）")
    else:
        lines.append("- 本期无已批准沉淀的复盘结论")
    return {"generated_at": now.isoformat(), "window_days": days,
            "date_from": date_from, "date_to": date_to,
            "markdown": "\n".join(lines),
            "summary": {"hit_rate": hr, "attribution_count": len(attributions),
                        "categories": len(cat["categories"]),
                        "written_conclusions": len(written),
                        "support": support}}


def push_weekly_review(days: int = 7) -> dict:
    """周报推送尝试：经连接器 notify；未配置如实 needs_config。"""
    report = weekly_review_report(days)
    from ..connectors.base import NotifyMessage, STATUS_NEEDS_CONFIG
    from ..connectors.registry import all_connectors, configured_connectors
    configured = configured_connectors()
    if not configured:
        missing = {}
        for conn in all_connectors():
            st = conn.status()
            if st["missing_env"]:
                missing[conn.id] = st["missing_env"]
        return {"pushed": False, "status": STATUS_NEEDS_CONFIG,
                "missing_env": missing,
                "note": "无连接器配置，周报已生成但未推送（不伪造送达）",
                "report": {"date_from": report["date_from"],
                           "date_to": report["date_to"]}}
    msg = NotifyMessage(title=f"CommercePilot 周复盘（{report['date_from']} ~ {report['date_to']}）",
                        body=report["markdown"][:4000], kind="weekly_review")
    results = []
    for conn in configured:
        res = conn.notify(msg)
        results.append(res.to_dict())
    return {"pushed": any(r["ok"] for r in results), "status": "attempted",
            "results": results,
            "report": {"date_from": report["date_from"],
                       "date_to": report["date_to"]}}
