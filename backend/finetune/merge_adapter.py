"""把 LoRA adapter 合并进基座并保存（CPU 可跑，0.5B 约需 2GB 内存）。
之后用 llama.cpp: python convert_hf_to_gguf.py merged/ --outfile merged.gguf
再以 Modelfile.gguf 创建 Ollama 模型。"""
import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer

BASE = "Qwen/Qwen2.5-0.5B-Instruct"
ADAPTER = "backend/finetune/adapters/v1"
OUT = "backend/finetune/merged/v1"

base = AutoModelForCausalLM.from_pretrained(BASE, torch_dtype=torch.bfloat16)
model = PeftModel.from_pretrained(base, ADAPTER).merge_and_unload()
model.save_pretrained(OUT)
AutoTokenizer.from_pretrained(BASE).save_pretrained(OUT)
print("merged saved to", OUT)
