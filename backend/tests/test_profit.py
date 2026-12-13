
def test_profit_normal(client):
    r=client.post("/api/selection/profit", json={"price_cny":100,"cost_cny":40,"shipping_cny":5,"platform_fee_rate":0.08,"ad_rate":0.1,"return_rate":0.1,"return_loss_rate":0.5,"fixed_cost_cny":1000})
    assert r.status_code==200
    d=r.json()
    assert d["unit_profit"]==32.0
    assert d["margin_rate"]==0.32
    assert d["breakeven_units"]==32  # ceil(1000/32)
    assert d["loss_warning"] is False
    assert d["breakdown"]["platform_fee"]==8.0

def test_profit_loss(client):
    r=client.post("/api/selection/profit", json={"price_cny":50,"cost_cny":60,"fixed_cost_cny":1000})
    d=r.json(); assert d["breakeven_units"] is None and d["loss_warning"] is True and d["margin_rate"]<0

def test_profit_price_zero_422(client):
    r=client.post("/api/selection/profit", json={"price_cny":0,"cost_cny":10})
    assert r.status_code==422 and "error" in r.json()

def test_profit_rate_out_of_range_422(client):
    r=client.post("/api/selection/profit", json={"price_cny":100,"cost_cny":10,"ad_rate":1.5})
    assert r.status_code==422
    r=client.post("/api/selection/profit", json={"price_cny":100,"cost_cny":10,"platform_fee_rate":-0.1})
    assert r.status_code==422
