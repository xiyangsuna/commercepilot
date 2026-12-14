"""LoRA 微调 v2：121 条全量 + hard 过采样 ×2 + 2 epoch + 每 epoch 打乱，LoRA r=16。

产出 adapters/v2。诚实约束同 v1：adapter 真实产出且可加载推理才算完成；
阻塞写入 train_config.json status 并非零退出。
用法：.venv/bin/python backend/finetune/train_lora_v2.py [--epochs 2] [--hard-repeat 2]
"""
import argparse
import json
import random
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "data" / "sft_train.jsonl"
OUT = HERE / "adapters" / "v2"
BASE_MODEL = "Qwen/Qwen2.5-0.5B-Instruct"


def write_status(status: str, detail: dict):
    OUT.mkdir(parents=True, exist_ok=True)
    cfg = {"base_model": BASE_MODEL, "version": "v2", "status": status, **detail}
    with open(OUT / "train_config.json", "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return cfg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--hard-repeat", type=int, default=2)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--lora-r", type=int, default=16)
    ap.add_argument("--batch-size", type=int, default=2)
    ap.add_argument("--max-len", type=int, default=320)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    t0 = time.time()
    random.seed(args.seed)

    try:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
        from peft import LoraConfig, get_peft_model
    except Exception as e:
        write_status("blocked_dependency", {"error": f"{type(e).__name__}: {e}"})
        print(f"BLOCKED dependency: {e}")
        return 2

    torch.set_num_threads(4)
    rows = [json.loads(l) for l in open(DATA, encoding="utf-8")]
    hard = [r for r in rows if r.get("difficulty") == "hard"]
    epoch_rows = rows + hard * (args.hard_repeat - 1)
    print(f"train samples: total={len(rows)} hard={len(hard)} per_epoch={len(epoch_rows)} epochs={args.epochs}", flush=True)

    try:
        tok = AutoTokenizer.from_pretrained(BASE_MODEL)
        model = AutoModelForCausalLM.from_pretrained(BASE_MODEL, torch_dtype=torch.bfloat16)
    except Exception as e:
        write_status("blocked_download", {"error": f"{type(e).__name__}: {e}"})
        print(f"BLOCKED download: {e}")
        return 3
    print(f"base model loaded in {time.time()-t0:.1f}s", flush=True)

    lora_cfg = LoraConfig(
        r=args.lora_r, lora_alpha=32, lora_dropout=0.0, bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )
    model = get_peft_model(model, lora_cfg)
    model.print_trainable_parameters()
    # 低内存：梯度检查点 + 关缓存，避免与并行任务抢内存被 OOM 杀
    model.gradient_checkpointing_enable()
    model.config.use_cache = False

    def encode(row):
        prompt = tok.apply_chat_template(row["messages"][:2], tokenize=False, add_generation_prompt=True)
        full = prompt + row["messages"][2]["content"] + tok.eos_token
        p_ids = tok(prompt, add_special_tokens=False)["input_ids"]
        f_ids = tok(full, add_special_tokens=False)["input_ids"][: args.max_len]
        labels = [-100] * min(len(p_ids), len(f_ids)) + f_ids[len(p_ids):]
        labels = labels[: len(f_ids)]
        return f_ids, labels

    encoded_all = [encode(r) for r in epoch_rows]
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=args.lr)
    model.train()
    log = []
    step = 0
    for epoch in range(args.epochs):
        order = list(range(len(encoded_all)))
        random.shuffle(order)
        encoded = [encoded_all[i] for i in order]
        for i in range(0, len(encoded), args.batch_size):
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
            entry = {"step": step, "epoch": epoch + 1, "loss": round(float(out.loss), 4), "elapsed_s": round(time.time() - t0, 1)}
            log.append(entry)
            if step % 10 == 0:
                print(entry, flush=True)
                # 周期存档：被杀时可从最近检查点评估
                OUT.mkdir(parents=True, exist_ok=True)
                model.save_pretrained(OUT)
                with open(OUT / "train_log.jsonl", "w", encoding="utf-8") as f:
                    for e in log:
                        f.write(json.dumps(e) + "\n")

    OUT.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(OUT)
    tok.save_pretrained(OUT)
    with open(OUT / "train_log.jsonl", "w", encoding="utf-8") as f:
        for e in log:
            f.write(json.dumps(e) + "\n")

    model.eval()
    probe_row = hard[0] if hard else rows[0]
    prompt = tok.apply_chat_template(probe_row["messages"][:2], tokenize=False, add_generation_prompt=True)
    ids = tok(prompt, return_tensors="pt")
    with torch.no_grad():
        gen = model.generate(**ids, max_new_tokens=120, do_sample=False)
    probe_out = tok.decode(gen[0][ids["input_ids"].shape[1]:], skip_special_tokens=True)
    print("probe input:", probe_row["messages"][1]["content"])
    print("probe output:", probe_out)

    losses = [e["loss"] for e in log]
    write_status("trained", {
        "samples_total": len(rows), "hard_samples": len(hard),
        "per_epoch_rows": len(epoch_rows), "epochs": args.epochs,
        "steps": step, "lora_r": args.lora_r, "lr": args.lr,
        "loss_first": losses[0] if losses else None,
        "loss_last": losses[-1] if losses else None,
        "loss_last10_avg": round(sum(losses[-10:]) / len(losses[-10:]), 4) if losses else None,
        "elapsed_s": round(time.time() - t0, 1),
        "probe_input": probe_row["messages"][1]["content"],
        "probe_output": probe_out,
    })
    print(f"DONE steps={step} elapsed={time.time()-t0:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
