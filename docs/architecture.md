# 架构与设计决策

本文档说明 neo4j-kg-mcp 的模块划分与关键设计决策的"为什么"。
入门用法见 [README](../README.md)，贡献流程见 [CONTRIBUTING](../CONTRIBUTING.md)。

## 模块划分

```
kg_mcp/
├── server.py           MCP 工具/资源/prompt 定义；抽取会话编排（约 900 行，唯一的状态机所在）
├── schema_manager.py   YAML 本体解析校验；三元组校验（拒绝原因回流）；内置模板
├── cypher.py           参数化 MERGE 查询生成（防注入：标签内插前清洗、值全部 $param）
├── graph_store.py      Neo4j driver 管理；事务批写入；只读白名单查询；消歧合并
├── extraction_store.py 任务状态持久化（job.json 原子写）；文件锁；实体 registry
├── entity_similarity.py 字符串/embedding 相似度；suspect_duplicate 预判
├── doc_loader.py       PDF/DOCX/XLSX/TXT 解析；分块（chunk_size + overlap + 最小块合并）
└── settings.py         Neo4jTarget 等环境变量解析
```

依赖方向单向：`server → {schema_manager, cypher, graph_store, extraction_store, doc_loader}`，
底层模块互不依赖（`entity_similarity` 被 `extraction_store` 调用）。所有 Neo4j 访问
收口在 `graph_store`，所有磁盘持久化收口在 `extraction_store`。

## 关键设计决策

### 不内置 LLM

服务器的职责边界是**图谱写入层**：解析、校验、Cypher 生成、幂等写入。
抽取质量由宿主平台的模型决定，服务器不做任何模型调用、不持有 API Key。
这带来三个结果：装好即用（只配 Neo4j）；成本归用户现有订阅；模型升级自动受益。
任何引入模型依赖的 PR 不会被接受（见 CONTRIBUTING）。

### 拒绝并解释，而非静默过滤

三元组校验失败时返回结构化原因（类型不在 schema、端点不匹配、证据引文不在块内……），
Agent 可当场修正后 `resubmit_triples`。这换来的是无静默数据缺口——图谱里没有的东西
一定是因为抽取没产出或 Agent 放弃，而不是服务器悄悄丢了。

### 幂等 MERGE 写入

节点按 `entity_id`（或首块 `{name}` 兜底）MERGE，关系按 (head, type, tail) MERGE。
断点续传、重复提交、多客户端重试都天然安全。代价是"同一 triple 永远只落一条边"，
因此 `total_triples`（提交计数）与图内边数可能不同，`write_stats.new_triples` 记录
Neo4j 实际新建数。

### 关系名全局唯一（已知限制）

Schema 中关系名是 Cypher 关系类型，写入校验按关系名全局唯一处理——同名不同端点
（如 `investsIn: Fund→Company` 与 `investsIn: Company→Fund`）会被拒。建模时用不同
关系名表达（`investsIn` / `capitalInjectionInto`）。放开此限制需要写入路径改为
按 (head, type, tail) 三元组校验端点，见 GitHub Issues 路线图。

### 实体消歧的三层设计

1. **归一化**：空白/大小写折叠，精确命中直接复用 canonical。
2. **相似度预判**：字符串相似度 ≥ 0.72，或真子串包含（任一方向，无分值门槛），
   或 embedding 余弦 0.80–0.92 → 新实体建为 `suspect_duplicate` 并回流候选，
   **不静默建重复节点**。embedding ≥ 0.92 直接复用（别名收编，不打断对话）。
   向量由宿主 Agent 产出，服务器只做确定性余弦——保持零模型依赖。
3. **Agent 裁决**：`merge_entities`（单事务：关系迁移、属性非破坏合并、源主名收编
   进 target aliases）或 `confirm_entities`（确认为不同实体，停止回流）。

设计取向：**宁可误报让 Agent 裁决，不可漏报静默建重复节点**。裁决成本是一次工具
调用，重复节点的成本是图谱质量持续劣化。

### 上下文经济学

长文档场景下 Agent 的上下文是稀缺资源，三处针对设计：

- `known_entities` 按相关性裁剪（子串命中 → 相似名 → 创建序兜底，上限 40），不全量返回
- schema 模板列表只给摘要，完整 YAML 按需 `get_schema_template`
- 只读查询 LIMIT 强制夹紧 ≤ 1000，节点/边对象序列化为摘要（前 8 个属性）

### 安全模型

| 威胁 | 防线 |
|------|------|
| Cypher 注入 | 值全部 `$param` 参数化；标签/关系类型 `sanitize_identifier` 白名单清洗后内插 |
| 只读逃逸 | `query_graph` 白名单（MATCH/OPTIONAL/WITH/RETURN/UNWIND/SHOW/CALL db.*），写关键字词边界拒绝 |
| 任意文件读取 | `MCP_INGEST_ROOT` 路径沙箱（resolve() 后必须落在根下，防 symlink 穿越） |
| HTTP 接管 | `MCP_AUTH_TOKEN` Bearer 鉴权；设置后 `configure_neo4j` 禁用（防连接重指） |
| 并发覆盖 | 任务级文件锁（filelock） |

详见 [SECURITY.md](../SECURITY.md)。

## 已知限制 / 路线图

- 关系名全局唯一（见上）
- 极小文档（< min_chunk_size）静默合并为单块，无提示
- 工具响应文案目前为中文（i18n 在路线图中）
- 节点属性 title 等非声明属性在部分路径下会丢失（MERGE 只写声明属性）
