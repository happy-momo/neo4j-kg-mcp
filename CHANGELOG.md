# Changelog

本项目的所有重要变更记录于此。
格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### Changed
- `validate_schema` 参数名统一为 `schema`（与 `start_extraction` 一致）；
  `schema_yaml` 保留为兼容别名，两者同传报参数歧义
- README 修正：中文版工具清单 12→16 补齐 v0.2.2 新工具；
  安装章节改为 PyPI/uvx/console script；Quick demo 演示 `{"template": ...}` 快捷方式
  与 `document` 三种取值；新增「抽取密度预期」「已知限制」章节与 unverified
  可信分层查询说明；双语互链
- 新增 README 守卫测试（tests/test_readme_consistency.py）：工具表与
  `@mcp.tool` 注册一致性、工具数声明校验，防止文档漂移再次发生

## [0.2.2] - 2026-12-12

### Added
- 状态分片持久化：job 状态按读写特征拆为 chunks/meta/entities/triples 四文件，
  高频写入不再重写整份 job.json（含 embedding 向量）；旧单文件格式惰性迁移。
  实测单次提交重写 606KB→20KB（约 30x），1000 块任务总写入 592MB→19MB
- 批量提交通道 `submit_triples_batch`：一次往返最多 10 块，单锁处理、单条失败隔离
- 新工具 `list_jobs` / `delete_job`（HTTP 暴露模式禁用）/ `get_graph_stats`
- 消歧可见性：job summary 带 `pending_disambiguation` 计数，finished 时列全量未裁决项
- `embedding_model` 空间标记：声明向量来源，异 tag 向量不可比（宁漏勿误），无 tag 向后兼容

### Changed
- 无证据三元组打 `statement_type=unverified` + `confidence=0` 入库（可查询分层）；
  `semantic_pending` 孤儿字段移除，改为 `unverified_count` 计数
- token 经济：schema 解析进程内缓存（lru_cache）；块 0 携带完整 instructions，
  后续块仅 reminder，消除约束文本随块数线性重复
- 写入失败隔离：批事务失败降级逐条重放，单条坏三元组不再连坐整批 49 条
- 工具总数 12 → 16

### Fixed
- 修复分片重构遗留的重复 `load_job` 定义（旧版本仅能读单文件格式，被新版静默覆盖）
- 通过 CI ruff 检查（E/F/I/W）：清理冗余定义、未用导入、import 排序、文件末尾换行

## [0.2.1] - 2026-12-08

### Fixed
- server.json 移除 localhost remote 条目：MCP Registry 校验拒绝非公开 URL
  （invalid-remote-url），PyPI stdio 包为唯一分发通道

## [0.2.0] - 2026-12-08

### Added
- 分块可配置 overlap 窗口（默认 200 字符，0 关闭），跨块边界事实与指代不再丢失
- 抽取效果评估基准：golden set + P/R/F1 评估器（CI 管线回归 F1=1.0 + Agent 社区基准模式）
- 实体消歧 Embedding 通道：submit_triples 支持可选 mention_embedding（宿主 Agent 产向量，
  服务端零模型依赖做余弦计算），跨语言/音译重复（腾讯/Tencent）自动归一或回流裁决
- 内置 Schema 模板扩至 10 个领域：新增电商零售、金融投资、网络安全威胁情报、
  生物分子通路、软件系统架构、影视作品（含守卫测试：所有模板 YAML 必须通过本体校验）
- MCP Registry 发布配置：server.json 元数据（PyPI + Streamable HTTP 双通道）、
  README mcp-name 所有权标记、release 流水线 mcp-registry job（GitHub OIDC，v* tag 触发）
- examples/ 目录：可运行 MCP 客户端示例、docker-compose 编排、10 个模板独立 YAML
- docs/architecture.md：模块划分与关键设计决策说明

### Fixed

### Added
- 分块可配置 overlap 窗口（默认 200 字符，0 关闭），跨块边界事实与指代不再丢失
- 抽取效果评估基准：golden set + P/R/F1 评估器（CI 管线回归 F1=1.0 + Agent 社区基准模式）
- 实体消歧 Embedding 通道：submit_triples 支持可选 mention_embedding（宿主 Agent 产向量，
  服务端零模型依赖做余弦计算），跨语言/音译重复（腾讯/Tencent）自动归一或回流裁决
- 内置 Schema 模板扩至 10 个领域：新增电商零售、金融投资、网络安全威胁情报、
  生物分子通路、软件系统架构、影视作品（含守卫测试：所有模板 YAML 必须通过本体校验）

### Fixed
- 子串别名不触发消歧：mention 与已有实体名/别名存在真子串包含时，无论相似度分值
  一律回流 suspect 裁决（此前 containment×0.9 打分对短别名系统性偏低，
  `涿县`/`腾讯` 等短别名静默新建重复节点）
- embedding/canonical 复用后节点 name 被别名 mention 覆盖（last-write-wins）：
  改为 coalesce 先到先得；registry 别名随写入同步进节点 `aliases` 属性；
  merge_entities 后 source 主名收编进 target 的 `aliases` 节点属性

## [0.1.0] - 2026-12-07

### Added
- 12 个 MCP 工具：Neo4j 配置、Schema 模板/校验、抽取主循环（start/submit/resubmit）、
  任务状态与断点续传、消歧裁决（confirm_entities / merge_entities）、只读图查询、模板获取
- MCP Resources：`kg://jobs`、`kg://jobs/{job_id}`、`kg://schema-templates`、`kg://schema-templates/{name}`
- MCP Prompt：`kg_extraction_prompt`（支持 focus 聚焦定制）
- 实体消歧闭环：字符串相似度预判（≥0.72 建 suspect_duplicate）、候选随响应回流、
  Agent 裁决 + Neo4j 单事务确定性合并
- known_entities Top-K 相关性裁剪（子串命中 > 相似 > 创建序，上限 40）
- 证据感知抽取：evidence_quote 块内定位校验、evidence 溯源记录（拒绝无出处主张）
- 多格式文档解析（PDF/DOCX/DOC/XLSX/XLS/TXT），智能分块（含最小块合并上限不变量）
- 任务级文件锁（HTTP 多客户端并发写保护）
- HTTP Bearer 鉴权（MCP_AUTH_TOKEN，同时禁用 configure_neo4j）与文档读取路径沙箱（MCP_INGEST_ROOT）
- 参数化 Cypher 生成、只读查询白名单（Neo4j 5 兼容 CALL/SHOW 语法）
- GitHub Actions CI（ruff + pytest 矩阵 + 真实 Neo4j e2e）与发布流水线（GHCR/PyPI/Release）

[Unreleased]: https://github.com/happy-momo/neo4j-kg-mcp/compare/v0.2.1...HEAD
[0.2.1]: https://github.com/happy-momo/neo4j-kg-mcp/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/happy-momo/neo4j-kg-mcp/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/happy-momo/neo4j-kg-mcp/releases/tag/v0.1.0
