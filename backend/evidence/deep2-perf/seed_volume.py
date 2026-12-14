"""向 /tmp/cp-perf.db 注入合成量级数据（仅 8001 临时库）：单商家半年量级。"""
import json, random, sqlite3
from datetime import datetime, timedelta, timezone

random.seed(42)
c = sqlite3.connect("/tmp/cp-perf.db")
now = datetime.now(timezone.utc)
def ts(days_ago, h=0):
    return (now - timedelta(days=days_ago, hours=h)).isoformat()

PLATFORMS = ["taobao", "pinduoduo", "douyin", "jd"]
CATS = ["车载用品", "家居日用", "宠物用品", "数码配件", "美妆个护"]
NAMES = ["车载座椅缝隙收纳盒", "固态香薰", "后备箱收纳箱", "内饰清洁湿巾", "座椅背收纳袋",
         "宠物智能喂食器", "桌面加湿器", "防晒喷雾", "露营灯", "车载吸尘器"]

# products 300 + skus
for i in range(300):
    pid = f"prod-{i:04d}"
    c.execute("INSERT OR IGNORE INTO products(id,name,category,platform,url,price_cny,cost_cny,status,lifecycle,source,created_at,updated_at,stock) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (pid, f"{random.choice(NAMES)}-{i}", random.choice(CATS), random.choice(PLATFORMS), "", round(random.uniform(9, 299), 2), round(random.uniform(3, 120), 2), "on_sale", "active", "csv_import", ts(random.randint(0, 180)), ts(random.randint(0, 30)), random.randint(0, 500)))
    for j in range(2):
        c.execute("INSERT OR IGNORE INTO product_skus(id,product_id,sku_code,spec,price_cny,stock,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                  (f"sku-{i:04d}-{j}", pid, f"SKU{i:04d}{j}", "标准款", round(random.uniform(9, 299), 2), random.randint(0, 200), ts(10), ts(1))) if False else None
# product_skus schema may differ; guard
try:
    cols = [r[1] for r in c.execute("PRAGMA table_info(product_skus)")]
    print("product_skus cols:", cols)
except Exception as e:
    print(e)

# orders 1500
statuses = ["completed", "shipped", "pending_ship", "refunded", "cancelled"]
for i in range(1500):
    c.execute("INSERT INTO orders(platform,order_no,product_name,sku,quantity,amount,buyer_nick,buyer_masked,ordered_at,status,province,city,source,created_at,updated_at,settlement_amount,settlement_status,goods_amount,freight_amount,discount_amount,archived) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (random.choice(PLATFORMS), f"ORD{i:07d}", random.choice(NAMES), f"SKU{random.randint(0,299):04d}0", random.randint(1, 3), round(random.uniform(9, 600), 2), f"买家{random.randint(0,399)}", 0, ts(random.randint(0, 180)), random.choice(statuses), "浙江", "杭州", "csv_import", ts(random.randint(0, 180)), ts(0), round(random.uniform(9, 600), 2), "settled", round(random.uniform(9, 600), 2), 0, 0, 0))

# inventory 300
for i in range(300):
    c.execute("INSERT OR IGNORE INTO inventory_skus(id,sku_code,product_name,spec,quantity,alert_threshold,warehouse,channel,source,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
              (f"inv-{i:04d}", f"SKU{i:04d}0", f"{random.choice(NAMES)}-{i}", "标准款", random.randint(0, 300), 20, "杭州仓", random.choice(PLATFORMS), "csv_import", ts(30), ts(1)))

# tickets +300 (payload like seed tickets)
sample = c.execute("SELECT payload_json FROM tickets LIMIT 1").fetchone()
base = json.loads(sample[0]) if sample else {}
for i in range(300):
    p = dict(base)
    p.update({"id": f"tk-vol-{i:04d}", "buyer_nick": f"买家{random.randint(0,399)}",
              "status": random.choice(["pending_approval", "sent", "resolved"]),
              "created_at": ts(random.randint(0, 60)), "is_demo": False,
              "question": "这个什么时候发货？", "category": random.choice(["物流", "退款", "质量", "咨询"])})
    c.execute("INSERT OR IGNORE INTO tickets(id,payload_json,created_at) VALUES(?,?,?)",
              (p["id"], json.dumps(p, ensure_ascii=False), p["created_at"]))

# reviews 400
for i in range(400):
    c.execute("INSERT INTO reviews(platform,product_name,product_id,rating,content,reviewed_at,buyer_nick,sentiment,status,source,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
              (random.choice(PLATFORMS), random.choice(NAMES), f"prod-{random.randint(0,299):04d}", random.choice([1, 2, 3, 4, 5, 5, 5]), "质量不错，发货快", ts(random.randint(0, 90)), f"买家{random.randint(0,399)}", random.choice(["positive", "neutral", "negative"]), "open", "csv_import", ts(5), ts(1)))

# campaigns 40
for i in range(40):
    c.execute("INSERT OR IGNORE INTO marketing_campaigns(id,name,platform,start_date,end_date,campaign_type,target_gmv_cny,target_orders,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
              (f"camp-{i:03d}", f"活动{i}", random.choice(PLATFORMS), ts(30)[:10], ts(-5)[:10], "促销", 10000, 200, "active", ts(30), ts(1)))

# runs 120
for i in range(120):
    c.execute("INSERT OR IGNORE INTO runs(run_id,thread_id,goal,status,payload_json,created_at) VALUES(?,?,?,?,?,?)",
              (f"run-{i:04d}", f"th-{i}", "选品分析", random.choice(["completed", "running", "failed"]), "{}", ts(random.randint(0, 30))))

# sales 800
for i in range(800):
    c.execute("INSERT INTO sales_records(sale_date,product,category,quantity,amount,refund_amount,cost,source,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
              (ts(random.randint(0, 180))[:10], random.choice(NAMES), random.choice(CATS), random.randint(1, 5), round(random.uniform(9, 600), 2), 0, round(random.uniform(3, 200), 2), "csv_import", ts(1)))

# cases 60
for i in range(60):
    c.execute("INSERT OR IGNORE INTO cases(id,analysis_id,question,keyword,keywords_json,conclusion,verdict,confidence,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
              (f"case-{i:03d}", f"ana-{i}", "值得做吗", random.choice(NAMES), "[]", "可入场", "go", 0.8, ts(random.randint(0, 90))))

c.commit()
for t in ["products", "orders", "inventory_skus", "tickets", "reviews", "marketing_campaigns", "runs", "sales_records", "cases"]:
    print(t, c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
c.close()
