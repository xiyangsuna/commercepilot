
from datetime import datetime, timezone
from .. import db

def import_records(source_name: str, records: list):
    imported=0; errors=[]
    now=datetime.now(timezone.utc).isoformat()
    for i,rec in enumerate(records):
        if not isinstance(rec, dict):
            errors.append({"index":i,"reason":"记录不是对象"}); continue
        missing=[f for f in ("platform","title","url") if not rec.get(f)]
        if missing:
            errors.append({"index":i,"reason":f"缺少必填字段: {','.join(missing)}"}); continue
        if "likes" in rec and rec["likes"] is not None and not isinstance(rec["likes"], (int,float)):
            errors.append({"index":i,"reason":"likes 类型错误"}); continue
        clean={"platform":rec["platform"],"title":rec["title"],"url":rec["url"],"likes":rec.get("likes"),"comments":rec.get("comments"),"ts":rec.get("ts"),"source_name":source_name,"market":rec.get("market","domestic"),"category":"导入","excerpt":"导入证据"}
        db.add_import(source_name, clean, now); imported+=1
    return {"imported":imported,"errors":errors}
