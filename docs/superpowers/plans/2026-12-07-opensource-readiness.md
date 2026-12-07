# 开源发布准备 + MCP 生态增强 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 补齐开源发布门禁（测试入库、CI、README、社区文件、版本管理、发布流水线），并新增 MCP Resources/Prompts 与模板工具、任务级并发锁。

**Architecture:** 代码改动集中在 `kg_mcp/server.py`（新工具/资源/prompt）、`kg_mcp/extraction_store.py`（文件锁）、`.github/`（CI + 发布流水线）。发布类改动（README/CHANGELOG/pyproject/workflows）不触碰核心逻辑。先做测试基础设施（gitignore/e2e 环境变量化），再做代码（TDD），最后做文档与发布。

**Tech Stack:** Python 3.10+, FastMCP (mcp>=1.2.0, `@mcp.resource`/`@mcp.prompt` 装饰器), filelock（新增依赖，跨平台任务锁）, GitHub Actions（ruff + pytest + neo4j service container e2e + GHCR）。

## Global Constraints

- `.gitignore` 中 `tests/` 必须移除；测试代码一律入库；`scripts/` 保持忽略（本地草稿脚本）
- e2e 凭据只从环境变量读：`NEO4J_TEST_URI` / `NEO4J_TEST_USER` / `NEO4J_TEST_PASSWORD`；未设置时 e2e 自动跳过，绝不硬编码任何真实凭据
- 新增依赖仅允许 `filelock>=3.12`（保持零 LLM、轻依赖立场）
- 工具总数将从 11 → 12（新增 `get_schema_template`）；README 中英文的数字必须同步
- MCP 资源 URI 约定：`kg://jobs`、`kg://jobs/{job_id}`、`kg://schema-templates`、`kg://schema-templates/{name}`
- 版本单一来源：`kg_mcp/__init__.py` 的 `__version__`；pyproject 动态引用，当前保持 `0.1.0`
- 不实现资源订阅（subscriptions）——YAGNI，list/read 已满足需求
- 所有仓库 URL 使用 `https://github.com/happy-momo/neo4j-kg-mcp`
- 前置动作：先把 `feat/entity-disambiguation-loop`（11 commits，37/37 e2e 已验证）合回 `main`，再从 `main` 切新分支 `feat/opensource-readiness`

---

### Task 0: 合并遗留分支并建立工作分支

**Files:** 无代码改动（git 操作）

**Interfaces:**
- Produces: `main` 包含消歧闭环全部工作；新分支 `feat/opensource-readiness` 作为本计划的工作分支

- [ ] **Step 1: 合并 feat/entity-disambiguation-loop 到 main**

```bash
git checkout main && git merge --no-ff feat/entity-disambiguation-loop -m "merge: entity disambiguation closed loop (37/37 e2e verified)"
git push origin main
```

- [ ] **Step 2: 创建并切换到新分支**

```bash
git checkout -b feat/opensource-readiness
```

---

### Task 1: tests 入库 + e2e 凭据环境变量化

**Files:**
- Modify: `.gitignore`
- Modify: `tests/e2e_real_neo4j.py:20-24`（凭据区）
- Create: `tests/test_e2e_real_neo4j.py`（pytest 包装，无凭据自动跳过）
- Commit: 现有全部 `tests/*.py`（首次入库）

**Interfaces:**
- Consumes: 现有 e2e 脚本（线性脚本，`check()` 计数，exit code 反映成败）
- Produces: `NEO4J_TEST_URI`/`NEO4J_TEST_USER`/`NEO4J_TEST_PASSWORD` 三个环境变量约定（Task 2 CI 与 Task 11 回归依赖）；`tests/` 进入版本控制

- [ ] **Step 1: 修改 .gitignore——移除 tests/，scripts/ 注释改为"本地草稿"**

```gitignore
# Python
__pycache__/
*.pyc
*.pyo
.pytest_cache/
*.egg-info/
.venv/
venv/

# 运行时数据（Job 进度持久化，含用户文档内容，不入库）
.data/
*.log

# 本地草稿脚本（不入库；测试已入库到 tests/）
scripts/
```

- [ ] **Step 2: 修改 e2e 脚本凭据区（tests/e2e_real_neo4j.py:20-24）**

原：
```python
# ---- 真实 Neo4j 目标 ----
URI = "bolt://localhost:17687"
USER = "neo4j"
PASSWORD = "kgmcp-test-pass"
```

改为：
```python
# ---- 真实 Neo4j 目标（仅从环境变量读取，不硬编码任何凭据）----
URI = os.environ.get("NEO4J_TEST_URI", "bolt://localhost:7687")
USER = os.environ.get("NEO4J_TEST_USER", "neo4j")
PASSWORD = os.environ.get("NEO4J_TEST_PASSWORD", "")

if not PASSWORD:
    print("SKIP: 未设置 NEO4J_TEST_URI/NEO4J_TEST_USER/NEO4J_TEST_PASSWORD，跳过真实 Neo4j e2e")
    sys.exit(0)
```

- [ ] **Step 3: 验证无凭据时 e2e 自动跳过**

Run: `python tests/e2e_real_neo4j.py`
Expected: 输出 `SKIP: ...`，exit code 0

- [ ] **Step 4: 创建 pytest 包装 tests/test_e2e_real_neo4j.py**

```python
"""真实 Neo4j e2e 的 pytest 包装。

设置 NEO4J_TEST_URI / NEO4J_TEST_USER / NEO4J_TEST_PASSWORD 指向一个可写的
Neo4j 5.x 实例后自动启用；未设置时整体 skip（CI 的 e2e job 会设置这些变量）。
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent / "e2e_real_neo4j.py"
REQUIRED_ENV = ("NEO4J_TEST_URI", "NEO4J_TEST_USER", "NEO4J_TEST_PASSWORD")

pytestmark = pytest.mark.skipif(
    not all(os.environ.get(v) for v in REQUIRED_ENV),
    reason="需要 NEO4J_TEST_URI/NEO4J_TEST_USER/NEO4J_TEST_PASSWORD 指向真实 Neo4j",
)


def test_full_flow_against_real_neo4j():
    result = subprocess.run(
        [sys.executable, str(SCRIPT)],
        capture_output=True, text=True, timeout=900,
    )
    detail = (result.stdout or "")[-3000:] + (result.stderr or "")[-2000:]
    assert result.returncode == 0, f"e2e 退出码 {result.returncode}:\n{detail}"
    assert "[FAIL]" not in result.stdout, detail
```

- [ ] **Step 5: 验证 pytest 全绿且 e2e 包装被跳过**

Run: `pytest tests/ -v`
Expected: 现有 58 个测试全部 PASS；`test_e2e_real_neo4j.py::test_full_flow_against_real_neo4j` 显示 SKIPPED（无凭据）

- [ ] **Step 6: 首次提交测试与配置**

```bash
git add .gitignore tests/ && git commit -m "chore: commit test suite; e2e credentials via env vars (NEO4J_TEST_*)"
```

---

### Task 2: ruff 配置 + GitHub Actions CI

**Files:**
- Modify: `pyproject.toml`（追加 `[tool.ruff]` 配置）
- Create: `.github/workflows/ci.yml`

**Interfaces:**
- Consumes: Task 1 的 `NEO4J_TEST_*` 约定
- Produces: CI 三 job（lint / test / e2e）；Task 10 发布工作流复用同一仓库布局

- [ ] **Step 1: 在 pyproject.toml 末尾追加 ruff 配置**

```toml
[tool.ruff]
line-length = 120
target-version = "py310"

[tool.ruff.lint]
select = ["E", "F", "I", "W"]
```

- [ ] **Step 2: 安装并运行 ruff，清零存量违规**

Run: `pip install ruff && ruff check kg_mcp tests`
Expected: 若有违规，逐条修复（未使用导入删除、导入排序 `ruff check --fix`、超长行换行），直至 `ruff check kg_mcp tests` 退出码 0、无输出。修复内容以实际输出为准，逐条确认不改变行为后提交。

- [ ] **Step 3: 创建 .github/workflows/ci.yml**

```yaml
name: CI

on:
  push:
    branches: [main]
  pull_request:

jobs:
  lint:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.10"
      - run: pip install ruff
      - run: ruff check kg_mcp tests

  test:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        python-version: ["3.10", "3.12"]
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: ${{ matrix.python-version }}
      - run: pip install -r requirements.txt
      - run: pytest tests/ -v

  e2e:
    runs-on: ubuntu-latest
    services:
      neo4j:
        image: neo4j:5
        env:
          NEO4J_AUTH: neo4j/ci-test-password
        ports:
          - 7687:7687
        options: >-
          --health-cmd "cypher-shell -u neo4j -p ci-test-password 'RETURN 1'"
          --health-interval 10s
          --health-timeout 10s
          --health-retries 20
    env:
      NEO4J_TEST_URI: bolt://localhost:7687
      NEO4J_TEST_USER: neo4j
      NEO4J_TEST_PASSWORD: ci-test-password
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.10"
      - run: pip install -r requirements.txt
      - run: python tests/e2e_real_neo4j.py
```

- [ ] **Step 4: 校验 workflow YAML 可解析**

Run: `python -c "import yaml; yaml.safe_load(open('.github/workflows/ci.yml'))"`
Expected: 无异常

- [ ] **Step 5: 本地复跑全量单测确认无回归**

Run: `pytest tests/ -v`
Expected: 全部 PASS（e2e 包装 SKIPPED）

- [ ] **Step 6: 提交**

```bash
git add pyproject.toml .github/workflows/ci.yml kg_mcp tests && git commit -m "ci: ruff lint + pytest matrix + real-Neo4j e2e via service container"
```

---

### Task 3: 任务级文件锁（HTTP 并发写保护）

**Files:**
- Modify: `kg_mcp/extraction_store.py`（ExtractionStore 增加 `job_lock()`）
- Modify: `kg_mcp/server.py`（submit/resubmit/merge/confirm 工具体包锁）
- Modify: `requirements.txt`（+filelock）、`pyproject.toml` dependencies（+filelock）
- Test: `tests/test_job_lock.py`

**Interfaces:**
- Consumes: `ExtractionStore.data_dir`（锁文件放 `<data_dir>/<job_id>.lock`）
- Produces: `ExtractionStore.job_lock(job_id: str) -> FileLock`（timeout=30s）；server 四个写工具在同一 job 上互斥

- [ ] **Step 1: 写失败测试 tests/test_job_lock.py**

```python
"""任务级文件锁：同 job 并发提交互斥（HTTP 多客户端场景）"""
import json
import sys
import threading
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).parent.parent))

from filelock import FileLock

from kg_mcp import server
from kg_mcp.extraction_store import ExtractionStore
from kg_mcp.schema_manager import parse_and_validate_schema

SCHEMA_YAML = """
entities:
  - name: Person
    properties: [name]
  - name: Organization
    properties: [name]
relationships:
  - {head: Person, relation: worksAt, tail: Organization}
"""


def _setup(tmp_path, monkeypatch):
    fake_store = MagicMock()
    fake_store.is_configured.return_value = True
    fake_store.write_triples.return_value = (1, [])
    monkeypatch.setattr(server, "graph_store", fake_store)
    store = ExtractionStore(data_dir=tmp_path / ".data" / "jobs")
    monkeypatch.setattr(server, "extraction_store", store)
    schema = parse_and_validate_schema(SCHEMA_YAML)
    chunks = [f"员工{i}在公司{i % 2}任职。" for i in range(8)]
    job = store.create_job("doc", schema, chunks, 2000, "doc:x", "a" * 64)
    return store, job


class TestJobLock:
    def test_job_lock_returns_filelock_at_expected_path(self, tmp_path):
        store = ExtractionStore(data_dir=tmp_path / "jobs")
        lock = store.job_lock("j-abc123")
        assert isinstance(lock, FileLock)
        assert str(tmp_path / "jobs" / "j-abc123.lock") == str(lock.lock_file)

    def test_lock_is_reentrant_same_process(self, tmp_path):
        store = ExtractionStore(data_dir=tmp_path / "jobs")
        with store.job_lock("j-x"):
            with store.job_lock("j-x"):  # 同进程重入不死锁
                pass

    def test_concurrent_submits_are_mutually_exclusive(self, tmp_path, monkeypatch):
        """两个线程并发提交不同块：全部成功，计数无丢失（无锁时 read-modify-write 会互相覆盖）"""
        store, job = _setup(tmp_path, monkeypatch)
        results = []

        def worker(i):
            resp = json.loads(server.submit_triples(
                job.job_id, i,
                [{"head": f"员工{i}", "head_type": "Person",
                  "relation": "worksAt", "tail": f"公司{i % 2}", "tail_type": "Organization"}]))
            results.append(resp)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        reloaded = store.load_job(job.job_id)
        assert len(reloaded.completed) == 8, f"应有 8 块完成，实际 {len(reloaded.completed)}"
        assert reloaded.total_triples == 8, \
            f"并发覆盖导致计数丢失: {reloaded.total_triples}"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `pytest tests/test_job_lock.py -v`
Expected: FAIL — `AttributeError: 'ExtractionStore' object has no attribute 'job_lock'`

- [ ] **Step 3: 安装 filelock 并加入依赖**

```bash
pip install filelock
```

requirements.txt 追加：
```
filelock>=3.12         # 任务级文件锁（HTTP 多客户端并发写保护）
```

pyproject.toml dependencies 列表追加 `"filelock>=3.12",`。

- [ ] **Step 4: extraction_store.py 实现 job_lock**

imports 区加 `from filelock import FileLock`；`ExtractionStore` 类内（`_job_path` 之后）加：

```python
    def _lock_path(self, job_id: str) -> Path:
        return self.data_dir / f"{job_id}.lock"

    def job_lock(self, job_id: str) -> FileLock:
        """任务级文件锁：同一 job 的读-改-写序列互斥（跨进程/线程，30s 超时）"""
        return FileLock(str(self._lock_path(job_id)), timeout=30)
```

- [ ] **Step 5: 运行测试确认 job_lock 两测试通过、并发测试仍失败**

Run: `pytest tests/test_job_lock.py -v`
Expected: 前 2 个 PASS；`test_concurrent_submits_are_mutually_exclusive` 可能仍 FAIL（total_triples < 8，竞态）

- [ ] **Step 6: server.py 四个写工具包锁**

submit_triples（`server.py:363-532`）体改为：校验参数存在性后，`load_job` 及其后全部逻辑移入锁内。模式：

```python
    job = extraction_store.load_job(job_id)
    if job is None:
        return f"任务不存在: {job_id}"

    with extraction_store.job_lock(job_id):
        # 重新加载（锁等待期间另一客户端可能已推进）后执行原有全部逻辑
        job = extraction_store.load_job(job_id)
        if job is None:
            return f"任务不存在: {job_id}"
        ...原有逻辑...
```

注意：`submit_triples` 原有 `chunk_index in job.completed` 幂等分支、越界检查、校验循环、写库、`mark_chunk_done`、响应组装**全部保持原样**，只是整体缩进进 `with` 块；入锁后必须**重新 `load_job`**（拿到最新状态）。`resubmit_triples`、`merge_entities`、`confirm_entities` 同样处理（这三者的 `load_job`/`None` 检查移入锁内）。`get_job_status`/`resume_extraction` 只读，不加锁。

- [ ] **Step 7: 运行并发测试确认通过**

Run: `pytest tests/test_job_lock.py -v`
Expected: 3 个全部 PASS

- [ ] **Step 8: 全量回归**

Run: `pytest tests/ -v`
Expected: 全部 PASS/SKIPPED，无既有测试回归

- [ ] **Step 9: 提交**

```bash
git add kg_mcp/extraction_store.py kg_mcp/server.py requirements.txt pyproject.toml tests/test_job_lock.py && git commit -m "feat: per-job file lock for concurrent HTTP writes"
```

---

### Task 4: list_schema_templates 摘要化 + get_schema_template 工具

**Files:**
- Modify: `kg_mcp/server.py:281-287`（list_schema_templates）+ 新增 get_schema_template
- Modify: `kg_mcp/server.py:1-20` 模块 docstring（11→12 工具）
- Test: `tests/test_schema_template_tools.py`

**Interfaces:**
- Consumes: `SCHEMA_TEMPLATES`、`get_template_yaml`（schema_manager 已有，签名不变）
- Produces: `get_schema_template(name: str) -> str` MCP 工具；`list_schema_templates` 返回 `{"templates": [...], "hint": ...}` JSON（不再内嵌全量 YAML）

- [ ] **Step 1: 写失败测试 tests/test_schema_template_tools.py**

```python
"""模板工具 token 经济性：列表只给摘要，全文按需获取"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp import server
from kg_mcp.schema_manager import SCHEMA_TEMPLATES


class TestListSchemaTemplates:
    def test_returns_json_summary_without_full_yaml(self):
        resp = json.loads(server.list_schema_templates())
        names = [t["name"] for t in resp["templates"]]
        assert names == list(SCHEMA_TEMPLATES.keys())
        assert "hint" in resp and "get_schema_template" in resp["hint"]
        # 摘要中不携带任何 YAML 代码块
        assert "```" not in json.dumps(resp, ensure_ascii=False)
        for t in resp["templates"]:
            assert isinstance(t["entity_types"], int) and t["entity_types"] > 0
            assert isinstance(t["relationships"], int) and t["relationships"] > 0
            assert t["description"]

    def test_summary_smaller_than_full_yaml(self):
        summary_len = len(server.list_schema_templates())
        full_len = sum(len(t["yaml"]) for t in SCHEMA_TEMPLATES.values())
        assert summary_len < full_len


class TestGetSchemaTemplate:
    def test_returns_parseable_yaml_for_known_name(self):
        import yaml
        text = server.get_schema_template("人员组织关系")
        data = yaml.safe_load(text)
        assert "entities" in data and "relationships" in data

    def test_unknown_name_lists_available(self):
        out = server.get_schema_template("不存在的模板")
        assert "未知模板" in out
        for name in SCHEMA_TEMPLATES:
            assert name in out
```

- [ ] **Step 2: 运行测试确认失败**

Run: `pytest tests/test_schema_template_tools.py -v`
Expected: FAIL — `list_schema_templates` 现返回含 ```yaml 的拼接文本，JSON 解析抛 `json.JSONDecodeError`；`get_schema_template` 不存在

- [ ] **Step 3: 实现（server.py 替换 list_schema_templates，新增 get_schema_template）**

```python
@mcp.tool()
def list_schema_templates() -> str:
    """列出内置 Schema 模板摘要（名称/适用场景/实体与关系数量）。

    完整 YAML 用 get_schema_template(name) 按需获取。
    """
    import json
    import yaml as _yaml

    out = []
    for name, tpl in SCHEMA_TEMPLATES.items():
        data = _yaml.safe_load(tpl["yaml"]) or {}
        out.append({
            "name": name,
            "description": tpl["description"],
            "entity_types": len(data.get("entities", [])),
            "relationships": len(data.get("relationships", [])),
        })
    return json.dumps({
        "templates": out,
        "hint": "调用 get_schema_template(name) 获取完整 YAML",
    }, ensure_ascii=False)


@mcp.tool()
def get_schema_template(name: str) -> str:
    """获取指定内置 Schema 模板的完整 YAML（先经 validate_schema 校验后用于 start_extraction）。

    Args:
        name: list_schema_templates 返回的模板名
    """
    yaml_text = get_template_yaml(name)
    if yaml_text is None:
        return f"未知模板: {name!r}。可用模板: {list(SCHEMA_TEMPLATES.keys())}"
    return yaml_text
```

同时模块 docstring 工具清单里补一行 `- get_schema_template   按名获取内置模板完整 YAML`，并把头部说明改为 12 个 tools。

- [ ] **Step 4: 运行测试确认通过**

Run: `pytest tests/test_schema_template_tools.py -v`
Expected: 4 个全部 PASS

- [ ] **Step 5: 全量回归 + 提交**

Run: `pytest tests/ -v` → 全部 PASS/SKIPPED

```bash
git add kg_mcp/server.py tests/test_schema_template_tools.py && git commit -m "feat: template list summary + get_schema_template tool (token economy)"
```

---

### Task 5: MCP Resources（jobs 与 schema 模板）

**Files:**
- Modify: `kg_mcp/server.py`（新增 4 个 `@mcp.resource`；docstring 补充说明）
- Test: `tests/test_mcp_resources.py`

**Interfaces:**
- Consumes: `extraction_store.list_jobs()`、`extraction_store.load_job(job_id)`、`SCHEMA_TEMPLATES`、`get_template_yaml(name)`
- Produces: 资源 URI `kg://jobs`（全部任务摘要 JSON）、`kg://jobs/{job_id}`（单任务摘要 JSON）、`kg://schema-templates`（模板摘要 JSON）、`kg://schema-templates/{name}`（完整 YAML, text/yaml）

- [ ] **Step 1: 写失败测试 tests/test_mcp_resources.py**

```python
"""MCP Resources：任务与模板可通过 resources/list + read 读取"""
import sys
from pathlib import Path
from unittest.mock import MagicMock

import anyio

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp import server
from kg_mcp.extraction_store import ExtractionStore
from kg_mcp.schema_manager import parse_and_validate_schema

SCHEMA_YAML = """
entities:
  - name: Person
    properties: [name]
relationships: []
"""


def _setup(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "graph_store", MagicMock())
    store = ExtractionStore(data_dir=tmp_path / "jobs")
    monkeypatch.setattr(server, "extraction_store", store)
    schema = parse_and_validate_schema(SCHEMA_YAML)
    job = store.create_job("doc", schema, ["张三。"], 2000, "doc:x", "a" * 64)
    return store, job


def _run(coro_fn):
    return anyio.run(coro_fn)


class TestJobResources:
    def test_jobs_listed_and_readable(self, tmp_path, monkeypatch):
        store, job = _setup(tmp_path, monkeypatch)

        uris = [str(r.uri) for r in _run(server.mcp.list_resources)]
        assert "kg://jobs" in uris

        result = _run(lambda: server.mcp.read_resource("kg://jobs"))
        text = result[0].text
        assert job.job_id in text

    def test_single_job_resource(self, tmp_path, monkeypatch):
        store, job = _setup(tmp_path, monkeypatch)

        result = _run(lambda: server.mcp.read_resource(f"kg://jobs/{job.job_id}"))
        text = result[0].text
        assert job.job_id in text and '"state"' in text

    def test_unknown_job_resource_reports_error(self, tmp_path, monkeypatch):
        _setup(tmp_path, monkeypatch)
        result = _run(lambda: server.mcp.read_resource("kg://jobs/j-nonexistent"))
        assert "任务不存在" in result[0].text


class TestTemplateResources:
    def test_templates_listed(self):
        result = _run(lambda: server.mcp.read_resource("kg://schema-templates"))
        assert "人员组织关系" in result[0].text

    def test_template_yaml_readable(self):
        result = _run(lambda: server.mcp.read_resource("kg://schema-templates/人员组织关系"))
        assert "entities:" in result[0].text
```

- [ ] **Step 2: 运行测试确认失败**

Run: `pytest tests/test_mcp_resources.py -v`
Expected: FAIL — `read_resource` 报未知 URI（资源未注册）

- [ ] **Step 3: 实现——server.py 在 query_graph 之后新增资源区**

```python
# ==================== 6. MCP Resources ====================

@mcp.resource("kg://jobs", mime_type="application/json")
def jobs_resource() -> str:
    """全部抽取任务的摘要列表（JSON）"""
    import json
    return json.dumps(extraction_store.list_jobs(), ensure_ascii=False)


@mcp.resource("kg://jobs/{job_id}", mime_type="application/json")
def job_resource(job_id: str) -> str:
    """单个抽取任务的进度摘要（JSON）"""
    import json
    job = extraction_store.load_job(job_id)
    if job is None:
        return json.dumps({"error": f"任务不存在: {job_id}"}, ensure_ascii=False)
    return json.dumps(job.summary(), ensure_ascii=False)


@mcp.resource("kg://schema-templates", mime_type="application/json")
def schema_templates_resource() -> str:
    """内置 Schema 模板摘要列表（JSON），全文见 kg://schema-templates/{name}"""
    import json
    import yaml as _yaml

    out = []
    for name, tpl in SCHEMA_TEMPLATES.items():
        data = _yaml.safe_load(tpl["yaml"]) or {}
        out.append({
            "name": name,
            "description": tpl["description"],
            "entity_types": len(data.get("entities", [])),
            "relationships": len(data.get("relationships", [])),
            "uri": f"kg://schema-templates/{name}",
        })
    return json.dumps(out, ensure_ascii=False)


@mcp.resource("kg://schema-templates/{name}", mime_type="text/yaml")
def schema_template_resource(name: str) -> str:
    """指定内置 Schema 模板的完整 YAML"""
    yaml_text = get_template_yaml(name)
    if yaml_text is None:
        return f"未知模板: {name!r}。可用: {list(SCHEMA_TEMPLATES.keys())}"
    return yaml_text
```

- [ ] **Step 4: 运行测试确认通过**

Run: `pytest tests/test_mcp_resources.py -v`
Expected: 5 个全部 PASS

- [ ] **Step 5: 全量回归 + 提交**

Run: `pytest tests/ -v` → 全部 PASS/SKIPPED

```bash
git add kg_mcp/server.py tests/test_mcp_resources.py && git commit -m "feat: MCP resources for jobs and schema templates (kg:// scheme)"
```

---

### Task 6: MCP Prompt（可定制抽取指令）

**Files:**
- Modify: `kg_mcp/server.py`（新增 `@mcp.prompt`；docstring 补充）
- Test: `tests/test_mcp_prompts.py`

**Interfaces:**
- Consumes: `_resolve_schema(schema)`、`_build_extraction_instructions(schema)`（server.py 已有，签名不变）
- Produces: prompt `kg_extraction_prompt(schema_yaml: str, focus: str = "") -> str`

- [ ] **Step 1: 写失败测试 tests/test_mcp_prompts.py**

```python
"""MCP Prompt：抽取指令作为一等公民，支持聚焦定制"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp import server

SCHEMA_YAML = """
entities:
  - name: Person
    properties: [name]
  - name: Organization
    properties: [name]
relationships:
  - {head: Person, relation: worksAt, tail: Organization}
"""


class TestExtractionPrompt:
    def test_prompt_registered_and_listed(self):
        import anyio
        prompts = anyio.run(server.mcp.list_prompts)
        names = [p.name for p in prompts]
        assert "kg_extraction_prompt" in names

    def test_returns_instructions_with_schema_constraints(self):
        out = server.kg_extraction_prompt(SCHEMA_YAML)
        assert "三元组" in out
        assert "worksAt" in out          # Schema 约束已内嵌
        assert "Person" in out

    def test_focus_appended(self):
        plain = server.kg_extraction_prompt(SCHEMA_YAML)
        focused = server.kg_extraction_prompt(SCHEMA_YAML, focus="只抽取 Person->Organization 关系")
        assert "只抽取 Person->Organization 关系" in focused
        assert focused.startswith(plain)

    def test_invalid_schema_returns_error_text(self):
        out = server.kg_extraction_prompt("entities: []")
        assert "Schema" in out and ("校验失败" in out or "无效" in out)
```

- [ ] **Step 2: 运行测试确认失败**

Run: `pytest tests/test_mcp_prompts.py -v`
Expected: FAIL — `kg_extraction_prompt` 不存在

- [ ] **Step 3: 实现——server.py 在资源区之后新增**

```python
# ==================== 7. MCP Prompts ====================

@mcp.prompt(title="KG 抽取指令")
def kg_extraction_prompt(schema_yaml: str, focus: str = "") -> str:
    """生成知识三元组抽取指令（内嵌 Schema 约束），可用 focus 附加聚焦要求。"""
    schema, err = _resolve_schema(schema_yaml)
    if err:
        return f"Schema 无效，请先修正：\n{err}"
    instructions = _build_extraction_instructions(schema)
    if focus:
        instructions += f"\n\n聚焦要求：{focus}"
    return instructions
```

- [ ] **Step 4: 运行测试确认通过**

Run: `pytest tests/test_mcp_prompts.py -v`
Expected: 4 个全部 PASS

- [ ] **Step 5: 全量回归 + 提交**

Run: `pytest tests/ -v` → 全部 PASS/SKIPPED

```bash
git add kg_mcp/server.py tests/test_mcp_prompts.py && git commit -m "feat: kg_extraction_prompt MCP prompt with focus argument"
```

---

### Task 7: README 双语修正与同步

**Files:**
- Modify: `README.zh-CN.md:40`（"8 个清晰的工具" → "12 个清晰的工具"）
- Modify: `README.zh-CN.md:139`（去掉行尾多余 `|`；表格补 `get_schema_template` 行）
- Modify: `README.zh-CN.md:125-139`（工具表补齐 12 个；新增 Resources/Prompts/MCP_AUTH_TOKEN 小节）
- Modify: `README.md:40`（"9 clean tools" → "12 clean tools"）、英文工具表与特性同步
- Modify: `README.zh-CN.md` 环境变量表（补 `MCP_AUTH_TOKEN`）

**Interfaces:**
- Consumes: Task 4-6 的最终工具/资源/prompt 清单（12 tools, 4 resources, 1 prompt）
- Produces: 文档与实现一致

- [ ] **Step 1: 修正中文 README 数字与表格破行**

`README.zh-CN.md:40`：
```markdown
| 🔌 **MCP 原生** | 12 个清晰的工具；stdio（Claude Code、Cursor）或 Streamable HTTP（WorkBuddy、Dify、n8n、自定义 Agent）双端可用 |
```

`README.zh-CN.md:139` query_graph 行去掉末尾多余 `|`，并在其后补：
```markdown
| `get_schema_template` | 按名获取内置模板的完整 YAML（列表用 list_schema_templates） |
```

- [ ] **Step 2: 中文 README 新增 Resources/Prompts/鉴权小节（置于"实体消歧闭环"之后）**

```markdown
### MCP Resources 与 Prompts

除工具外，服务器还暴露 MCP 原生资源与提示模板：

- `kg://jobs` / `kg://jobs/{job_id}` —— 任务摘要（JSON），宿主平台可原生展示任务列表
- `kg://schema-templates` / `kg://schema-templates/{name}` —— Schema 模板（摘要 JSON / 完整 YAML）
- Prompt `kg_extraction_prompt(schema_yaml, focus)` —— 可定制的抽取指令模板

### HTTP 鉴权

Streamable HTTP 模式设置环境变量 `MCP_AUTH_TOKEN` 后强制 Bearer 鉴权（未携带令牌的请求返回 401），
同时禁用 `configure_neo4j`（防止连接被任意客户端接管）。stdio 本地模式不受影响。

```json
{
  "mcpServers": {
    "neo4j-kg-mcp": {
      "url": "http://localhost:8765/mcp",
      "headers": { "Authorization": "Bearer <your-token>" }
    }
  }
}
```
```

环境变量表补一行：
```markdown
| `MCP_AUTH_TOKEN` | — | HTTP 模式 Bearer 令牌；设置后启用鉴权并禁用 configure_neo4j |
```

- [ ] **Step 3: 英文 README 同步（工具数 9→12、表格补 get_schema_template、新增对应英文小节）**

`README.md:40`：`9 clean tools` → `12 clean tools`；工具表补 `get_schema_template`；新增 "MCP Resources & Prompts" 与 "HTTP authentication" 小节，内容与中文版对应。

- [ ] **Step 4: 校验两份 README 中工具数量一致且无破表**

Run: `grep -c "get_schema_template" README.md README.zh-CN.md`
Expected: 两文件各 ≥2 处；人工核对表格渲染（管道数成对）

- [ ] **Step 5: 提交**

```bash
git add README.md README.zh-CN.md && git commit -m "docs: sync READMEs (12 tools, resources/prompts, HTTP auth)"
```

---

### Task 8: 开源标配文件

**Files:**
- Create: `CONTRIBUTING.md`、`CHANGELOG.md`、`SECURITY.md`
- Create: `.github/ISSUE_TEMPLATE/bug_report.yml`、`.github/ISSUE_TEMPLATE/feature_request.yml`、`.github/ISSUE_TEMPLATE/config.yml`
- Create: `.github/PULL_REQUEST_TEMPLATE.md`
- Modify: `README.zh-CN.md` / `README.md`（底部导航补 Contributing/Changelog/Security 链接，可选）

**Interfaces:** 无代码接口；文档相互引用 CHANGELOG 语义化版本

- [ ] **Step 1: 创建 CHANGELOG.md（Keep a Changelog 格式）**

```markdown
# Changelog

本项目的所有重要变更记录于此。
格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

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
- HTTP Bearer 鉴权（MCP_AUTH_TOKEN，同时禁用 configure_neo4j）
- 参数化 Cypher 生成、只读查询白名单（Neo4j 5 兼容 CALL/SHOW 语法）
- GitHub Actions CI（ruff + pytest 矩阵 + 真实 Neo4j e2e）与发布流水线（GHCR/PyPI/Release）

[Unreleased]: https://github.com/happy-momo/neo4j-kg-mcp/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/happy-momo/neo4j-kg-mcp/releases/tag/v0.1.0
```

- [ ] **Step 2: 创建 SECURITY.md**

```markdown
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
```

- [ ] **Step 3: 创建 CONTRIBUTING.md**

```markdown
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
```

- [ ] **Step 4: 创建 Issue/PR 模板**

`.github/ISSUE_TEMPLATE/config.yml`：
```yaml
blank_issues_enabled: false
contact_links:
  - name: 使用问题 / Questions
    url: https://github.com/happy-momo/neo4j-kg-mcp/discussions
    about: 使用咨询请到 Discussions
```

`.github/ISSUE_TEMPLATE/bug_report.yml`：
```yaml
name: Bug 报告
description: 报告一个问题
labels: ["bug"]
body:
  - type: textarea
    id: what-happened
    attributes:
      label: 发生了什么？
      description: 期望行为 vs 实际行为
    validations:
      required: true
  - type: textarea
    id: repro
    attributes:
      label: 复现步骤
      placeholder: |
        1. 调用 xxx 工具，参数 ...
        2. 返回 ...
    validations:
      required: true
  - type: input
    id: env
    attributes:
      label: 环境
      placeholder: "Python 3.10 / Neo4j 5.x / 宿主 Agent 平台"
    validations:
      required: true
```

`.github/ISSUE_TEMPLATE/feature_request.yml`：
```yaml
name: 功能建议
description: 建议一个新功能
labels: ["enhancement"]
body:
  - type: textarea
    id: problem
    attributes:
      label: 要解决的问题
    validations:
      required: true
  - type: textarea
    id: proposal
    attributes:
      label: 建议方案
    validations:
      required: true
```

`.github/PULL_REQUEST_TEMPLATE.md`：
```markdown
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
```

- [ ] **Step 5: 校验 YAML 可解析 + 提交**

Run: `python -c "import yaml,glob; [yaml.safe_load(open(p)) for p in glob.glob('.github/ISSUE_TEMPLATE/*.yml')]"`
Expected: 无异常

```bash
git add CONTRIBUTING.md CHANGELOG.md SECURITY.md .github/ && git commit -m "docs: add CONTRIBUTING/CHANGELOG/SECURITY and issue/PR templates"
```

---

### Task 9: pyproject 发布元数据 + 动态版本

**Files:**
- Modify: `pyproject.toml`（补 metadata；version 改动态）
- Test: `pip install -e .` 构建验证

**Interfaces:**
- Consumes: `kg_mcp/__init__.py` 的 `__version__ = "0.1.0"`（版本单一来源）
- Produces: `pip install neo4j-kg-mcp` 可安装、`neo4j-kg-mcp` 命令行入口；Task 10 发布流水线依赖此元数据

- [ ] **Step 1: 修改 pyproject.toml**

`[project]` 区改为（version 移除静态值，改由 `[tool.setuptools.dynamic]` 提供）：

```toml
[project]
name = "neo4j-kg-mcp"
description = "Zero-LLM-config Neo4j MCP server: Agent-driven knowledge graph extraction into Neo4j. No API keys — your agent is the engine."
requires-python = ">=3.10"
license = {text = "MIT"}
authors = [{name = "happy-momo"}]
keywords = ["mcp", "neo4j", "knowledge-graph", "agent", "llm-tools"]
classifiers = [
    "Development Status :: 4 - Beta",
    "Intended Audience :: Developers",
    "License :: OSI Approved :: MIT License",
    "Programming Language :: Python :: 3",
    "Programming Language :: Python :: 3.10",
    "Programming Language :: Python :: 3.11",
    "Programming Language :: Python :: 3.12",
    "Topic :: Database :: Front-Ends",
    "Topic :: Scientific/Engineering :: Artificial Intelligence",
]
dependencies = [
    "mcp>=1.2.0",
    "neo4j>=5.13.0",
    "pypdf>=4.0.0",
    "python-docx>=0.8.11",
    "pandas>=2.0.0",
    "openpyxl>=3.1.0",
    "pyyaml>=6.0.1",
    "filelock>=3.12",
]

[project.urls]
Homepage = "https://github.com/happy-momo/neo4j-kg-mcp"
Repository = "https://github.com/happy-momo/neo4j-kg-mcp"
Issues = "https://github.com/happy-momo/neo4j-kg-mcp/issues"
Changelog = "https://github.com/happy-momo/neo4j-kg-mcp/blob/main/CHANGELOG.md"

[project.scripts]
neo4j-kg-mcp = "kg_mcp.server:main"

[tool.setuptools.dynamic]
version = {attr = "kg_mcp.__version__"}
```

（保留原 `[build-system]`、`[tool.setuptools.packages.find]`、`[tool.ruff]` 区块不动。）

- [ ] **Step 2: 验证动态版本解析与可编辑安装**

Run: `pip install -e . && python -c "import importlib.metadata as m; print(m.version('neo4j-kg-mcp'))" && neo4j-kg-mcp --help | head -3`
Expected: 输出 `0.1.0`；`--help` 显示 `--http/--host/--port` 参数（stdio 入口可执行）

- [ ] **Step 3: 验证 sdist/wheel 可构建**

Run: `pip install build && python -m build --wheel && ls dist/`
Expected: 生成 `neo4j_kg_mcp-0.1.0-py3-none-any.whl`；随后 `rm -rf dist/ *.egg-info`（不入库）

- [ ] **Step 4: 提交**

```bash
git add pyproject.toml && git commit -m "build: publish metadata, dynamic version from __init__, console entry point"
```

---

### Task 10: 发布工作流（GHCR + GitHub Release + PyPI）

**Files:**
- Create: `.github/workflows/release.yml`

**Interfaces:**
- Consumes: Task 9 的 pyproject 元数据、Task 2 的 CI 布局
- Produces: push tag `v*` 自动：构建多架构镜像推送 GHCR + 创建 GitHub Release + 构建/发布 PyPI（需先在 PyPI 配置 Trusted Publisher）

- [ ] **Step 1: 创建 .github/workflows/release.yml**

```yaml
name: Release

on:
  push:
    tags: ["v*"]

permissions:
  contents: write
  packages: write

jobs:
  github-release:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Create GitHub Release
        uses: softprops/action-gh-release@v2
        with:
          generate_release_notes: true

  docker:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: docker/setup-buildx-action@v3
      - uses: docker/login-action@v3
        with:
          registry: ghcr.io
          username: ${{ github.actor }}
          password: ${{ secrets.GITHUB_TOKEN }}
      - uses: docker/metadata-action@v5
        id: meta
        with:
          images: ghcr.io/${{ github.repository }}
          tags: |
            type=semver,pattern={{version}}
            type=semver,pattern={{major}}.{{minor}}
      - uses: docker/build-push-action@v6
        with:
          context: .
          push: true
          platforms: linux/amd64,linux/arm64
          tags: ${{ steps.meta.outputs.tags }}
          labels: ${{ steps.meta.outputs.labels }}

  pypi:
    runs-on: ubuntu-latest
    environment: pypi   # 需在 PyPI 为本仓库配置 Trusted Publisher 后才可发布
    permissions:
      id-token: write
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.10"
      - run: pip install build
      - run: python -m build
      - uses: pypa/gh-action-pypi-publish@release/v1
```

- [ ] **Step 2: 校验 workflow YAML 可解析**

Run: `python -c "import yaml; yaml.safe_load(open('.github/workflows/release.yml'))"`
Expected: 无异常

- [ ] **Step 3: 提交**

```bash
git add .github/workflows/release.yml && git commit -m "ci: release pipeline — GHCR image, GitHub Release, PyPI trusted publishing"
```

- [ ] **Step 4: 记录首次发布操作步骤（写给用户，不提交文件）**

发布操作（人工执行）：
1. 确认 PyPI Trusted Publisher：`happy-momo/neo4j-kg-mcp` workflow `release.yml` environment `pypi`
2. `git checkout main && git merge --no-ff feat/opensource-readiness`
3. `git tag v0.1.0 && git push origin main v0.1.0`
4. 检查 Actions 三个 job 全绿；GHCR 出现 `ghcr.io/happy-momo/neo4j-kg-mcp:0.1.0`

---

### Task 11: 全量回归（单测 + 真实 Neo4j e2e）

**Files:** 无新改动（验证任务；发现问题则修回对应模块后重跑）

**Interfaces:**
- Consumes: Task 1 的 `NEO4J_TEST_*` 约定；本地 Docker Neo4j 一次性容器

- [ ] **Step 1: 启动一次性 Neo4j 测试容器**

```bash
docker run -d --name kg-mcp-final -p 17687:7687 \
  -e NEO4J_AUTH=neo4j/final-regression-pass neo4j:5
```

Wait: 轮询直到容器 healthy（`docker exec kg-mcp-final cypher-shell -u neo4j -p final-regression-pass 'RETURN 1'` 成功，约 30-60s）。

- [ ] **Step 2: 带凭据跑完整 pytest（含 e2e 包装）**

```bash
export NEO4J_TEST_URI=bolt://localhost:17687
export NEO4J_TEST_USER=neo4j
export NEO4J_TEST_PASSWORD=final-regression-pass
pytest tests/ -v
```

Expected: 全部单元测试 PASS；`test_full_flow_against_real_neo4j` PASS（不再 SKIPPED）

- [ ] **Step 3: 验证新特性在真实 MCP 层可用（stdio 冒烟）**

用 MCP 客户端（或 anyio 脚本）对 `mcp` 实例执行：
`list_resources()` 含 4 个 kg:// URI；`list_prompts()` 含 `kg_extraction_prompt`；
`list_tools()` 含 12 个工具。任一不符即回归到对应 Task 修复。

- [ ] **Step 4: 清理容器**

```bash
docker rm -f kg-mcp-final
```

- [ ] **Step 5: 汇总报告并合回 main**

输出：测试矩阵结果、CI/发布工作流说明、发布操作步骤（Task 10 Step 4），然后：

```bash
git checkout main && git merge --no-ff feat/opensource-readiness -m "merge: opensource readiness + MCP resources/prompts"
```

（合并前向用户确认。）

---

## Self-Review 记录

1. **覆盖核对**：用户列的 9 项 → Task 映射：#1→Task 1；#2→Task 2；#3→Task 7；#4→Task 8+9；#5→Task 9+10；#6→Task 5；#7→Task 6；#8→Task 3（鉴权已存在，补锁与文档）；#9→Task 4（get_job_status 核实后本就只返回 summary，无需改动）。
2. **占位符扫描**：Task 2 Step 2（ruff 存量修复）以命令输出为准，属可验证步骤而非占位。
3. **类型一致性**：`job_lock(job_id) -> FileLock`；`get_schema_template(name) -> str`；资源 URI 与 Global Constraints 一致；测试均通过模块函数直调 + `anyio.run(mcp.list_*)` 两种途径。
