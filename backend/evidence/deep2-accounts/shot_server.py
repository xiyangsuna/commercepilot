"""截图专用隔离服务：main app + accounts_router（模拟协调者合并后接线），
临时 DB + 临时 owner/admin env，监听 8001，不触碰试用 8000。
"""
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("COMMERCEPILOT_DB_PATH", "/tmp/cp-accounts-shot/test.db")
os.environ.setdefault("COMMERCEPILOT_CHECKPOINT_PATH", "/tmp/cp-accounts-shot/ckpt.db")
os.environ.setdefault("COMMERCEPILOT_BACKUP_DIR", "/tmp/cp-accounts-shot/backups")
os.environ.setdefault("ADMIN_USERNAME", "admin")
os.environ.setdefault("ADMIN_PASSWORD", "shot-admin-pass-1")
os.environ.setdefault("OWNER_USERNAME", "sang")
os.environ.setdefault("OWNER_PASSWORD", "shot-owner-pass-1")
os.environ.setdefault("AUTOMATION_ENABLED", "0")
os.environ.setdefault("BACKUP_ENABLED", "0")

Path("/tmp/cp-accounts-shot").mkdir(parents=True, exist_ok=True)

from app.main import app  # noqa: E402
from app.accounts_router import router as accounts_router  # noqa: E402
from app.auth import bootstrap_admin, bootstrap_owner  # noqa: E402

app.include_router(accounts_router)
bootstrap_admin()
bootstrap_owner()

from fastapi.staticfiles import StaticFiles  # noqa: E402

DIST = BACKEND.parent / "frontend" / "dist"
app.mount("/", StaticFiles(directory=str(DIST), html=True), name="static")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8001, log_level="warning")
