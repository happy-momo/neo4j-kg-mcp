## 变更说明

<!-- 做了什么，为什么 -->

## 测试

- [ ] `pytest tests/ -v` 全部通过
- [ ] `ruff check kg_mcp tests` 无告警
- [ ] 涉及 Neo4j 语法/写入路径的改动跑过真实 Neo4j e2e

## 检查清单

- [ ] 未引入 LLM 依赖 / API Key
- [ ] 工具响应遵循 token 经济性原则
- [ ] README（中/英）已同步（若涉及工具或配置变更）
