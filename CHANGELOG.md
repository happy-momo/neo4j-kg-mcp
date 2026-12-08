# Changelog

本项目的所有重要变更记录于此。
格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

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
