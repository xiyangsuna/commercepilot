#!/usr/bin/env python3
"""accept_run 变体：approval.required 视为验收终点（waiting_approval）。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import accept_run as ar
ar.TERMINAL = {"run.completed", "run.failed", "run.cancelled", "approval.required"}
ar.main()
