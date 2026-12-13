# 微调报告（v0.3 子任务 C）

任务：客服意图分类 + 结构化回复。模型输出 JSON：`category`、`policy_ids`、`draft_points`（回复要点）。
所有数字均为本机实测；样本规模与限制如实标注，不把「脚本备好」说成「已微调」——本次 LoRA 为真实训练，adapter 已产出并实测推理。

## 1. SFT 数据管线（backend/finetune/build_sft.py）

- 来源：`constructed_from_seed`——由种子工单（`app.seed.SEED_TICKETS`，10 条）与政策库（`app.seed.POLICIES`，5 条）构造扩增，**不是真实用户数据**。
- 构造方式：每类意图有「易」模板（含规则关键词）与「难」改写模板（不含 `services.support.RULES` 关键词，测泛化），槽位（商品/天数/开场白）确定性组合，随机种子 42；助手 JSON 要点由政策原文与规则草稿 `DRAFTS` 拆分，逐类人工核对。候选池混入 6 条噪声样本（错误政策/超承诺词/编造订单号/非法类别/重复）验证质量门拦截。
- 质量门（人工校验规则）：类别合法、政策引用存在、政策与类别映射一致、无超政策承诺词、无敏感词、无编造订单号、`draft_points` 非空、JSON 可解析、用户文本去重。
- 结果（`backend/finetune/data/data_report.json`）：候选 166 条，接受 156 条，拒绝 10 条（duplicate 5、policy_category_mismatch 2、overpromise 2、policy_not_exist 1、fabricated_order_id 1、illegal_category 1、missing_policy_ids 1，含多因重叠）。
- 切分：训练 121 条、评估 35 条，文本零重叠；评估集每类 7 条（难改写 4 + 易 3），难子集占 20/35。
- 区分度校验：规则引擎在易子集 15/15 全对，难子集仅 6/20——评估集能区分「背关键词」与「真泛化」。

## 2. LoRA 训练（backend/finetune/train_lora.py）——真跑

- 环境：本机 CPU（4 核，与其他任务共享）、Python 3.12；`torch 2.15.0+cpu`、`transformers 5.27.1`、`peft 0.22.0`（pip 安装成功，torch CPU 轮子 209.5MB；首次下载因 15s 读超时反复重试，改长超时后成功）。
- 基座：`Qwen/Qwen2.5-0.5B-Instruct`（HF 下载成功，约 954MB 缓存）。
- 超参：LoRA r=8、alpha=16、target=q/k/v/o/gate/up/down_proj，可训练参数 4,399,104（0.88%）；bfloat16；样本 64 条（训练集前 64）；batch 2；lr 2e-4（AdamW）；max_len 320；prompt 部分 label 置 -100，只训助手 JSON。
- 结果：30 步完成，总时长 440.2s；loss 2.7116 → 0.0210（逐步日志 `adapters/v1/train_log.jsonl`，超参 `adapters/v1/train_config.json`，status=trained）。
- 产物：`backend/finetune/adapters/v1/adapter_model.safetensors`（17MB）+ adapter_config + tokenizer，可加载。训练后探针推理实测：输入退货改写句，输出合法 JSON 且类别/政策正确。
- 诚实标注：64 条 × 30 步 ≈ 1 个 epoch，loss 极低含记忆成分；泛化水平以第 3 节评估为准，不以训练 loss 为准。

## 3. 微调前后评估（backend/finetune/evaluate.py → eval_compare.json）

评估集 35 条（构造数据，见第 1 节）。模型推理：CPU 批量生成 batch=7、贪心解码、max_new_tokens=120；`avg_latency_ms` 为批量摊销延迟（规则基线逐条计时）。本机 CPU 与其他任务共享，延迟只作量级参考。

| 执行器 | 准确率 | 易子集 | 难子集 | 格式合规率 | 平均延迟 |
|---|---|---|---|---|---|
| 规则基线（RuleExecutor） | 0.600 | 1.000（15/15） | 0.300（6/20） | 1.000 | ~0 ms |
| 基座 Qwen2.5-0.5B（未微调） | 0.200 | 0.200 | 0.200 | 0.000 | 3165 ms |
| LoRA v1（微调后） | 0.571 | 0.800（12/15） | 0.400（8/20） | 0.800 | 14896 ms |

结论（实测，不粉饰）：
- 微调对基座的提升显著：格式合规 0.000 → 0.800，准确率 0.200 → 0.571。基座零样本恒输出 `order_status` 且 policy_ids/draft_points 为空，格式全不合规。
- 难子集（无关键词改写）LoRA 0.400 > 规则 0.300，说明模型学到了关键词之外的语义；但易子集 LoRA 0.800 < 规则 1.000，总准确率仍略低于规则基线（0.571 vs 0.600）。当前规模（64 条/30 步）下，**微调模型尚不能替代规则引擎**，适合作为规则降级兜底或继续训练的起点。
- LoRA 失败归因（15 条错例）：① 难例偏向 `order_status`（含糊表达被吸到物流类）为大头；② 自创类别 `move`、`product_info` 及不存在的政策 `POL-PRODUCT-01`（幻觉，3 条）；③ 3 条 JSON 缺收尾 `}` 导致解析失败（类别本身判对）。Ollama 侧以 `format: "json"` 约束解码可缓解 ③，执行器对 ② 做政策存在性校验并降级规则。
- 改进路径（未执行，待后续）：用满 121 条训练集多 epoch、难例过采样、类别约束解码、训练后以本评估集做回归门禁。

## 4. Ollama 执行器（backend/app/agents/ollama_executor.py）

- 接口：`triage(text)` / `classify(text)` / `draft(text)`，与规则层兼容；env `OLLAMA_MODEL`（默认 `commercepilot-support:v1`）、`OLLAMA_BASE_URL`（默认 `http://localhost:11434`），`SUPPORT_EXECUTOR=ollama` 启用。
- 降级纪律：Ollama 不可达或输出不合规（类别非法/政策不存在/要点为空）时明确降级 Rule，返回 `degraded=true` 与原因，绝不假装模型已执行。
- **实测状态：本机无 Ollama 进程且未安装 Ollama 二进制（curl 连接拒绝），未做真实 Ollama 推理实测**；已用 httpx MockTransport 做 mock 测试（成功/不可达降级/输出不合规降级三条路径，见 tests）。
- Modelfile：`backend/finetune/make_modelfile.py` 已生成 `Modelfile`（`FROM qwen2.5:0.5b-instruct` + `ADAPTER adapters/v1` + SYSTEM + temperature 0）与 GGUF 路径（`merge_adapter.py` 合并脚本 + `Modelfile.gguf`）。合并本身 CPU 可做（0.5B），GGUF 转换需 llama.cpp 工具链；**两条路径均未在本机执行**（无 Ollama），命令：`ollama create commercepilot-support:v1 -f backend/finetune/Modelfile`。
- 版本绑定：`backend/finetune/versions.json`（active=v1，adapter 路径/数据版本 sft-v1/评估报告路径/Ollama 模型名）；`register_version` / `rollback_version` 实现回滚指针并有测试覆盖。

## 5. 测试（backend/tests/test_finetune.py，7 条全绿）

数据计数与报告、样本格式与质量门（好/坏/重复）、规则基线评估可跑（易 1.0 / 难 <1.0）、Ollama mock 成功与两种降级、版本注册与回滚。测试不依赖 torch 与网络；模型缺失时评估脚本只跑规则基线并明示（替代验证路径已实测：`evaluate.py --skip-models` 输出 adapter_present=false 与规则指标）。

## 6. 限制与未尽事项

- 数据为构造数据（种子工单扩增），结论不能外推到真实用户流量；真实轨迹/人工审批数据接入后应重训重评。
- CPU 训练与推理延迟高（摊销约 15s/条，含同机争用）；生产部署应走 Ollama/GGUF 量化或 GPU。
- Ollama 执行器已挂入主请求链路（`backend/app/main.py` 按 `SUPPORT_EXECUTOR=ollama` env 切换调用 `get_support_executor()`，不可达/不合规降级规则并标注）；真实 Ollama 推理仍待装有 Ollama 的环境实测。
