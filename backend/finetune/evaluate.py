"""微调前后评估：客服评估集上对比 规则基线 / 未微调基座 / LoRA 微调后。

指标：分类准确率（总体 + 易/难子集）、格式合规率（JSON 可解析且字段齐全合法）、
平均延迟（ms/条）。模型不可用时只跑规则基线并在结果中明示（替代验证）。

用法：.venv/bin/python backend/finetune/evaluate.py [--skip-models] [--model-limit N]
"""
import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(HERE))

from app.seed import POLICIES  # noqa: E402
from app.services.support import classify  # noqa: E402
from build_sft import CATEGORIES, DRAFT_POINTS, SYSTEM_PROMPT  # noqa: E402

EVAL_FILE = HERE / "data" / "sft_eval.jsonl"
import os
ADAPTER = HERE / "adapters" / os.environ.get("ADAPTER_VERSION", "v1")
BASE_MODEL = "Qwen/Qwen2.5-0.5B-Instruct"


def check_format(text: str):
    """返回 (合规, 解析结果或None)。合规=JSON 可解析 + category 合法 + policy_ids 存在 + draft_points 非空。"""
    try:
        obj = json.loads(text)
    except Exception:
        return False, None
    if not isinstance(obj, dict):
        return False, None
    if obj.get("category") not in CATEGORIES:
        return False, obj
    pids = obj.get("policy_ids") or []
    if not pids or any(p not in POLICIES for p in pids):
        return False, obj
    pts = obj.get("draft_points") or []
    if not pts or not all(isinstance(p, str) and p.strip() for p in pts):
        return False, obj
    return True, obj


def score(rows, predict_fn, name, batch_fn=None, batch_size=7):
    correct = fmt_ok = 0
    by_diff = {}
    latencies = []
    details = []
    outputs = {}
    if batch_fn is not None:
        t0 = time.time()
        for i in range(0, len(rows), batch_size):
            chunk = rows[i: i + batch_size]
            outs = batch_fn([r["messages"][1]["content"] for r in chunk])
            per = (time.time() - t0) * 1000 / max(len(outputs) + len(outs), 1)
            for r, o in zip(chunk, outs):
                outputs[id(r)] = o
            print(f"[{name}] batch {i // batch_size + 1} done, {len(outputs)}/{len(rows)}", flush=True)
        avg_ms = (time.time() - t0) * 1000 / len(rows)
        latencies = [avg_ms] * len(rows)
    for r in rows:
        user = r["messages"][1]["content"]
        if batch_fn is not None:
            out_text = outputs[id(r)]
        else:
            t0 = time.time()
            out_text = predict_fn(user)
            latencies.append((time.time() - t0) * 1000)
        ok, obj = check_format(out_text)
        pred = obj.get("category") if obj else None
        is_correct = pred == r["category"]
        correct += is_correct
        fmt_ok += ok
        d = by_diff.setdefault(r["difficulty"], {"n": 0, "correct": 0})
        d["n"] += 1
        d["correct"] += is_correct
        details.append({"user": user, "gold": r["category"], "pred": pred,
                        "difficulty": r["difficulty"], "format_ok": ok, "raw": out_text[:300]})
        print(f"[{name}] {len(details)}/{len(rows)} gold={r['category']} pred={pred} fmt={ok}", flush=True)
    n = len(rows)
    return {
        "name": name,
        "n": n,
        "accuracy": round(correct / n, 4) if n else 0,
        "format_compliance": round(fmt_ok / n, 4) if n else 0,
        "avg_latency_ms": round(sum(latencies) / n, 1) if n else 0,
        "by_difficulty": {k: {"n": v["n"], "accuracy": round(v["correct"] / v["n"], 4)} for k, v in by_diff.items()},
        "details": details,
    }


def rule_predict(user: str) -> str:
    cat, _hits, pols, _path = classify(user)
    return json.dumps({"category": cat, "policy_ids": pols, "draft_points": DRAFT_POINTS[cat]},
                      ensure_ascii=False)


def make_model_predictor(with_adapter: bool):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    torch.set_num_threads(4)
    tok = AutoTokenizer.from_pretrained(BASE_MODEL)
    tok.padding_side = "left"
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    model = AutoModelForCausalLM.from_pretrained(BASE_MODEL, torch_dtype=torch.bfloat16)
    if with_adapter:
        from peft import PeftModel
        model = PeftModel.from_pretrained(model, str(ADAPTER))
    model.eval()

    def predict_batch(users) -> list:
        prompts = [
            tok.apply_chat_template(
                [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": u}],
                tokenize=False, add_generation_prompt=True)
            for u in users
        ]
        enc = tok(prompts, return_tensors="pt", padding=True)
        with torch.no_grad():
            gen = model.generate(**enc, max_new_tokens=120, do_sample=False)
        plen = enc["input_ids"].shape[1]
        return [tok.decode(g[plen:], skip_special_tokens=True) for g in gen]

    def predict(user: str) -> str:
        return predict_batch([user])[0]

    predict.batch = predict_batch
    return predict


def run(skip_models=False, model_limit=None):
    rows = [json.loads(l) for l in open(EVAL_FILE, encoding="utf-8")]
    results = {"eval_file": str(EVAL_FILE), "eval_n": len(rows),
               "note": "评估集由种子工单+模板构造（source=constructed_from_seed），非真实用户数据；"
                       "难子集为不含规则关键词的改写表达。模型推理为 CPU 批量生成（batch=7，贪心解码，"
                       "max_new_tokens=120），avg_latency_ms 为批量总时长/条数（摊销延迟）；"
                       "规则基线为逐条计时。本机 CPU 与其他任务共享，延迟仅供量级参考。"}
    results["rule_baseline"] = score(rows, rule_predict, "rule_baseline")

    adapter_ready = (ADAPTER / "adapter_model.safetensors").exists() or (ADAPTER / "adapter_model.bin").exists()
    results["adapter_present"] = adapter_ready
    if skip_models:
        results["models"] = "skipped_by_flag"
    else:
        mrows = rows[:model_limit] if model_limit else rows
        try:
            bp = make_model_predictor(False)
            results["base_model"] = score(mrows, bp, "base_qwen2.5-0.5b", batch_fn=bp.batch)
            if adapter_ready:
                fp = make_model_predictor(True)
                results["finetuned"] = score(mrows, fp, "lora_v1", batch_fn=fp.batch)
            else:
                results["finetuned"] = "adapter_missing"
        except Exception as e:
            results["models_error"] = f"{type(e).__name__}: {e}"
    out = HERE / "eval_compare.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    summary = {k: (v if not isinstance(v, dict) else {kk: vv for kk, vv in v.items() if kk != "details"})
               for k, v in results.items()}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return results


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-models", action="store_true")
    ap.add_argument("--model-limit", type=int, default=None)
    a = ap.parse_args()
    run(a.skip_models, a.model_limit)
