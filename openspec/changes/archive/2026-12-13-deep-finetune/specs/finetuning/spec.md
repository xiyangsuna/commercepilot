# finetuning Specification

## ADDED Requirements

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
