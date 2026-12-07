# 安全策略

## 报告漏洞

请勿通过公开 Issue 报告安全漏洞。使用 GitHub 的
[私密安全公告（Private Security Advisory）](https://github.com/happy-momo/neo4j-kg-mcp/security/advisories/new)
报告，我们会在 7 天内响应。

## 安全设计

| 机制 | 说明 |
|------|------|
| 参数化 Cypher | 所有值经 `$param` 传递；标签/关系类型经 `sanitize_identifier` 白名单清洗 |
| 只读查询白名单 | `query_graph` 仅放行 MATCH/OPTIONAL/WITH/RETURN/UNWIND/SHOW 与 `CALL db.*` 只读程序；写关键字、`dbms.*` 一律拒绝；LIMIT 强制夹紧 ≤1000 |
| 文件读取沙箱 | 设置 `MCP_INGEST_ROOT` 后，文档路径必须落在该根目录之下 |
| HTTP Bearer 鉴权 | 设置 `MCP_AUTH_TOKEN` 后 HTTP 模式强制鉴权，并禁用 `configure_neo4j`（防连接接管） |
| 任务级文件锁 | 防止多客户端并发写同一任务造成的状态覆盖 |
| 幂等写入 | MERGE 语义，重试/续跑不产生重复数据 |

## 部署建议

- **HTTP 模式必须置于内网或反向代理之后**；不要把未设 `MCP_AUTH_TOKEN` 的实例暴露到公网
- 为服务端 Neo4j 账号使用最小权限凭据（仅读写目标库，禁用管理权限）
- `.data/jobs/` 含文档原文与抽取进度，按敏感数据处理
