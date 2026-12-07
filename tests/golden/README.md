# 抽取效果基准（golden set）

固定文档 `document.txt` + 标准答案 `golden_triples.json`。指标为三元组集合级
precision / recall / F1（匹配键：归一化的 head/head_type/relation/tail/tail_type）。

## 两种用法

1. **管线回归（CI 自动）**：`tests/test_eval_pipeline.py` 把标准三元组过真实 server
   管线，F1 必须为 1.0——保证分块/校验/证据定位/去重不丢失、不损坏事实。
2. **Agent 模式（社区基准）**：让**你的 Agent** 读 `document.txt`、按你的 Schema 抽取，
   产出三元组 JSON 存为 pred.json，然后：

   ```bash
   python tests/eval_harness.py --golden tests/golden/golden_triples.json --pred pred.json
   ```

   输出 P/R/F1 与逐条 missing/unexpected 差异。欢迎在 PR/Discussions 中分享不同
   平台、不同模型的跑分结果（注明模型与 Schema）。

## 注意

- Agent 模式下 F1 受三重因素影响：**你的模型能力、你的 Schema 设计、服务器管线**。
  先跑 `test_eval_pipeline.py` 确认管线 F1=1.0，再归因 Agent 模式的损失。
- 标准答案只覆盖文档中的显式事实；额外合理抽取会计为 false positive（严格口径）。
- golden 文档刻意包含了"智谱AI / 智谱AI公司"这类相似表述与一个无关系的干扰段落，
  用于考察实体归一与抗噪声能力。
