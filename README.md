# neo4j-kg-mcp

<!-- mcp-name: io.github.happy-momo/neo4j-kg-mcp -->

<p align="right">English | <a href="README.zh-CN.md">简体中文</a></p>

**Neo4j Knowledge Graph MCP Server for AI Agents** — zero-LLM-config tool server that turns PDFs, Word, Excel and plain text into a Neo4j knowledge graph.

<p align="center">
  <strong>No internal LLM. No API keys. Your agent is the extraction engine.</strong><br/>
  A <a href="https://modelcontextprotocol.io">Model Context Protocol (MCP)</a> server that lets Claude Code, Cursor, WorkBuddy and any MCP-enabled agent<br/>
  extract entities &amp; relationships from documents and write them straight into <a href="https://neo4j.com">Neo4j</a> via idempotent <code>MERGE</code>.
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
  <img src="assets/demo.gif" alt="neo4j-kg-mcp — documents in, knowledge graph out (pixel 3D demo)" width="720">
  <br/>
  <sub>🖱️ <a href="https://happy-momo.github.io/neo4j-kg-mcp/">Interactive 3D demo</a> — drag to orbit</sub>
</p>

---

## Why this exists

Most MCP knowledge-graph servers embed private LLM calls and ask you to configure yet another API key.
**neo4j-kg-mcp** flips that: the host platform's LLM — Claude, GPT, Gemini, DeepSeek inside your agent —
performs entity-relationship extraction in a conversational chunk loop, while the server handles the
graph-write layer: document parsing, **ontology validation**, **parameterized Cypher generation**,
and auditable Neo4j writes.

It is the missing **graph construction** block for the MCP ecosystem:

- **Zero LLM configuration** — the server ships with no LLM dependency. Configure one Neo4j connection and you're done.
- **Schema-driven & interactive** — define your ontology in YAML, validate it conversationally with the agent, iterate until it passes.
- **Long-task friendly** — work proceeds chunk-by-chunk in the conversation, survives server restarts, and never duplicates nodes.

---

## Features

| Feature | Description |
|---------|-------------|
| 🔌 **MCP native** | 16 tools, 4 resources, 1 prompt; works over stdio (Claude Code, Cursor) or Streamable HTTP (WorkBuddy, Dify, n8n, custom agents) |
| 🤖 **Agent = engine** | No embedded LLM, no API keys — extraction quality follows your platform's model |
| 📚 **Multi-format documents** | PDF, DOCX/DOC, XLSX/XLS, TXT — single file, folder batch, or inline text |
| 📝 **Ontology (Schema) management** | 10 ready-to-use domain templates (org/HR, supply chain, academic, healthcare, e-commerce, finance, threat intel, bio-molecular, software architecture, film & TV) + custom YAML; `validate_schema` returns structured errors the agent can fix iteratively |
| 🧱 **Enforced constraints** | Entity types, relation types and endpoints are validated against your ontology before writing |
| 🔢 **Typed properties** | Optional `{name, type}` property declarations preserve strings, numbers, booleans, and lists |
| 🧹 **Triple de-duplication** | Repeated triples inside a submission are accepted once and reported separately |
| 🧭 **Entity canonicalization** | Each job resolves entity mentions into persistent canonical IDs and aliases |
| 📌 **Evidence-aware extraction** | Optional evidence quotes are checked against the submitted chunk and stored with source metadata |
| 🛡️ **Secure by design** | Parameterized Cypher (injection-safe), sanitized identifiers, read-only query whitelist with LIMIT clamping, optional Bearer auth + ingest path sandbox for HTTP |
| ⏸️ **Resumable** | Progress persists to disk per job; resume after a crash or server restart |
| 🔗 **Chunk overlap** | Optional overlap window (default 200 chars) keeps cross-chunk coreferences and boundary facts intact |
| ♻️ **Idempotent writes** | `MERGE` semantics — resuming or re-submitting a chunk never creates duplicate nodes |

---

## Quick demo

Tell your agent one sentence:

```
Ingest docs/design.pdf using the "software architecture" template, then show graph stats
```

The agent completes the loop in conversation:

```
 1. start_extraction(document={...}, schema={"template": "software-architecture"})
      ← {job_id, total_chunks, chunk_text, instructions}
 2. Agent reads chunk_text, produces triples → submit_triples
      ← {accepted, rejected:[{triple, reason}], next_chunk}   ← next chunk rides on the submit response
 3. …loop until chunks_remaining is 0…
 4. get_graph_stats to verify scale; query_graph to inspect in Neo4j
```

You can interrupt at any block and redirect the agent ("normalize company names"), effective from the next chunk.

**Fastest path**: don't want to write a schema? Pass `schema={"template": "<name>"}` to
use a built-in template directly (10 domains available via `list_schema_templates`),
skipping the draft-and-validate step.

The `document` parameter takes three forms:

```json
{"type": "path",   "path": "/docs/report.pdf", "name": "report.pdf"}
{"type": "text",   "content": "inline text…",   "name": "note.txt"}
{"type": "folder", "path": "/docs/batch/",      "name": "docs"}
```

---

## Install & configure

### Prerequisites

- Python 3.10+
- A running Neo4j 5.x instance

### 1. Install

Published on [PyPI](https://pypi.org/project/neo4j-kg-mcp/) — no need to clone:

```bash
# Use directly in Claude Code / Cursor (recommended, nothing to install)
uvx neo4j-kg-mcp

# Or install into your environment (includes console script)
pip install neo4j-kg-mcp
neo4j-kg-mcp   # equivalent to python -m kg_mcp.server
```

For development from source:

```bash
git clone https://github.com/happy-momo/neo4j-kg-mcp
cd neo4j-kg-mcp
pip install -e .
```

### 2. Claude Code / Cursor (stdio)

Add this to your `.mcp.json` (uvx version, recommended):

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

Or the pip-installed module form:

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

No `NEO4J_*` env vars? Still fine — call `configure_neo4j` in the conversation and pass credentials there.

### 3. Docker (recommended for servers & platform integrations)

The release pipeline publishes multi-arch images to GHCR:

```bash
# One-liner: start server (HTTP mode) + Neo4j
docker run -d --name neo4j-kg -p 7687:7687 \
  -e NEO4J_AUTH=neo4j/your-password neo4j:5

docker run -d --name neo4j-kg-mcp -p 8765:8765 \
  -e NEO4J_URI=bolt://host.docker.internal:7687 \
  -e NEO4J_USER=neo4j \
  -e NEO4J_PASSWORD=your-password \
  -e MCP_AUTH_TOKEN=your-secret-token \
  ghcr.io/happy-momo/neo4j-kg-mcp:latest
```

Point your platform at `http://<host>:8765/mcp` with header
`Authorization: Bearer your-secret-token`. A complete neo4j + server stack
(with volume mounts for ingest documents) is in
[`examples/docker-compose.yml`](examples/docker-compose.yml).

### 4. WorkBuddy / Dify / n8n (Streamable HTTP)

> **加固建议**：HTTP 模式会向网络暴露 MCP 接口。生产环境务必设置 `MCP_AUTH_TOKEN`
> 启用 Bearer 鉴权（未设置时 HTTP 不鉴权，仅适合隔离的本机/可信内网）。监听地址默认
> 仅绑 `127.0.0.1`，只有显式 `--host 0.0.0.0` 才对外。

```bash
# 本地（仅本机可访问）
python -m kg_mcp.server --http

# 对外暴露（务必先设好 MCP_AUTH_TOKEN）
export MCP_AUTH_TOKEN=your-secret-token
python -m kg_mcp.server --http --host 0.0.0.0 --port 8765
```

Point your platform at: `http://<host>:8765/mcp`, and set the connection's
**Authorization** header to `Bearer <MCP_AUTH_TOKEN>` (Dify / n8n / WorkBuddy
HTTP integrations all support custom headers).

`start_extraction` 的 `type=path` 默认可读取服务器上**任意受支持路径**。设置
`MCP_INGEST_ROOT` 后，仅允许读取该根目录下的文件（推荐用于 HTTP 部署）：

```bash
export MCP_INGEST_ROOT=/var/lib/neo4j-kg/ingest
```

### Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `NEO4J_URI` | `bolt://localhost:7687` | Neo4j Bolt address |
| `NEO4J_USER` | `neo4j` | Username |
| `NEO4J_PASSWORD` | — | Password (optional if calling `configure_neo4j`) |
| `MCP_AUTH_TOKEN` | — | **HTTP only.** If set, Streamable HTTP requests must send `Authorization: Bearer <token>`, else 401. stdio unaffected |
| `MCP_INGEST_ROOT` | — | If set, `start_extraction` path/folder inputs are restricted to files under this root (path sandbox) |

Job progress lives in `.data/jobs/<job_id>/`; delete the folder to reset.

### Listed on the MCP Registry

This server is published to the official
[MCP Registry](https://registry.modelcontextprotocol.io) as
`io.github.happy-momo/neo4j-kg-mcp` — registry-aware clients can discover and
install it directly. Metadata lives in [`server.json`](server.json); releases
(`v*` tags) publish new versions automatically via GitHub Actions (GitHub OIDC,
no stored credentials). To list it manually: install `mcp-publisher`,
run `mcp-publisher login github`, then `mcp-publisher publish`.

### Try online before installing

Browse this server on [Glama](https://glama.ai/mcp/servers/happy-momo/neo4j-kg-mcp)
to see its tools and quality score, and test it live with
[MCP Inspector](https://glama.ai/mcp/inspector) — no installation needed.

---

## Tools (16)

| Tool | Purpose |
|------|---------|
| `configure_neo4j` | Set & test the Neo4j connection |
| `list_schema_templates` | List built-in ontology templates (summaries; full YAML via `get_schema_template`). Ships with 10 domain templates: 人员组织关系 / 产品供应链 / 学术论文引用 / 医疗健康知识 / 电商零售 / 金融投资 / 网络安全威胁情报 / 生物分子通路 / 软件系统架构 / 影视作品 |
| `get_schema_template` | Fetch a built-in template's full YAML by name |
| `validate_schema` | Validate ontology YAML; return structured errors for agent iteration |
| `start_extraction` | Parse the document, chunk it, return chunk 0 + instructions |
| `submit_triples` | Validate & write a chunk's triples; return the next chunk + disambiguation candidates |
| `submit_triples_batch` | Submit up to 10 chunks in one round-trip; per-submission failure isolation, single job lock |
| `resubmit_triples` | Re-submit rejected/fixed triples; revalidates & writes without moving chunk progress |
| `confirm_entities` | Adjudicate a suspect entity as genuinely distinct (stops it from resurfacing) |
| `merge_entities` | Adjudicate a suspect as a duplicate: deterministically merge source into target |
| `get_job_status` | Query job progress (incl. pending disambiguation count) |
| `list_jobs` | List all jobs (recover a lost job_id, browse history) |
| `delete_job` | Delete a job's progress files (graph data untouched; disabled under HTTP auth) |
| `resume_extraction` | Resume a job from its first unfinished chunk |
| `query_graph` | Read-only Cypher query (whitelist: MATCH/OPTIONAL/WITH/RETURN/UNWIND/SHOW + db.* system calls, LIMIT clamped) |
| `get_graph_stats` | Graph statistics by label/relationship type — no Cypher needed |

### MCP Resources & Prompts

Beyond tools, the server exposes native MCP resources and a prompt template:

- `kg://jobs` / `kg://jobs/{job_id}` — job summaries (JSON); host platforms can render job lists natively
- `kg://schema-templates` / `kg://schema-templates/{name}` — schema templates (summary JSON / full YAML)
- Prompt `kg_extraction_prompt(schema_yaml, focus)` — a customizable extraction instruction template

### Evaluation benchmark

`tests/golden/` ships a fixed document + golden triples with a P/R/F1 evaluator
(`tests/eval_harness.py`, zero LLM dependency). CI guarantees the server pipeline
preserves every golden triple (F1 = 1.0 — no chunking cuts, no false rejections,
no dedup losses). Run your own agent against the same document and compare:

```bash
python tests/eval_harness.py --golden tests/golden/golden_triples.json --pred pred.json
```

Share your scores (model + schema noted) in Discussions — this makes extraction
quality comparable across platforms and models.

### Sample schema (ontology) YAML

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

### Canonical entities and evidence

For stronger cross-chunk consistency, `submit_triples` can include canonical entity
and evidence fields:

```json
{
  "head": "张三",
  "head_type": "Person",
  "head_canonical_id": "person:zhang-san",
  "relation": "worksAt",
  "tail": "ACME",
  "tail_type": "Company",
  "tail_canonical_id": "company:acme",
  "head_properties": {},
  "tail_properties": {},
  "evidence_quote": "张三在 ACME 工作",
  "evidence_start": 120,
  "evidence_end": 129,
  "confidence": 0.95,
  "statement_type": "explicit"
}
```

Canonical IDs and aliases are persisted per extraction job. The server also records
the document hash, chunk index, evidence quote and offsets on Neo4j relationship
properties. A quote that is not present in the submitted chunk is rejected as
`semantic_rejected`.

**Triples without evidence are stored as `statement_type=unverified` with
`confidence=0`** — still written to the graph (no silent data loss), but queryable
as a separate layer. Provenance-aware consumers can filter:

```cypher
// verified facts only
MATCH ()-[r]->() WHERE r.statement_type = 'explicit' RETURN r
// everything, unverified flagged
MATCH ()-[r]->() RETURN r.statement_type, count(*)
```

### Entity disambiguation loop

Entity resolution combines three layers: string normalization (whitespace/case),
similarity pre-check, and agent adjudication. When a submitted mention is *similar
but not identical* to a known entity of the same type (substring containment or
string similarity ≥ 0.72), the server does **not** silently create a second node —
it creates the new entity as `suspect_duplicate`, snapshots the candidates, and
returns them in the response under `disambiguation_candidates`:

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

The agent (or user) then adjudicates with the semantic call: `merge_entities` to
fold the suspect into an existing entity (deterministic single-transaction merge in
Neo4j — relationships migrated, properties merged non-destructively, source node
deleted, aliases unified in the job registry, and the source's primary name folded
into the target's `aliases` node property), or `confirm_entities` to declare the
suspect genuinely distinct. Per-chunk `known_entities` payloads are relevance-pruned
(substring hits → similar names → recency fill, capped at 40) instead of returning
the full registry, keeping the context stable on long documents. Alias mentions on
later chunks sync into node properties; canonical reuse never overwrites the node's
primary name (`coalesce`) — the first mention wins.

**Embedding channel (optional)**: string similarity can't catch cross-language or
transliterated duplicates (腾讯/Tencent, 谷歌/Google). Optionally attach
`head_mention_embedding` / `tail_mention_embedding` to submitted triples — vectors
are produced by the host agent's own embedding capability; the server stays
model-free and only computes deterministic cosine similarity: cos ≥ 0.92 reuses the
existing entity directly (alias absorbed, no adjudication round-trip); 0.80–0.92
feeds the suspect flow for adjudication. `known_entities` responses carry existing
entities' embedding vectors so later chunks can compare in the same vector space.
Omitting the field keeps behavior identical to the string-only channel.

### Extraction density expectations

Graph density is determined by the **host agent's model** (the server ships no LLM). Reasonable expectations:

- 5–15 triples per ~2000-char chunk is a normal range; if you see less, the model is being
  conservative — give clearer instructions in conversation ("every hyperparameter, script and
  API endpoint goes into the graph")
- Tutorial/code-heavy documents have lower extractable density than narrative documents
  (line-by-line code content typically yields no triples under a tutorial ontology) — a finer
  ontology (scripts, config keys, API endpoints as entity types) raises density significantly
- You get out what you submit: `get_graph_stats` verifies scale in one call;
  `tests/eval_harness.py` scores your agent's P/R/F1 against the golden document

## Known limitations

Current boundaries, stated honestly (rationale in [docs/architecture.md](docs/architecture.md)):

- **Relationship names are globally unique**: a schema relationship name is a Cypher
  relationship type; same name with different endpoints is rejected — use distinct names
  (`investsIn` / `capitalInjectionInto`)
- **Tiny documents** (below the min-chunk threshold) are silently merged into a single chunk
- **Undeclared properties**: node properties not declared in the ontology's `properties`
  are lost on some write paths
- **Tool response language**: currently Chinese (i18n on the roadmap)

---

## Architecture

```
┌─────────────────────────────┐
│  Claude Code / WorkBuddy    │
│  (platform LLM = engine)    │
│  read chunk → triples       │◄── MCP tool calls
└──────────┬──────────────────┘
           ▼
┌─────────────────────────────┐
│  neo4j-kg-mcp (no LLM)      │
│  doc_loader · schema_mgr    │
│  triple validation · cypher │
│  graph_store · job_store    │
└──────────┬──────────────────┘
           ▼
         ┌──────┐
         │Neo4j │
         └──────┘
```

**Design decisions**

| Decision | Rationale |
|----------|-----------|
| No embedded LLM | Install-and-run (configure Neo4j only); quality follows your platform's model; cost stays on your existing subscription |
| Chunked conversational loop | No context overflow on big docs; ~2000-char chunks keep extraction precise; per-chunk persistence enables resume |
| Reject + explain, not silent filter | Rejected triples return their reason to the agent so it can fix and resubmit — no invisible data loss |
| `MERGE` writes | Idempotent: resume / re-submit never duplicates nodes or edges |

---

## Development

```bash
pytest tests/ -v        # unit + simulated end-to-end
```

Unit tests cover schema validation, triple validation (rejection reasons), injection-safe Cypher,
job persistence and resume. An end-to-end script exercises the full MCP flow against a real Neo4j.

For module layout and the "why" behind key design decisions, see
[docs/architecture.md](docs/architecture.md). Runnable MCP client example in
[examples/](examples/).

---

## License

[MIT](LICENSE)

---

<p align="center">
  <strong>If this helps you, give it a ⭐</strong><br/>
  <a href="https://github.com/happy-momo/neo4j-kg-mcp">GitHub Repository</a>
</p>