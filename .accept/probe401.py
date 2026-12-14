import os, sys, tempfile
sys.path.insert(0, '.')
os.environ.setdefault('COMMERCEPILOT_DB_PATH', tempfile.mktemp(suffix='.db'))
os.environ['ADMIN_USERNAME']='admin'; os.environ['ADMIN_PASSWORD']='admin-pass-123'
os.environ['JWT_SECRET']='x'*40; os.environ['RATE_LIMIT_ENABLED']='0'
os.environ['SHOPME_OFFLINE']='1'
from fastapi.testclient import TestClient
from app.main import app
fails=0
for i in range(30):
    with TestClient(app) as c:
        r=c.post('/api/auth/login', json={'username':'admin','password':'admin-pass-123'})
        assert r.status_code==200, r.text
        r2=c.post('/api/selection/profit', json={'price_cny':50,'cost_cny':60,'fixed_cost_cny':1000})
        if r2.status_code!=200 or 'breakeven_units' not in r2.json():
            fails+=1
            print(i, r2.status_code, r2.text[:200])
print('fails', fails, '/30')
