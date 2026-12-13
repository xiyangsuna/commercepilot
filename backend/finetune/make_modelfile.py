"""生成 Ollama Modelfile：把 LoRA adapter 挂到 Qwen2.5-0.5B 基座上。

两条路径（报告中如实注明执行状态）：
1. ADAPTER 直挂：Ollama Modelfile 支持 `ADAPTER <safetensors 目录>`（LoRA），
   需本机 Ollama 且基座为其支持架构；命令：ollama create commercepilot-support:v1 -f Modelfile
2. 合并转 GGUF：peft merge_and_unload 合并权重 → llama.cpp convert_hf_to_gguf.py
   转 GGUF → Modelfile FROM ./merged.gguf。合并本身 CPU 可做（0.5B），
   GGUF 转换需 llama.cpp 工具链；本脚本只生成 Modelfile 与合并脚本，不假装已执行。

用法：.venv/bin/python backend/finetune/make_modelfile.py
"""
from pathlib import Path

HERE = Path(__file__).resolve().parent
ADAPTER = HERE / "adapters" / "v1"
BASE = "qwen2.5:0.5b-instruct"

SYSTEM = (
    "你是电商客服分流助手。根据用户消息判断意图类别，引用对应政策，"
    "只输出 JSON，格式：{\"category\": \"<类别>\", \"policy_ids\": [\"<政策ID>\"], "
    "\"draft_points\": [\"<回复要点1>\", \"<回复要点2>\"]}。"
    "类别只能是 order_status、return、address_change、complaint、pre_sale 之一。"
    "不得做出政策之外的承诺，不得编造订单号。"
)

MERGE_SCRIPT = '''"""把 LoRA adapter 合并进基座并保存（CPU 可跑，0.5B 约需 2GB 内存）。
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
'''


def main():
    adapter_ready = (ADAPTER / "adapter_model.safetensors").exists()
    modelfile = (
        f"FROM {BASE}\n"
        + (f"ADAPTER {ADAPTER}\n" if adapter_ready else f"# ADAPTER 未就绪：{ADAPTER} 下无 adapter_model.safetensors，训练完成后再启用下一行\n# ADAPTER {ADAPTER}\n")
        + f'SYSTEM """{SYSTEM}"""\n'
        + "PARAMETER temperature 0\n"
    )
    (HERE / "Modelfile").write_text(modelfile, encoding="utf-8")
    (HERE / "Modelfile.gguf").write_text(
        f"FROM ./merged/v1/merged.gguf\nSYSTEM \"\"\"{SYSTEM}\"\"\"\nPARAMETER temperature 0\n", encoding="utf-8")
    (HERE / "merge_adapter.py").write_text(MERGE_SCRIPT, encoding="utf-8")
    print("Modelfile written; adapter_ready =", adapter_ready)


if __name__ == "__main__":
    main()
