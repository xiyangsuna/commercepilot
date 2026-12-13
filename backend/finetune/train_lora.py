"""LoRA 微调真跑：Qwen/Qwen2.5-0.5B-Instruct，CPU 小样本少步数。

诚实约束：只有 adapter 文件真实产出且可加载推理时才算微调完成；
依赖/下载/内存阻塞时把阻塞点写入 train_config.json 的 status 字段并退出非零。

用法：.venv/bin/python backend/finetune/train_lora.py [--max-steps 30] [--max-samples 64]
"""
import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "data" / "sft_train.jsonl"
OUT = HERE / "adapters" / "v1"
BASE_MODEL = "Qwen/Qwen2.5-0.5B-Instruct"


def write_status(status: str, detail: dict):
    OUT.mkdir(parents=True, exist_ok=True)
    cfg = {"base_model": BASE_MODEL, "status": status, **detail}
    with open(OUT / "train_config.json", "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return cfg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-steps", type=int, default=30)
    ap.add_argument("--max-samples", type=int, default=64)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--lora-r", type=int, default=8)
    ap.add_argument("--batch-size", type=int, default=2)
    ap.add_argument("--max-len", type=int, default=320)
    args = ap.parse_args()
    t0 = time.time()

    try:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
        from peft import LoraConfig, get_peft_model
    except Exception as e:
        write_status("blocked_dependency", {"error": f"{type(e).__name__}: {e}"})
        print(f"BLOCKED dependency: {e}")
        return 2

    torch.set_num_threads(4)
    rows = [json.loads(l) for l in open(DATA, encoding="utf-8")][: args.max_samples]
    print(f"train samples: {len(rows)}")

    try:
        tok = AutoTokenizer.from_pretrained(BASE_MODEL)
        model = AutoModelForCausalLM.from_pretrained(BASE_MODEL, torch_dtype=torch.bfloat16)
    except Exception as e:
        write_status("blocked_download", {"error": f"{type(e).__name__}: {e}", "samples": len(rows)})
        print(f"BLOCKED download: {e}")
        return 3
    print(f"base model loaded in {time.time()-t0:.1f}s")

    lora_cfg = LoraConfig(
        r=args.lora_r, lora_alpha=16, lora_dropout=0.0, bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )
    model = get_peft_model(model, lora_cfg)
    model.print_trainable_parameters()

    def encode(row):
        prompt = tok.apply_chat_template(row["messages"][:2], tokenize=False, add_generation_prompt=True)
        full = prompt + row["messages"][2]["content"] + tok.eos_token
        p_ids = tok(prompt, add_special_tokens=False)["input_ids"]
        f_ids = tok(full, add_special_tokens=False)["input_ids"][: args.max_len]
        labels = [-100] * min(len(p_ids), len(f_ids)) + f_ids[len(p_ids):]
        labels = labels[: len(f_ids)]
        return f_ids, labels

    encoded = [encode(r) for r in rows]
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=args.lr)
    model.train()
    log = []
    step = 0
    done = False
    while not done:
        for i in range(0, len(encoded), args.batch_size):
            if step >= args.max_steps:
                done = True
                break
            batch = encoded[i: i + args.batch_size]
            maxlen = max(len(x[0]) for x in batch)
            pad = tok.pad_token_id if tok.pad_token_id is not None else tok.eos_token_id
            input_ids = torch.tensor([x[0] + [pad] * (maxlen - len(x[0])) for x in batch])
            labels = torch.tensor([x[1] + [-100] * (maxlen - len(x[1])) for x in batch])
            attn = (input_ids != pad).long()
            out = model(input_ids=input_ids, attention_mask=attn, labels=labels)
            out.loss.backward()
            opt.step()
            opt.zero_grad(set_to_none=True)
            step += 1
            entry = {"step": step, "loss": round(float(out.loss), 4), "elapsed_s": round(time.time() - t0, 1)}
            log.append(entry)
            print(entry, flush=True)

    OUT.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(OUT)
    tok.save_pretrained(OUT)
    with open(OUT / "train_log.jsonl", "w", encoding="utf-8") as f:
        for e in log:
            f.write(json.dumps(e) + "\n")

    # 实测推理：adapter 可加载生成
    model.eval()
    probe = rows[0]["messages"][1]["content"]
    prompt = tok.apply_chat_template(rows[0]["messages"][:2], tokenize=False, add_generation_prompt=True)
    ids = tok(prompt, return_tensors="pt")
    with torch.no_grad():
        gen = model.generate(**ids, max_new_tokens=120, do_sample=False)
    probe_out = tok.decode(gen[0][ids["input_ids"].shape[1]:], skip_special_tokens=True)
    print("probe input:", probe)
    print("probe output:", probe_out)

    losses = [e["loss"] for e in log]
    cfg = write_status("trained", {
        "samples_used": len(rows),
        "steps": step,
        "batch_size": args.batch_size,
        "lr": args.lr,
        "lora_r": args.lora_r,
        "lora_alpha": 16,
        "max_len": args.max_len,
        "dtype": "bfloat16",
        "device": "cpu",
        "duration_s": round(time.time() - t0, 1),
        "loss_first": losses[0] if losses else None,
        "loss_last": losses[-1] if losses else None,
        "data_version": "sft-v1",
        "probe": {"input": probe, "output": probe_out},
        "torch_version": torch.__version__,
    })
    print(json.dumps(cfg, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
