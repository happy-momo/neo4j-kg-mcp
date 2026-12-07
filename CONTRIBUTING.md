# 贡献指南

感谢关注 neo4j-kg-mcp！欢迎 Issue 与 PR。

## 开发环境

```bash
git clone https://github.com/happy-momo/neo4j-kg-mcp
cd neo4j-kg-mcp
pip install -r requirements.txt
pip install ruff
```

## 开发流程

1. 从 `main` 切功能分支：`git checkout -b feat/your-feature`
2. **测试先行**：先写失败测试，再实现（TDD）
3. 全部测试通过：`pytest tests/ -v`
4. Lint 通过：`ruff check kg_mcp tests`
5. 提交（遵循 Conventional Commits：`feat:` / `fix:` / `docs:` / `chore:`）
6. 发起 PR，CI 必须全绿

## 测试

- 单元测试在 `tests/`，无需任何外部服务即可运行
- 真实 Neo4j e2e（`tests/e2e_real_neo4j.py`）需要本地 Neo4j 5.x：

```bash
docker run -d --name kg-mcp-test -p 17687:7687 \
  -e NEO4J_AUTH=neo4j/test-password neo4j:5
export NEO4J_TEST_URI=bolt://localhost:17687
export NEO4J_TEST_USER=neo4j
export NEO4J_TEST_PASSWORD=test-password
pytest tests/ -v          # e2e 包装自动启用
docker rm -f kg-mcp-test
```

## 约定

- 服务器**永不内置 LLM**——任何引入模型调用/API Key 的设计不会被接受
- 工具响应注意 token 经济性：列表给摘要、全文按需获取
- 拒绝必须带原因回流（Agent 可修正重试），不静默丢弃
