# neo4j-kg-mcp

<!-- mcp-name: io.github.happy-momo/neo4j-kg-mcp -->

<p align="right"><a href="README.md">English</a> | 简体中文</p>

**Neo4j 知识图谱 MCP 服务器 · 面向 AI Agent** —— 零 LLM 配置，把 PDF、Word、Excel 和纯文本直接变成 Neo4j 知识图谱。

<p align="center">
  <strong>不内置 LLM，不需要任何 API Key —— 你的 Agent 就是抽取引擎。</strong><br/>
  一个遵守 <a href="https://modelcontextprotocol.io">Model Context Protocol（MCP）</a> 的服务器，<br/>
  让 Claude Code、Cursor、WorkBuddy 及任意支持 MCP 的 Agent，<br/>
  从文档中抽取实体与关系，通过幂等的 <code>MERGE</code> 直接写入 <a href="https://neo4j.com">Neo4j</a>。
</p>

<p align="center">
  <a href="https://github.com/happy-momo/neo4j-kg-mcp/actions/workflows/ci.yml"><img src="https://github.com/happy-momo/neo4j-kg-mcp/actions/workflows/ci.yml/badge.svg" alt="CI"/></a>
  <a href="https://pypi.org/project/neo4j-kg-mcp/"><img src="https://img.shields.io/pypi/v/neo4j-kg-mcp?style=flat-square&color=3776AB" alt="PyPI"/></a>
  <a href="https://ghcr.io/happy-momo/neo4j-kg-mcp"><img src="https://img.shields.io/badge/ghcr.io-happy--momo%2Fneo4j--kg--mcp-2496ED?style=flat-square&logo=docker" alt="GHCR"/></a>
  <a href="https://glama.ai/mcp/servers/happy-momo/neo4j-kg-mcp"><img src="https://glama.ai/mcp/servers/happy-momo/neo4j-kg-mcp/badges/score.svg" alt="Glama MCP score"/></a>
  <img src="https://img.shields.io/badge/Python-3.10+-3776AB?style=flat-square&logo=python" alt="Python 3.10+"/>
  <img src="https://img.shields.io/badge/Neo4j-5.x-4581C3?style=flat-square&logo=neo4j" alt="Neo4j 5.x"/>
  <img src="https://img.shields.io/badge/MCP-server-F9AB00?style=flat-square" alt="MCP Server"/>
  <img src="https://img.shields.io/badge/License-MIT-yellow.svg?style=flat-square" alt="MIT"/>
</p>

<p align="center">
  <img src="assets/demo.gif" alt="neo4j-kg-mcp — 文档进，知识图谱出（像素 3D 演示）" width="720">
  <br/>
  <sub>🖱️ <a href="https://happy-momo.github.io/neo4j-kg-mcp/">交互式 3D 演示</a> — 可拖拽环绕</sub>
</p>

---

## 为什么会有这个项目

市面上大多数知识图谱 MCP 服务器都内置 LLM 调用，要求你再配置一个 API Key。
**neo4j-kg-mcp** 反其道而行：抽取由宿主平台的模型——Claude、GPT、Gemini、DeepSeek 等——
在你的 Agent 内部的对话循环中完成，服务器专职处理图谱写入层：文档解析、**本体校验**、
**参数化 Cypher 生成**、可审计的 Neo4j 写入。

它是 MCP 生态里缺失的那块“图谱构建”拼图：

- **零 LLM 配置** —— 服务器本身无任何 LLM 依赖，装好只需配一个 Neo4j 连接
- **Schema 驱动 & 交互式生成** —— 用 YAML 定义本体，与 Agent 对话式校验、迭代直到通过
- **长任务友好** —— 逐块在对话中推进、崩溃/重启后续跑、永不产生重复节点

---

## 功能特性

| 特性 | 说明 |
|------|------|
| 🔌 **MCP 原生** | 16 个工具、4 个资源、1 个 prompt；stdio（Claude Code、Cursor）或 Streamable HTTP（WorkBuddy、Dify、n8n、自定义 Agent）双端可用 |
| 🤖 **Agent = 引擎** | 无内置 LLM、无 API Key —— 抽取质量跟随你平台的模型水平 |
| 📚 **多格式文档** | PDF、DOCX/DOC、XLSX/XLS、TXT —— 单文件、文件夹批量、内联文本三种方式 |
| 📝 **本体（Schema）管理** | 10 个开箱即用领域模板（人员组织/供应链/学术/医疗/电商/金融/威胁情报/生物/架构/影视）+ 自定义 YAML；`validate_schema` 返回结构化错误清单，Agent 可迭代修正 |
| 🧱 **约束强制执行** | 写入前按本体校验实体类型、关系类型与端点约束 |
| 🛡️ **安全设计** | 参数化 Cypher（防注入）、标识符清洗、只读查询白名单 |
| ⏸️ **断点续传** | 按任务落盘进度；崩溃或重启后恢复 |
| 🔗 **跨块重叠** | 可配置 overlap 窗口（默认 200 字符），跨块指代与边界事实不再丢失 |
| ♻️ **幂等写入** | `MERGE` 语义 —— 续跑或重复提交分块不会产生重复节点/边 |

---

## 快速体验

对 Agent 说一句话即可，例如：

```
用「软件系统架构」模板把 docs/design.pdf 入库，然后给我看图谱统计
```

Agent 会在对话循环里自动完成：

```
 1. start_extraction(document={...}, schema={"template": "软件系统架构"})
      ← {job_id, total_chunks, chunk_text, instructions}
 2. Agent 读 chunk_text 产出三元组 → submit_triples
      ← {accepted, rejected:[{triple, reason}], next_chunk}   ← 下一块随提交响应返回
 3. ……循环直到 chunks_remaining 为 0……
 4. get_graph_stats 验证入库规模；query_graph 在 Neo4j 中细查
```

随时可打断并给 Agent 新指令（如"公司名统一用全称"），从下一块起立即生效。

**最小上手路径**：不想写 Schema？`schema={"template": "模板名"}` 直接引用内置
模板（10 个领域可选，见 `list_schema_templates`），跳过草拟和校验环节。

`document` 参数的三种取值：

```json
{"type": "path",   "path": "/docs/report.pdf", "name": "report.pdf"}
{"type": "text",   "content": "内联文本……",       "name": "note.txt"}
{"type": "folder", "path": "/docs/batch/",        "name": "docs"}
```

---

## 安装与配置

### 前置要求

- Python 3.10+
- 运行中的 Neo4j 5.x

### 1. 安装

已上架 [PyPI](https://pypi.org/project/neo4j-kg-mcp/)，无需克隆仓库：

```bash
# Claude Code / Cursor 直接可用（推荐，无需手动安装）
uvx neo4j-kg-mcp

# 或安装到环境（含 console script）
pip install neo4j-kg-mcp
neo4j-kg-mcp   # 等价于 python -m kg_mcp.server
```

从源码开发：

```bash
git clone https://github.com/happy-momo/neo4j-kg-mcp
cd neo4j-kg-mcp
pip install -e .
```

### 2. Claude Code / Cursor（stdio）

在 `.mcp.json` 中添加（uvx 版，推荐）：

```json
{
  "mcpServers": {
    "neo4j-kg-mcp": {
      "command": "uvx",
      "args": ["neo4j-kg-mcp"],
      "env": {
        "NEO4J_URI": "bolt://localhost:7687",
        "NEO4J_USER": "neo4j",
        "NEO4J_PASSWORD": "your_password"
      }
    }
  }
}
```

或用 pip 安装后的模块形式：

```json
{
  "mcpServers": {
    "neo4j-kg-mcp": {
      "command": "python",
      "args": ["-m", "kg_mcp.server"],
      "env": {
        "NEO4J_URI": "bolt://localhost:7687",
        "NEO4J_USER": "neo4j",
        "NEO4J_PASSWORD": "your_password"
      }
    }
  }
}
```

不设 `NEO4J_*` 环境变量也行——直接在对话里调用 `configure_neo4j` 传入凭据。

### 3. Docker（服务器部署与平台对接推荐）

发布流水线会向 GHCR 推送多架构镜像：

```bash
# 第一步：启动 Neo4j
docker run -d --name neo4j-kg -p 7687:7687 \
  -e NEO4J_AUTH=neo4j/your-password neo4j:5

# 第二步：启动 MCP 服务器（HTTP 模式）
docker run -d --name neo4j-kg-mcp -p 8765:8765 \
  -e NEO4J_URI=bolt://host.docker.internal:7687 \
  -e NEO4J_USER=neo4j \
  -e NEO4J_PASSWORD=your-password \
  -e MCP_AUTH_TOKEN=your-secret-token \
  ghcr.io/happy-momo/neo4j-kg-mcp:latest
```

平台对接地址 `http://<host>:8765/mcp`，请求头 `Authorization: Bearer your-secret-token`。
完整的 neo4j + server 编排（含文档目录挂载）见
[`examples/docker-compose.yml`](examples/docker-compose.yml)。

### 4. WorkBuddy / Dify / n8n（Streamable HTTP）

> **安全提示**：HTTP 模式会向网络暴露 MCP 接口。生产环境务必设置 `MCP_AUTH_TOKEN`
> 启用 Bearer 鉴权（未设置时 HTTP 不鉴权，仅适合隔离的本机/可信内网），并推荐设置
> `MCP_INGEST_ROOT` 限制文档读取范围。

```bash
# 本地（仅本机可访问）
python -m kg_mcp.server --http

# 对外暴露（务必先设好 MCP_AUTH_TOKEN）
export MCP_AUTH_TOKEN=your-secret-token
python -m kg_mcp.server --http --host 0.0.0.0 --port 8765
```

平台对接地址：`http://<host>:8765/mcp`，并在连接上设置
**Authorization** 头为 `Bearer <MCP_AUTH_TOKEN>`（Dify / n8n / WorkBuddy 的
HTTP 集成均支持自定义请求头）。

设置 `MCP_AUTH_TOKEN` 后 `configure_neo4j` 被禁用（防止连接被任意客户端接管），
请改用环境变量 `NEO4J_URI / NEO4J_USER / NEO4J_PASSWORD` 提供连接。

### 环境变量

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `NEO4J_URI` | `bolt://localhost:7687` | Neo4j Bolt 地址 |
| `NEO4J_USER` | `neo4j` | 用户名 |
| `NEO4J_PASSWORD` | — | 密码（若用 `configure_neo4j` 可省略） |
| `MCP_AUTH_TOKEN` | — | **仅 HTTP 模式**。设置后 HTTP 请求必须携带 `Authorization: Bearer <token>`，否则 401；同时禁用 configure_neo4j |
| `MCP_INGEST_ROOT` | — | 设置后 path/folder 文档读取被限制在该根目录之下（路径沙箱） |

任务进度存放于 `.data/jobs/<job_id>/`，删除该目录即重置。

### 已上架 MCP 官方 Registry

本服务器已发布至 MCP 官方
[Registry](https://registry.modelcontextprotocol.io)（名称
`io.github.happy-momo/neo4j-kg-mcp`），支持 Registry 的客户端可直接发现并安装。
元数据在 [`server.json`](server.json)；打 `v*` tag 发布新版本时由 GitHub Actions
自动推送（GitHub OIDC 认证，无持久凭据）。手动发布：安装 `mcp-publisher`，
执行 `mcp-publisher login github` 后 `mcp-publisher publish`。

### 安装前在线试用

在 [Glama](https://glama.ai/mcp/servers/happy-momo/neo4j-kg-mcp)
上浏览本服务器的工具与质量评分，并可用
[MCP Inspector](https://glama.ai/mcp/inspector) 在线实测——无需安装。

---

## 工具清单（16 个）

| 工具 | 作用 |
|------|------|
| `configure_neo4j` | 设置并测试 Neo4j 连接 |
| `list_schema_templates` | 列出内置本体模板摘要（完整 YAML 用 get_schema_template）。内置 10 个领域模板：人员组织关系、产品供应链、学术论文引用、医疗健康知识、电商零售、金融投资、网络安全威胁情报、生物分子通路、软件系统架构、影视作品 |
| `get_schema_template` | 按名获取内置模板的完整 YAML |
| `validate_schema` | 校验本体 YAML（参数 `schema`），返回结构化错误清单供 Agent 迭代 |
| `start_extraction` | 解析文档、分块，返回第 0 块 + 抽取指令 |
| `submit_triples` | 校验并写入某一块的三元组，返回下一块 + 消歧候选 |
| `submit_triples_batch` | **批量提交**：一次往返最多 10 块，单条失败隔离——大文档对话轮次与 token 消耗大幅下降 |
| `resubmit_triples` | 重提被拒/修正后的三元组：重新校验写入，不移动块进度 |
| `get_job_status` | 查询任务进度（含未裁决消歧数） |
| `list_jobs` | 列出全部任务摘要（找回 job_id） |
| `delete_job` | 删除任务进度（HTTP 暴露模式下禁用；不删图数据） |
| `get_graph_stats` | 图谱统计：节点/关系按类型计数，一行验证入库效果 |
| `resume_extraction` | 从一个任务的首个未完成块续跑 |
| `confirm_entities` | 消歧裁决：确认 suspect 实体"确是不同实体"（不再回流） |
| `merge_entities` | 消歧裁决：把 source 实体确定性合并进 target 实体 |
| `query_graph` | 只读 Cypher 查询（白名单：MATCH/OPTIONAL/WITH/RETURN/UNWIND + db.* 系统调用，LIMIT 强制夹紧，`limit` 参数 1-1000） |

### MCP Resources 与 Prompts

除工具外，服务器还暴露 MCP 原生资源与提示模板：

- `kg://jobs` / `kg://jobs/{job_id}` —— 任务摘要（JSON），宿主平台可原生展示任务列表
- `kg://schema-templates` / `kg://schema-templates/{name}` —— Schema 模板（摘要 JSON / 完整 YAML）
- Prompt `kg_extraction_prompt(schema_yaml, focus)` —— 可定制的抽取指令模板

### 抽取效果基准

`tests/golden/` 内置固定文档 + 标准答案与 P/R/F1 评估器（`tests/eval_harness.py`，零 LLM 依赖）。
CI 保证服务器管线对标准三元组零丢失（F1 = 1.0——分块不切断、校验不误拒、去重不误伤）。
让你的 Agent 跑同一文档后对比：

```bash
python tests/eval_harness.py --golden tests/golden/golden_triples.json --pred pred.json
```

欢迎在 Discussions 分享跑分（注明模型与 Schema）——抽取质量从此可以跨平台、跨模型横向比较。

### 示例 Schema（本体）YAML

```yaml
entities:
  - name: Person
    properties: [name, role]
  - name: Company
    properties: [name, industry]

relationships:
  - {head: Person, relation: worksAt, tail: Company}
  - {head: Person, relation: develops, tail: Product}
```

### 证据溯源与可信分层

三元组可携带 `evidence_quote`（引文会做块内定位校验，不在块内的主张被
`semantic_rejected` 拒收），引文与文档哈希、块索引一并写入关系属性。

**未携带证据的三元组入库时打 `statement_type=unverified`、`confidence=0`**——
仍然写入图谱（无静默丢失），但作为独立层可查询，溯源敏感的下游可过滤：

```cypher
// 只取有据可查的事实
MATCH ()-[r]->() WHERE r.statement_type = 'explicit' RETURN r
// 全量统计，未验证部分打标
MATCH ()-[r]->() RETURN r.statement_type, count(*)
```

### 实体消歧闭环

实体消解由三层组成：字符串归一化（空白/大小写）、相似度预判、Agent 裁决。当提交的
mention 与同类型已有实体**相似但不完全相等**（真子串包含或字符串相似度 ≥ 0.72）时，
服务器**不再静默新建第二个节点**，而是把新实体建为 `suspect_duplicate` 状态、快照候选，
并在响应的 `disambiguation_candidates` 字段回流：

```json
{
  "disambiguation_candidates": [
    {
      "new_mention": "智谱AI公司",
      "new_type": "Organization",
      "new_entity_id": "organization:472f…",
      "candidates": [{"entity_id": "organization:8c1a…", "name": "智谱AI", "score": 0.8}]
    }
  ]
}
```

Agent（或用户）随后做语义裁决：`merge_entities` 把 suspect 合并进已有实体
（Neo4j 单事务确定性合并——关系迁移、属性非破坏合并、删除源节点、registry 别名统一、
source 主名收编进 target 的 `aliases` 节点属性），
或 `confirm_entities` 确认 suspect 确是独立实体。每块回传的 `known_entities` 按
相关性裁剪（子串命中 → 相似名 → 创建序兜底，上限 40 条）而非全量 registry，
长文档场景下上下文规模保持稳定。裁决后的别名随后续写入同步进节点属性；
canonical 复用命中时节点主名先到先得（`coalesce`），别名 mention 不覆盖首个
mention 建立的主名。

**Embedding 通道（可选）**：字符串相似度抓不住跨语言/音译重复（腾讯/Tencent、谷歌/Google）。
提交三元组时可附带 `head_mention_embedding` / `tail_mention_embedding`——向量由宿主 Agent
的 embedding 能力产出，服务器零模型依赖，只做确定性余弦计算：cos ≥ 0.92 直接复用已有实体
并收编别名（不回流裁决）；0.80–0.92 并入 suspect 候选回流裁决。响应的 `known_entities`
会带出已有实体的 embedding 向量，Agent 后续块可直接在同一向量空间比对。不传该字段时行为
与纯字符串通道完全一致。

### 抽取密度预期

图谱的实体/关系密度由**宿主 Agent 的模型**决定（服务器零 LLM），合理预期：

- 每 ~2000 字块产出 5–15 条三元组是正常区间；低于此说明模型偏保守，可在对话中
  给出更明确的抽取指令（如"把每个超参数、脚本、API 端点都入图"）
- 教程/代码密集型文档的可抽取密度天然低于叙事型文档（代码逐行内容在本体下
  通常无三元组可抽）——用更细的本体（把脚本、配置项、API 端点定义为实体类型）
  可显著提升密度
- 提交越多写越多：`get_graph_stats` 一行验证入库规模；`tests/eval_harness.py`
  可对你的 Agent 跑标准文档做 P/R/F1 量化

## 已知限制

诚实列出当前边界（设计依据见 [docs/architecture.md](docs/architecture.md)）：

- **关系名全局唯一**：Schema 中关系名是 Cypher 关系类型，同名不同端点会被拒，
  建模时用不同关系名表达（`investsIn` / `capitalInjectionInto`）
- **极小文档**（< 最小块阈值）静默合并为单块，无提示
- **非声明属性**：节点上未在本体 `properties` 中声明的属性在部分写入路径会丢失
- **工具响应语言**：目前为中文（i18n 在路线图中）

---

## 架构

```
┌─────────────────────────────┐
│  Claude Code / WorkBuddy    │
│  (平台 LLM = 抽取引擎)       │
│  读块 → 产出三元组            │◄── MCP 工具调用
└──────────┬──────────────────┘
           ▼
┌─────────────────────────────┐
│  neo4j-kg-mcp（无 LLM）      │
│  doc_loader · schema_mgr    │
│  三元组校验 · cypher 生成    │
│  graph_store · job_store    │
└──────────┬──────────────────┘
           ▼
         ┌──────┐
         │Neo4j │
         └──────┘
```

**核心设计决策**

| 决策 | 理由 |
|------|------|
| 不内置 LLM | 装好即用（只配 Neo4j）；抽取质量跟随平台模型；成本归现有订阅 |
| 分块对话循环 | 大文档不爆上下文；约 2000 字符一块保持抽取精准；逐块落盘可续传 |
| 拒绝而非静默过滤 | 被拒三元组把原因返回 Agent，可当场修正重交 —— 无静默的数据缺口 |
| `MERGE` 写入 | 幂等：续跑 / 重复提交分块绝不产生重复节点或边 |

---

## 开发

```bash
pytest tests/ -v        # 单元 + 模拟端到端
```

测试覆盖：Schema 校验、三元组校验（拒绝原因回流）、防注入 Cypher、任务持久化与续传。
另有针对真实 Neo4j 的端到端脚本，可走通完整 MCP 流程。

模块划分与关键设计决策的"为什么"见 [docs/architecture.md](docs/architecture.md)；
可运行的 MCP 客户端示例在 [examples/](examples/)。

---

## 许可证

[MIT](LICENSE)

---

<p align="center">
  <strong>如果这个项目对你有帮助，欢迎 ⭐ Star</strong><br/>
  <a href="https://github.com/happy-momo/neo4j-kg-mcp">GitHub 仓库</a>
</p>