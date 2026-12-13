"""结构化输出校验与重试修正（v0.3）。

所有 Agent 输出经 Pydantic schema 校验；不合规时用规则修正器自动修正
（字段补全 / 类型纠正），上限 MAX_REPAIR_ATTEMPTS=2 次；校验失败率
计数器落库（structured_counters），供运行指标读取。
"""
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from pydantic import BaseModel, ValidationError

from . import db

MAX_REPAIR_ATTEMPTS = 2


def _now():
    return datetime.now(timezone.utc).isoformat()


@dataclass
class StructuredResult:
    ok: bool
    value: Any = None
    attempts: int = 0          # 总尝试次数（含首次）
    repaired: bool = False
    errors: list = None
    schema_name: str = ""

    def to_dict(self):
        v = self.value
        if isinstance(v, BaseModel):
            v = v.model_dump()
        return {"ok": self.ok, "value": v, "attempts": self.attempts,
                "repaired": self.repaired, "errors": self.errors or [],
                "schema_name": self.schema_name}


def _type_default(annotation):
    """按注解给出中性默认值（字段补全）。"""
    ann = str(annotation)
    if "list" in ann or "List" in ann:
        return []
    if "dict" in ann or "Dict" in ann:
        return {}
    if "bool" in ann:
        return False
    if "int" in ann:
        return 0
    if "float" in ann:
        return 0.0
    return ""


def _coerce(value, annotation):
    """类型纠正：字符串数字→数值、单值→列表、'true'→布尔等。"""
    ann = str(annotation)
    if value is None:
        return _type_default(annotation)
    try:
        if "bool" in ann and isinstance(value, str):
            return value.strip().lower() in ("true", "1", "yes", "是")
        if "int" in ann and isinstance(value, str):
            return int(float(value.replace(",", "").strip()))
        if "float" in ann and isinstance(value, str):
            return float(value.replace(",", "").replace("%", "").strip())
        if ("list" in ann or "List" in ann) and not isinstance(value, list):
            return [value]
        if "str" in ann and not isinstance(value, str):
            return str(value)
    except (ValueError, TypeError):
        return _type_default(annotation)
    return value


def rule_repair(data: Any, model: type, errors: list) -> dict:
    """规则修正器：依 ValidationError 逐字段补全/纠正。

    - missing → 字段默认值（模型 default 优先，否则按类型中性值）
    - 类型错误 → _coerce 纠正
    - 非 dict 输入（如 JSON 字符串）→ 先尝试 json.loads
    """
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except Exception:
            data = {}
    if not isinstance(data, dict):
        data = {}
    fixed = dict(data)
    fields = getattr(model, "model_fields", {})
    for err in errors or []:
        loc = err.get("loc") or ()
        if not loc:
            continue
        fname = str(loc[0])
        field = fields.get(fname)
        if field is None:
            continue
        if err.get("type") == "missing" or fname not in fixed:
            fixed[fname] = field.default if field.default is not None else _type_default(field.annotation)
        else:
            fixed[fname] = _coerce(fixed.get(fname), field.annotation)
    # 全字段兜底：缺字段补全 + 已有字段类型纠正（处理嵌套报错未覆盖的情况）
    for fname, field in fields.items():
        if fname not in fixed:
            fixed[fname] = field.default if field.default is not None else _type_default(field.annotation)
        else:
            fixed[fname] = _coerce(fixed[fname], field.annotation)
    return fixed


def validate_and_repair(data: Any, model: type,
                        max_repair_attempts: int = MAX_REPAIR_ATTEMPTS,
                        repair_fn=None, schema_name: str = None) -> StructuredResult:
    """校验 → 失败则规则修正重试（上限 max_repair_attempts）→ 计数落库。"""
    name = schema_name or getattr(model, "__name__", "unknown")
    attempts = 0
    repaired = False
    first_ok = False
    errors = []
    current = data
    while attempts <= max_repair_attempts:
        attempts += 1
        try:
            value = model.model_validate(current)
            if attempts == 1:
                first_ok = True
            _record(name, first_ok=first_ok, repaired=repaired, final_ok=True)
            return StructuredResult(ok=True, value=value, attempts=attempts,
                                    repaired=repaired, errors=[], schema_name=name)
        except ValidationError as e:
            errors = [{"loc": list(err["loc"]), "type": err["type"], "msg": err["msg"]}
                      for err in e.errors()]
            if attempts > max_repair_attempts:
                break
            repaired = True
            current = (repair_fn or rule_repair)(current, model, errors)
    _record(name, first_ok=first_ok, repaired=repaired, final_ok=False)
    return StructuredResult(ok=False, value=None, attempts=attempts,
                            repaired=repaired, errors=errors, schema_name=name)


def _record(schema_name, first_ok, repaired, final_ok):
    try:
        db.record_structured(schema_name, first_ok, repaired, final_ok, _now())
    except Exception:
        pass  # DB 未初始化时（如纯单元场景）不阻断校验本身


def failure_rate(schema_name: str = None) -> float:
    """首次校验失败率（指标口径）；无数据返回 0.0。"""
    metrics = get_metrics()
    if schema_name:
        return metrics.get(schema_name, {}).get("failure_rate", 0.0)
    total = sum(m["total"] for m in metrics.values())
    fails = sum(m["first_failures"] for m in metrics.values())
    return round(fails / total, 4) if total else 0.0


def get_metrics() -> dict:
    try:
        return db.get_structured_counters()
    except Exception:
        return {}


# ---- 项目内常用结构化契约（供 Agent 输出校验复用）----
from pydantic import Field  # noqa: E402


class Claim(BaseModel):
    kind: str = ""
    agent: str = ""
    text: str = ""
    evidence_ids: list = Field(default_factory=list)


class Confidence(BaseModel):
    score: float = 0.0
    level: str = ""
    demo_ratio: float = 0.0
