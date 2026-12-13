
from ..seed import build_brands

def list_brands(market="all"):
    items = build_brands()
    if market in ("cross_border","domestic"):
        sub=[b for b in items if b["market"]==market]
        total_vol=sum(b["volume"] for b in sub) or 1
        items=[{**b,"sov":round(b["volume"]/total_vol,4)} for b in sub]
    public=[{k:b[k] for k in ("name","category","market","volume","sov","sentiment","hotspot_count","price_band","is_demo")} for b in items]
    return {"items": public, "total": len(public)}

def brand_detail(name: str):
    brands = build_brands()
    match = next((b for b in brands if b["name"]==name), None)
    if not match: return None
    competitors=[{"name":b["name"],"volume":b["volume"],"sov":b["sov"],"sentiment_positive":b["sentiment"]["positive"],"price_band":b["price_band"]}
                 for b in brands if b["category"]==match["category"] and b["name"]!=name]
    return {"name":match["name"],"category":match["category"],"market":match["market"],"volume":match["volume"],
            "sov":match["sov"],"sentiment":match["sentiment"],"price_band":match["price_band"],
            "sentiment_trend":match["sentiment_trend"],"related_hotspots":match["related_hotspots"],
            "competitors":competitors,"is_demo":True}
