
from datetime import date
from .hotspots import top_hotspots
from .brands import list_brands
from .selection import analyze
from .support import sla
from .. import db

def daily_report():
    hs=top_hotspots("all",5); brands=list_brands("all")["items"][:5]
    sel=analyze("宠物用品","both",10000)["candidates"]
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
