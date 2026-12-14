# finetuning Specification

## Purpose

模型微调闭环：从运行轨迹与人工审批沉淀 SFT 数据并过质量门，LoRA 微调小模型（CPU 小规模真跑产出可加载 adapter），微调前后在客服评估集对比准确率/格式合规率/延迟，微调模型经 Ollama 挂为可选执行器并支持版本回滚。

## Requirements

### Requirement: SFT 数据管线与质量门
系统 SHALL 从运行轨迹与人工审批沉淀 SFT 数据（客服修正、分析确认、
Critic 驳回后修正），只收人工确认或评估通过样本，带来源与版本，产出
chat JSONL 与校验报告。

#### Scenario: 数据导出
- **WHEN** 运行数据管线
- **THEN** 产出 JSONL 与质量门统计（收/拒条数与原因）

### Requirement: LoRA 微调真跑与诚实标注
系统 SHALL 对 Qwen2.5-0.5B-Instruct 做 LoRA 微调（CPU 小规模真跑：
产出可加载 adapter 并实测推理），记录超参；若依赖阻塞，如实报告阻塞
点并给出替代验证（数据管线+格式校验+基线评估），禁止把脚本备好说成
已微调。

#### Scenario: 微调前后对比
- **WHEN** 微调完成
- **THEN** 客服评估集给出微调前后分类准确率/格式合规率/延迟对比数字

### Requirement: 微调模型可选执行器与回滚
微调模型 SHALL 经 Ollama 挂为可选执行器（env 切换），adapter/数据/
评估报告版本绑定记录，可回滚上一版本；前端显示执行器与模型版本。

#### Scenario: 执行器切换
- **WHEN** env 选择微调执行器
- **THEN** 客服分流由微调模型执行且版本可见

### Requirement: Full-data LoRA retrain with hard-example oversampling
The finetuning pipeline SHALL support training on the full SFT dataset with hard-example oversampling and multiple epochs, producing a versioned adapter with a training log.

#### Scenario: v2 adapter produced
- **WHEN** train_lora_v2.py runs to completion
- **THEN** adapters/v2 contains a loadable adapter and train_log.jsonl with per-step loss

### Requirement: Honest before/after evaluation
The evaluation SHALL report v2 accuracy, hard-subset accuracy and format compliance against the rule baseline and v1 on the same eval set, without claiming improvement that the numbers do not support.

#### Scenario: Comparison report generated
- **WHEN** evaluation completes
- **THEN** a report lists rule/v1/v2 metrics side by side with the eval set size
