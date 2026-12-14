import os, sys, tempfile
sys.path.insert(0, '.')
os.environ['ADMIN_USERNAME']='admin'; os.environ['ADMIN_PASSWORD']='admin-pass-123'
os.environ['JWT_SECRET']='x'*40; os.environ['RATE_LIMIT_ENABLED']='0'
os.environ['SHOPME_OFFLINE']='1'; os.environ['AUTOMATION_ENABLED']='0'
from fastapi.testclient import TestClient
from app.main import app
fails=0
for i in range(60):
    os.environ['COMMERCEPILOT_DB_PATH']=tempfile.mktemp(suffix='.db')
    with TestClient(app) as c:
        r=c.post('/api/auth/login', json={'username':'admin','password':'admin-pass-123'})
        assert r.status_code==200, r.text
        from app.services.support import approve_ticket, make_ticket
        t = make_ticket("包裹到哪了")
        approve_ticket(t["id"], "admin")
        r2=c.post(f"/api/support/deep/tickets/{t['id']}/recategorize", json={"category": "return"})
        if r2.status_code!=409:
            fails+=1; print(i, r2.status_code, r2.text[:220], 'cookie:', c.cookies.get('cp_session','')[:24])
print('fails', fails, '/60')
