
import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BACKEND_DIR / "data"

def db_path() -> Path:
    p = os.environ.get("COMMERCEPILOT_DB_PATH")
    if p: return Path(p)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR / "commercepilot.db"

def checkpoint_path() -> Path:
    p = os.environ.get("COMMERCEPILOT_CHECKPOINT_PATH")
    if p: return Path(p)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR / "checkpoints.db"

def has_openai_key() -> bool:
    return bool(os.environ.get("OPENAI_API_KEY"))

def engine_mode() -> str:
    if has_openai_key() or os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("OLLAMA_BASE_URL"):
        return "llm-assisted"
    return "rules"

def executor_name() -> str:
    return "openai-sdk" if has_openai_key() else "rule"

VERSION = "0.2.0"
