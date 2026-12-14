# deep-finetune

## Why
v1 LoRA（64 条/30 步）总准确率 0.571 未超规则基线 0.600（难子集 0.40 胜规则 0.30）。
数据已扩至 121 条（hard 30），需全量多 epoch + 难例过采样重跑，验证能否超基线。

## What Changes
- 新增 train_lora_v2.py：121 条全量、hard 样本过采样 ×2、2 epoch、每 epoch 打乱、LoRA r=16，产出 adapters/v2。
- 评估：同一 35 条评估集对比 v2 vs v1 vs 规则基线（准确率/难子集/格式合规），报告落证据目录；未超基线如实报告差距。

## Impact
- backend/finetune/（新脚本与 v2 adapter）、backend/evidence/deep-finetune/。
