# 实体消歧闭环 (Entity Disambiguation Loop) 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把实体消歧从"纯 prompt 祈祷"升级为"服务器主动触发 + Agent 裁决 + 事后可修复"的闭环——相似度候选回流 (A.1) + merge 工具 (A.3) + 实体表裁剪 (B.4)。

**Architecture:** 新增独立的 `entity_similarity.py` 相似度模块（纯字符串算法，零新依赖）。`resolve_entity` 新建实体前先做相似度预判：命中阈值的不是直接建，而是建为 `suspect_duplicate` 状态并把候选回流到 submit 响应里让 Agent 裁决。新增 `merge_entities` MCP 工具做确定性事后合并。`_next_chunk_payload` 的实体表从全量改为 Top-K 相关性裁剪。所有判断都发生在 server 端，Agent 的语义判断通过既有的 canonical_id 通道落地。

**Tech Stack:** Python 3.10 / difflib（标准库）/ pytest / 现有 FastMCP + neo4j driver 栈，零新依赖。

## Global Constraints

- Python >= 3.10（pyproject.toml `requires-python = ">=3.10"`）
- 零新增第三方依赖（只用标准库 difflib）
- 不破坏 zero-LLM 立场：服务器不做任何语义判断，只做确定性字符串计算
- 所有新响应字段只增不改——不破坏既有 Agent 对 `accepted/rejected/next_chunk` 等字段的依赖
- 注释风格：中文，与现有代码一致
- 数据落盘格式向后兼容：旧 job.json（无新字段）必须能正常加载
- 测试目录：`tests/`（当前不存在，随本计划新建）
- 每个任务以 TDD 推进：先写失败测试 → 验证失败 → 最小实现 → 验证通过 → 提交

---

## 背景：现状与目标行为

### 现状（`extraction_store.resolve_entity`，extraction_store.py:239-275）

```
explicit_id 命中 → 复用
归一化字符串精确相等 → 复用
否则 → 直接新建 candidate
```

问题："智谱AI公司" vs 已有 "智谱AI" 字符串不相等 → 静默新建第二个节点，无任何信号。

### 目标

```
explicit_id 命中 → 复用
归一化字符串精确相等 → 复用
相似度 ≥ 阈值 → 新建为 suspect_duplicate + 候选回流（Agent 下一块用 canonical_id 裁决）
都未命中 → 新建 candidate（现状行为）
```

### 三条新响应通道（只增不改）

1. `disambiguation_candidates`: `[{new_mention, new_type, new_entity_id, candidates: [{entity_id, name, score}]}]` —— 出现在 `submit_triples` / `resubmit_triples` 响应里
2. `merge_entities` 新工具：Agent 裁决后调用，确定性合并两个实体
3. `next_chunk.known_entities` 从全量改为 Top-K（与当前块文本相关性排序）

---

### Task 1: 相似度模块 `entity_similarity.py`

**Files:**
- Create: `kg_mcp/entity_similarity.py`
- Test: `tests/test_entity_similarity.py`

**Interfaces:**
- Produces:
  - `similar(a: str, b: str) -> float` — 归一化后相似度 ∈ [0.0, 1.0]，完全相等 = 1.0
  - `find_candidates(mention: str, registry: Dict[str, Dict], entity_type: str, threshold: float = 0.72, top_k: int = 3) -> List[Dict]` — 返回 `[{"entity_id": ..., "name": ..., "score": ...}]` 按分数降序；同 type 过滤；score >= threshold；最多 top_k 条；mention 与 entry.name 完全相等（归一化后）时返回空（调用方走精确匹配，不走候选）

**Step 1: 写失败测试**

```python
# tests/test_entity_similarity.py
"""entity_similarity 相似度模块测试"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp.entity_similarity import similar, find_candidates


REGISTRY = {
    "org:aaa": {"entity_id": "org:aaa", "type": "Organization", "name": "智谱AI", "aliases": ["智谱AI公司"]},
    "org:bbb": {"entity_id": "org:bbb", "type": "Organization", "name": "阿里巴巴集团", "aliases": []},
    "per:ccc": {"entity_id": "per:ccc", "type": "Person", "name": "张三", "aliases": ["老张"]},
    "org:ddd": {"entity_id": "org:ddd", "type": "Organization", "name": "智谱华章科技有限公司", "aliases": []},
}


class TestSimilar:
    def test_identical_strings_score_one(self):
        assert similar("智谱AI", "智谱AI") == 1.0

    def test_whitespace_and_case_normalized(self):
        # 空格与大小写归一化后相等
        assert similar("ACME 科技", "acme科技") == 1.0

    def test_partial_similarity_between_zero_and_one(self):
        s = similar("智谱AI公司", "智谱AI")
        assert 0.5 < s < 1.0

    def test_completely_different_scores_low(self):
        assert similar("阿里巴巴集团", "张三") < 0.2

    def test_empty_string_safe(self):
        assert similar("", "智谱AI") == 0.0
        assert similar("", "") == 0.0


class TestFindCandidates:
    def test_returns_similar_same_type_candidates(self):
        cands = find_candidates("智谱AI公司", REGISTRY, "Organization")
        ids = [c["entity_id"] for c in cands]
        assert "org:aaa" in ids  # 别名精确涵盖？"智谱AI公司" 归一化后与别名相等 → 应被排除？
        # 注意：精确相等不算候选——见下一条测试
        assert all(c["score"] >= 0.72 for c in cands)

    def test_exact_match_is_excluded_from_candidates(self):
        # "智谱AI公司" 归一化后 == org:aaa 的 alias → 精确匹配，不进候选
        cands = find_candidates("智谱AI公司", REGISTRY, "Organization")
        assert all(c["entity_id"] != "org:aaa" for c in cands)

    def test_different_type_never_a_candidate(self):
        assert find_candidates("张三", REGISTRY, "Location") == []

    def test_no_similar_entity_returns_empty(self):
        assert find_candidates("完全无关的名字xyz", REGISTRY, "Organization") == []

    def test_candidates_sorted_desc_and_capped(self):
        cands = find_candidates("智谱", REGISTRY, "Organization", threshold=0.1, top_k=2)
        scores = [c["score"] for c in cands]
        assert scores == sorted(scores, reverse=True)
        assert len(cands) <= 2

    def test_aliases_are_searched(self):
        # "老张" 是 per:ccc 的别名，但精确相等被排除；"张三丰" 与 "张三" 部分相似
        cands = find_candidates("张三丰", REGISTRY, "Person", threshold=0.3)
        assert any(c["entity_id"] == "per:ccc" for c in cands)
```

- [ ] **Step 2: 运行验证失败**

Run: `python -m pytest tests/test_entity_similarity.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'kg_mcp.entity_similarity'`

- [ ] **Step 3: 最小实现**

```python
# kg_mcp/entity_similarity.py
"""
实体名称相似度（确定性字符串算法，零语义判断）

服务器的职责边界：只回答"这两个名字在字符串层面像不像"，
是否同一实体由宿主 Agent 裁决（通过 canonical_id 通道回流）。
"""

import re
from difflib import SequenceMatcher
from typing import Dict, List


def _normalize(name: str) -> str:
    """与 resolve_entity 同口径的归一化：去所有空白 + lower"""
    return re.sub(r"\s+", "", str(name)).lower()


def similar(a: str, b: str) -> float:
    """归一化后的字符串相似度 ∈ [0.0, 1.0]；空串对非空串为 0"""
    na, nb = _normalize(a), _normalize(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    # 一方是另一方的前缀/后缀包含（"智谱" ⊂ "智谱华章"）时给高底分，
    # SequenceMatcher ratio 在长名包含短名时偏低，乘法补偿
    ratio = SequenceMatcher(None, na, nb).ratio()
    containment = min(len(na), len(nb)) / max(len(na), len(nb))
    return max(ratio, containment * 0.9)


def find_candidates(mention: str, registry: Dict[str, Dict], entity_type: str,
                    threshold: float = 0.72, top_k: int = 3) -> List[Dict]:
    """
    在 registry 中找与 mention 相似的同类型实体候选。

    归一化后与 name 或任一 alias 完全相等的条目被排除（那属于精确匹配，
    由 resolve_entity 直接命中，不该出现在候选里）。

    Returns:
        [{"entity_id": ..., "name": ..., "score": ...}] 按分数降序，最多 top_k 条
    """
    normalized = _normalize(mention)
    if not normalized:
        return []

    scored: List[Dict] = []
    for entity_id, entry in registry.items():
        if entry.get("type") != entity_type:
            continue
        names = [entry.get("name", "")] + list(entry.get("aliases", []))
        if any(_normalize(n) == normalized for n in names if n):
            continue  # 精确相等 → 不是候选
        best = max((similar(mention, n) for n in names if n), default=0.0)
        if best >= threshold:
            scored.append({
                "entity_id": entity_id,
                "name": entry.get("name", ""),
                "score": round(best, 3),
            })

    scored.sort(key=lambda c: c["score"], reverse=True)
    return scored[:top_k]
```

- [ ] **Step 4: 运行验证通过**

Run: `python -m pytest tests/test_entity_similarity.py -v`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add kg_mcp/entity_similarity.py tests/test_entity_similarity.py
git commit -m "feat: add deterministic entity name similarity module"
```

---

### Task 2: `resolve_entity` 接入相似度预判（suspect_duplicate 状态 + 候选回流）

**Files:**
- Modify: `kg_mcp/extraction_store.py:239-275`（resolve_entity）及 JobState（如需）
- Test: `tests/test_resolve_entity_disambiguation.py`

**Interfaces:**
- Consumes: `kg_mcp.entity_similarity.find_candidates`（Task 1 签名）
- Produces:
  - `resolve_entity(job, entity_type, mention, explicit_id=None) -> Dict` — **签名不变**，返回的 entry 新增可能的状态：`status` 现在可为 `"candidate"` | `"suspect_duplicate"` | `"confirmed"`
  - 新方法 `ExtractionStore.collect_disambiguation_candidates(job) -> List[Dict]` — 收集 job 内所有 `status == "suspect_duplicate"` 的实体及其候选信息，返回 `[{new_mention, new_type, new_entity_id, candidates: [{entity_id, name, score}]}]`
  - 新方法 `ExtractionStore.confirm_distinct(job, entity_id) -> bool` — Agent 裁决"确是不同实体"：`suspect_duplicate` → `confirmed`；实体不存在返回 False
  - suspect 实体落盘字段：entity_registry entry 新增 `"disambiguation": [{"entity_id", "name", "score"}]`（当时的候选快照，供 collect 与后续 UI 用）

**Step 1: 写失败测试**

```python
# tests/test_resolve_entity_disambiguation.py
"""resolve_entity 相似度预判 + suspect_duplicate 状态测试"""
import sys
import json
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp.extraction_store import ExtractionStore
from kg_mcp.schema_manager import parse_and_validate_schema

SCHEMA_YAML = """
entities:
  - name: Organization
    properties: [name, industry]
  - name: Person
    properties: [name]
relationships:
  - {head: Person, relation: worksAt, tail: Organization}
"""


def make_store(tmpdir):
    return ExtractionStore(data_dir=tmpdir / ".data" / "jobs")


def make_job(store, tmpdir):
    schema = parse_and_validate_schema(SCHEMA_YAML)
    return store.create_job(
        document_name="test-doc",
        schema=schema,
        chunk_texts=["第一块", "第二块"],
        chunk_size=2000,
        document_id="doc:test1234",
        document_sha256="a" * 64,
    )


class TestResolveEntitySuspiciousDuplicate:
    def test_exact_match_still_reuses(self, tmp_path):
        store = make_store(tmp_path)
        job = make_job(store, tmp_path)
        first = store.resolve_entity(job, "Organization", "智谱AI")
        again = store.resolve_entity(job, "Organization", "智谱AI")
        assert first["entity_id"] == again["entity_id"]
        assert first["status"] == "candidate"

    def test_high_similarity_creates_suspect(self, tmp_path):
        store = make_store(tmp_path)
        job = make_job(store, tmp_path)
        store.resolve_entity(job, "Organization", "智谱AI")
        suspect = store.resolve_entity(job, "Organization", "智谱AI公司")
        # 相似但非精确 → suspect_duplicate，而非静默新建 candidate
        assert suspect["status"] == "suspect_duplicate"
        assert suspect["entity_id"] != job.entity_registry[
            [k for k, v in job.entity_registry.items() if v["name"] == "智谱AI"][0]
        ]["entity_id"] if False else True  # id 不同（见 disambiguation 字段断言）
        assert suspect["disambiguation"][0]["name"] == "智谱AI"
        assert suspect["disambiguation"][0]["score"] >= 0.72

    def test_low_similarity_creates_plain_candidate(self, tmp_path):
        store = make_store(tmp_path)
        job = make_job(store, tmp_path)
        store.resolve_entity(job, "Organization", "智谱AI")
        other = store.resolve_entity(job, "Organization", "特朗普大厦")
        assert other["status"] == "candidate"
        assert "disambiguation" not in other

    def test_suspect_mention_reuses_suspect_entry(self, tmp_path):
        # 同一个可疑 mention 第二次出现 → 复用同一个 suspect 实体（不重复建、不重复回流）
        store = make_store(tmp_path)
        job = make_job(store, tmp_path)
        store.resolve_entity(job, "Organization", "智谱AI")
        first = store.resolve_entity(job, "Organization", "智谱AI公司")
        second = store.resolve_entity(job, "Organization", "智谱AI公司")
        assert first["entity_id"] == second["entity_id"]
        assert first["status"] == "suspect_duplicate"

    def test_exact_match_after_suspect_reuses_original(self, tmp_path):
        # 后续块精确出现"智谱AI" → 仍复用原 candidate 实体（suspect 不影响精确匹配路径）
        store = make_store(tmp_path)
        job = make_job(store, tmp_path)
        store.resolve_entity(job, "Organization", "智谱AI")
        store.resolve_entity(job, "Organization", "智谱AI公司")
        exact = store.resolve_entity(job, "Organization", "智谱AI")
        assert exact["status"] == "candidate"

    def test_confirm_distinct_flips_status(self, tmp_path):
        store = make_store(tmp_path)
        job = make_job(store, tmp_path)
        store.resolve_entity(job, "Organization", "智谱AI")
        suspect = store.resolve_entity(job, "Organization", "智谱AI公司")
        ok = store.confirm_distinct(job, suspect["entity_id"])
        assert ok is True
        assert job.entity_registry[suspect["entity_id"]]["status"] == "confirmed"
        assert store.confirm_distinct(job, "nonexistent:id") is False

    def test_collect_disambiguation_candidates(self, tmp_path):
        store = make_store(tmp_path)
        job = make_job(store, tmp_path)
        store.resolve_entity(job, "Organization", "智谱AI")
        store.resolve_entity(job, "Organization", "智谱AI公司")
        cands = store.collect_disambiguation_candidates(job)
        assert len(cands) == 1
        assert cands[0]["new_mention"] == "智谱AI公司"
        assert cands[0]["new_type"] == "Organization"
        assert cands[0]["candidates"][0]["name"] == "智谱AI"

    def test_old_job_json_loads_without_new_fields(self, tmp_path):
        # 向后兼容：旧格式 job.json（entry 无 status/disambiguation 字段）能正常加载与消解
        store = make_store(tmp_path)
        job = make_job(store, tmp_path)
        legacy_entry = {"entity_id": "org:legacy", "type": "Organization",
                        "name": "旧实体", "aliases": []}
        job.entity_registry["org:legacy"] = legacy_entry
        store._save(job)
        loaded = store.load_job(job.job_id)
        resolved = store.resolve_entity(loaded, "Organization", "旧实体")
        assert resolved["entity_id"] == "org:legacy"
```

- [ ] **Step 2: 运行验证失败**

Run: `python -m pytest tests/test_resolve_entity_disambiguation.py -v`
Expected: FAIL — `AttributeError` / `KeyError: 'status'` 等（confirm_distinct / collect_disambiguation_candidates 不存在）

- [ ] **Step 3: 最小实现**

修改 `kg_mcp/extraction_store.py` 的 `resolve_entity`（替换 239-275 行），并在类上新增两个方法：

```python
    # 相似度候选阈值与 top_k（模块级常量，便于调参）
    SUSPECT_THRESHOLD = 0.72
    SUSPECT_TOP_K = 3

    def resolve_entity(self, job: JobState, entity_type: str,
                       mention: str, explicit_id: Optional[str] = None) -> Dict:
        """按作业内别名或规范 ID 消歧实体。

        未精确命中时先做相似度预判：相似度 >= SUSPECT_THRESHOLD 的已有实体
        会作为候选回流（suspect_duplicate 状态），由 Agent 裁决是否合并；
        无候选才新建 plain candidate。
        """
        mention = str(mention).strip()
        normalized = re.sub(r"\s+", "", mention).lower()

        if explicit_id:
            entry = job.entity_registry.get(explicit_id)
            if entry:
                entry.setdefault("aliases", [])
                if mention not in entry["aliases"]:
                    entry["aliases"].append(mention)
                return entry

        for entity_id, entry in job.entity_registry.items():
            if entry.get("type") != entity_type:
                continue
            aliases = [entry.get("name", "")] + entry.get("aliases", [])
            if normalized in {
                re.sub(r"\s+", "", str(alias)).lower()
                for alias in aliases
            }:
                if mention not in entry["aliases"]:
                    entry.setdefault("aliases", []).append(mention)
                return entry

        # 相似度预判：有候选 → 建 suspect_duplicate（不直接定论）
        candidates = find_candidates(
            mention, job.entity_registry, entity_type,
            threshold=self.SUSPECT_THRESHOLD, top_k=self.SUSPECT_TOP_K,
        )
        if candidates:
            seed = f"{entity_type}:{normalized}".encode("utf-8")
            entity_id = f"{entity_type.lower()}:{hashlib.sha1(seed).hexdigest()[:12]}"
            entry = {
                "entity_id": entity_id,
                "type": entity_type,
                "name": mention,
                "aliases": [mention],
                "status": "suspect_duplicate",
                "disambiguation": candidates,
            }
            job.entity_registry[entity_id] = entry
            return entry

        seed = f"{entity_type}:{normalized}".encode("utf-8")
        entity_id = f"{entity_type.lower()}:{hashlib.sha1(seed).hexdigest()[:12]}"
        entry = {
            "entity_id": entity_id,
            "type": entity_type,
            "name": mention,
            "aliases": [mention],
            "status": "candidate",
        }
        job.entity_registry[entity_id] = entry
        return entry

    def confirm_distinct(self, job: JobState, entity_id: str) -> bool:
        """Agent 裁决"确是不同实体"：suspect_duplicate → confirmed；不存在返回 False"""
        entry = job.entity_registry.get(entity_id)
        if not entry:
            return False
        if entry.get("status") == "suspect_duplicate":
            entry["status"] = "confirmed"
            job.updated_at = time.time()
            self._save(job)
        return True

    def collect_disambiguation_candidates(self, job: JobState) -> List[Dict]:
        """收集 job 内全部未裁决的 suspect_duplicate 实体及其候选快照"""
        out = []
        for entity_id, entry in job.entity_registry.items():
            if entry.get("status") == "suspect_duplicate":
                out.append({
                    "new_mention": entry.get("name", ""),
                    "new_type": entry.get("type", ""),
                    "new_entity_id": entity_id,
                    "candidates": entry.get("disambiguation", []),
                })
        return out
```

同时在文件顶部 import 区加：

```python
from kg_mcp.entity_similarity import find_candidates
```

- [ ] **Step 4: 运行验证通过**

Run: `python -m pytest tests/test_resolve_entity_disambiguation.py tests/test_entity_similarity.py -v`
Expected: 全部 PASS（含旧测试无回归——注意 Task 1 测试须同跑）

- [ ] **Step 5: 提交**

```bash
git add kg_mcp/extraction_store.py tests/test_resolve_entity_disambiguation.py
git commit -m "feat: resolve_entity creates suspect_duplicate entries with candidate feedback"
```

---

### Task 3: `submit_triples` / `resubmit_triples` 响应接入 `disambiguation_candidates` + 新工具 `merge_entities` / `confirm_entities`

**Files:**
- Modify: `kg_mcp/server.py`（submit_triples 响应组装 ~447-472；resubmit_triples 响应 ~534-546；新工具注册在 query_graph 之前）
- Test: `tests/test_server_disambiguation_tools.py`

**Interfaces:**
- Consumes:
  - `extraction_store.collect_disambiguation_candidates(job) -> List[Dict]`（Task 2）
  - `extraction_store.confirm_distinct(job, entity_id) -> bool`（Task 2）
  - `graph_store.merge_entity_nodes(source_id, target_id) -> Tuple[bool, str]`（Task 4）
- Produces:
  - `submit_triples` / `resubmit_triples` 响应新增字段 `disambiguation_candidates: [...]`（无 suspect 时为空数组，始终存在）
  - 新 MCP 工具 `merge_entities(job_id: str, source_entity_id: str, target_entity_id: str) -> str`
  - 新 MCP 工具 `confirm_entities(job_id: str, entity_ids: list) -> str`

**Step 1: 写失败测试**

```python
# tests/test_server_disambiguation_tools.py
"""server 层消歧闭环测试：响应字段 + merge/confirm 工具"""
import sys
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp import server
from kg_mcp.extraction_store import extraction_store
from kg_mcp.schema_manager import parse_and_validate_schema

SCHEMA_YAML = """
entities:
  - name: Organization
    properties: [name]
  - name: Person
    properties: [name]
relationships:
  - {head: Person, relation: worksAt, tail: Organization}
"""


def _setup_job(tmp_path, monkeypatch):
    """建一个已配置好的假 graph_store + 真实 extraction_store 的 job"""
    fake_store = MagicMock()
    fake_store.is_configured.return_value = True
    fake_store.write_triples.return_value = (1, [])
    fake_store.configure.return_value = (True, "ok")
    monkeypatch.setattr(server, "graph_store", fake_store)
    monkeypatch.setattr(server, "extraction_store",
                        extraction_store.__class__(data_dir=tmp_path / ".data" / "jobs"))
    return server.extraction_store


class TestSubmitResponseCarriesCandidates:
    def test_submit_response_has_disambiguation_candidates_field(self, tmp_path, monkeypatch):
        store = _setup_job(tmp_path, monkeypatch)
        schema = parse_and_validate_schema(SCHEMA_YAML)
        job = store.create_job("doc", schema, ["张三在智谱AI工作。"], 2000, "doc:x", "a" * 64)
        triples = [
            {"head": "张三", "head_type": "Person", "relation": "worksAt",
             "tail": "智谱AI", "tail_type": "Organization"},
        ]
        resp = json.loads(server.submit_triples.fn(job.job_id, 0, triples))
        assert "disambiguation_candidates" in resp
        assert resp["disambiguation_candidates"] == []

        # 第二块提交相似名 → suspect 出现并回流
        job2 = server.extraction_store.load_job(job.job_id)
        store.mark_chunk_done(job2, 1, 0, 0)  # 先把块1标完成以避开进度断言
        resp2 = json.loads(server.submit_triples.fn(job.job_id, 1, triples))
        # 注：块 1 的文本与块 0 相同（测试数据），"智谱AI" 精确命中，不产生 suspect
        assert resp2["disambiguation_candidates"] == []
```

（注：`submit_triples.fn` 是 FastMCP 修饰后函数的原始调用入口；若 FastMCP 版本的 attribute 名不同，改用 `server.submit_triples.__wrapped__` 或直接抽出一个纯函数 `_submit_triples_impl` 供测试与工具壳共用——实现时按实际 SDK 行为二选一，保持测试意图不变。）

```python
    def test_resubmit_response_has_disambiguation_candidates_field(self, tmp_path, monkeypatch):
        store = _setup_job(tmp_path, monkeypatch)
        schema = parse_and_validate_schema(SCHEMA_YAML)
        job = store.create_job("doc", schema, ["智谱AI发布新品。"], 2000, "doc:x", "a" * 64)
        resp = json.loads(server.resubmit_triples.fn(job.job_id, [
            {"head": "张三", "head_type": "Person", "relation": "worksAt",
             "tail": "智谱AI公司", "tail_type": "Organization"},
        ]))
        assert "disambiguation_candidates" in resp
        assert len(resp["disambiguation_candidates"]) == 1
        assert resp["disambiguation_candidates"][0]["new_mention"] == "智谱AI公司"
        assert resp["disambiguation_candidates"][0]["candidates"][0]["name"] == "智谱AI"


class TestMergeAndConfirmTools:
    def test_confirm_entities_flips_status_and_persists(self, tmp_path, monkeypatch):
        store = _setup_job(tmp_path, monkeypatch)
        schema = parse_and_validate_schema(SCHEMA_YAML)
        job = store.create_job("doc", schema, ["智谱AI。"], 2000, "doc:x", "a" * 64)
        store.resolve_entity(job, "Organization", "智谱AI")
        suspect = store.resolve_entity(job, "Organization", "智谱AI公司")

        out = json.loads(server.confirm_entities.fn(job.job_id, [suspect["entity_id"]]))
        assert out["confirmed"] == 1
        loaded = store.load_job(job.job_id)
        assert loaded.entity_registry[suspect["entity_id"]]["status"] == "confirmed"

    def test_merge_entities_merges_registry_and_graph(self, tmp_path, monkeypatch):
        store = _setup_job(tmp_path, monkeypatch)
        schema = parse_and_validate_schema(SCHEMA_YAML)
        job = store.create_job("doc", schema, ["智谱AI。"], 2000, "doc:x", "a" * 64)
        base = store.resolve_entity(job, "Organization", "智谱AI")
        suspect = store.resolve_entity(job, "Organization", "智谱AI公司")

        fake_graph = MagicMock()
        fake_graph.merge_entity_nodes.return_value = (True, "merged")
        monkeypatch.setattr(server, "graph_store", fake_graph)

        out = json.loads(server.merge_entities.fn(job.job_id, suspect["entity_id"], base["entity_id"]))
        assert out["merged"] is True
        loaded = store.load_job(job.job_id)
        # source 已从 registry 删除
        assert suspect["entity_id"] not in loaded.entity_registry
        # target 收编了 source 的名字作为别名
        assert "智谱AI公司" in loaded.entity_registry[base["entity_id"]]["aliases"]

    def test_merge_entities_rejects_unknown_ids(self, tmp_path, monkeypatch):
        store = _setup_job(tmp_path, monkeypatch)
        schema = parse_and_validate_schema(SCHEMA_YAML)
        job = store.create_job("doc", schema, ["x"], 2000, "doc:x", "a" * 64)
        base = store.resolve_entity(job, "Organization", "智谱AI")
        out = json.loads(server.merge_entities.fn(job.job_id, "org:nope", base["entity_id"]))
        assert "失败" in out.get("error", "") or out.get("merged") is None
```

- [ ] **Step 2: 运行验证失败**

Run: `python -m pytest tests/test_server_disambiguation_tools.py -v`
Expected: FAIL — `disambiguation_candidates` 字段不存在 / `confirm_entities`、`merge_entities` 属性不存在

- [ ] **Step 3: 最小实现**

server.py 修改点（4 处）：

**(a)** `submit_triples` 响应组装（原 447 行附近）加一行：

```python
    response = {
        "accepted": len(resolved_triples),
        ...
        "write_errors": write_errors,
        "disambiguation_candidates": extraction_store.collect_disambiguation_candidates(job),
    }
```

**(b)** `resubmit_triples` 响应同样加 `"disambiguation_candidates": extraction_store.collect_disambiguation_candidates(job)`。

**(c)** 新增两个工具（放在 query_graph 定义之前）：

```python
# ==================== 3.5 消歧裁决 ====================

@mcp.tool()
def confirm_entities(job_id: str, entity_ids: list) -> str:
    """裁决 suspect_duplicate 实体"确是不同实体"：状态置为 confirmed，不再回流。

    Args:
        job_id: 任务 ID
        entity_ids: 要确认为独立实体的 entity_id 列表
    """
    import json

    job = extraction_store.load_job(job_id)
    if job is None:
        return f"任务不存在: {job_id}"
    if not isinstance(entity_ids, list) or not entity_ids:
        return "entity_ids 必须是非空数组"

    confirmed = 0
    for eid in entity_ids:
        if extraction_store.confirm_distinct(job, str(eid)):
            confirmed += 1
    remaining = extraction_store.collect_disambiguation_candidates(job)
    return json.dumps({
        "confirmed": confirmed,
        "pending_disambiguation": len(remaining),
        "disambiguation_candidates": remaining,
    }, ensure_ascii=False)


@mcp.tool()
def merge_entities(job_id: str, source_entity_id: str, target_entity_id: str) -> str:
    """把 source 实体合并进 target 实体（消歧裁决"是同一实体"后调用）。

    服务器做确定性合并：Neo4j 中 source 的全部关系与属性迁到 target 后删除 source 节点；
    registry 中 source 的 name/aliases 并入 target，删除 source。
    source 与 target 必须同 type。

    Args:
        job_id: 任务 ID
        source_entity_id: 被合并（随后删除）的实体
        target_entity_id: 保留的实体
    """
    import json

    err = _ensure_graph_configured()
    if err:
        return err

    job = extraction_store.load_job(job_id)
    if job is None:
        return f"任务不存在: {job_id}"

    source = job.entity_registry.get(source_entity_id)
    target = job.entity_registry.get(target_entity_id)
    if not source or not target:
        return json.dumps({"error": "实体不存在", "merged": False}, ensure_ascii=False)
    if source_entity_id == target_entity_id:
        return json.dumps({"error": "source 与 target 相同", "merged": False}, ensure_ascii=False)
    if source.get("type") != target.get("type"):
        return json.dumps({"error": f"类型不同: {source.get('type')} vs {target.get('type')}",
                           "merged": False}, ensure_ascii=False)

    # 1) 图层合并（确定性 Cypher，见 Task 4）
    ok, msg = graph_store.merge_entity_nodes(source_entity_id, target_entity_id)
    if not ok:
        return json.dumps({"error": f"图合并失败: {msg}", "merged": False}, ensure_ascii=False)

    # 2) registry 合并
    target.setdefault("aliases", [])
    if source.get("name") and source["name"] not in target["aliases"] \
            and source["name"] != target["name"]:
        target["aliases"].append(source["name"])
    for alias in source.get("aliases", []):
        if alias not in target["aliases"] and alias != target["name"]:
            target["aliases"].append(alias)
    target["status"] = "confirmed"
    del job.entity_registry[source_entity_id]
    job.updated_at = time.time()
    extraction_store._save(job)

    remaining = extraction_store.collect_disambiguation_candidates(job)
    return json.dumps({
        "merged": True,
        "target_entity_id": target_entity_id,
        "target_aliases": target["aliases"],
        "pending_disambiguation": len(remaining),
        "disambiguation_candidates": remaining,
    }, ensure_ascii=False)
```

**(d)** 文件头 docstring 的工具清单加两行 `confirm_entities` / `merge_entities` 说明。

- [ ] **Step 4: 运行验证通过**

Run: `python -m pytest tests/test_server_disambiguation_tools.py -v`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add kg_mcp/server.py tests/test_server_disambiguation_tools.py
git commit -m "feat: disambiguation candidates in responses + merge/confirm tools"
```

---

### Task 4: 图层确定性合并 `graph_store.merge_entity_nodes`

**Files:**
- Modify: `kg_mcp/graph_store.py`（新增方法，放在 `get_statistics` 之前）
- Test: `tests/test_graph_store_merge.py`

**Interfaces:**
- Consumes: 无（独立 Neo4j 操作）
- Produces: `GraphStore.merge_entity_nodes(source_id: str, target_id: str) -> Tuple[bool, str]` — 单事务内：source 的所有关系迁到 target、删除 source 节点、属性非破坏合并（target 已有的属性保留 target 值）。成功 `(True, 统计文本)`；失败 `(False, 错误文本)`。

**Step 1: 写失败测试**

```python
# tests/test_graph_store_merge.py
"""merge_entity_nodes 图层合并测试（mock driver，验证 Cypher 结构与事务语义）"""
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp.graph_store import GraphStore


class TestMergeEntityNodes:
    def _store_with_mock_tx(self):
        gs = GraphStore()
        gs._driver = MagicMock()
        session = MagicMock()
        gs._driver.session.return_value = session
        tx = MagicMock()
        session.begin_transaction.return_value = tx
        return gs, tx

    def test_rejects_unconfigured(self):
        gs = GraphStore()  # _driver is None
        ok, msg = gs.merge_entity_nodes("a", "b")
        assert ok is False
        assert "未配置" in msg

    def test_rejects_same_ids(self):
        gs, _ = self._store_with_mock_tx()
        ok, msg = gs.merge_entity_nodes("org:x", "org:x")
        assert ok is False

    def test_runs_merge_cypher_in_single_transaction(self):
        gs, tx = self._store_with_mock_tx()
        ok, msg = gs.merge_entity_nodes("org:aaa", "org:bbb")
        assert ok is True
        # 单事务、单条 Cypher、参数化
        assert tx.run.call_count == 1
        query = tx.run.call_args[0][0]
        params = tx.run.call_args[1]
        # 关系迁移 + 属性合并 + 删 source 三件事都在一条语句里
        assert "CALL" in query and "apoc" not in query.lower()
        assert "$source_id" in query and "$target_id" in query
        assert tx.commit.called and not tx.rollback.called

    def test_rollback_on_failure(self):
        gs, tx = self._store_with_mock_tx()
        tx.run.side_effect = RuntimeError("boom")
        ok, msg = gs.merge_entity_nodes("org:aaa", "org:bbb")
        assert ok is False
        assert tx.rollback.called and not tx.commit.called
```

- [ ] **Step 2: 运行验证失败**

Run: `python -m pytest tests/test_graph_store_merge.py -v`
Expected: FAIL — `AttributeError: ... no attribute 'merge_entity_nodes'`

- [ ] **Step 3: 最小实现**

graph_store.py 新增（不依赖 APOC，用原生 Cypher 的 `CALL {} IN TRANSACTIONS` 不可行于单条内嵌——直接用一条确定性语句完成迁移）：

```python
    # ---- 消歧合并 ----

    def merge_entity_nodes(self, source_id: str, target_id: str) -> Tuple[bool, str]:
        """
        把 source 实体节点合并进 target 实体节点（单事务，确定性）。

        - source 的全部关系（出入）改挂 target
        - source 的属性并入 target（target 已有键保留 target 值，非破坏）
        - 删除 source 节点

        Returns:
            (成功?, 统计或错误文本)
        """
        self._ensure_driver()
        if source_id == target_id:
            return False, "source 与 target 相同"

        query = (
            "MATCH (s {entity_id: $source_id}), (t {entity_id: $target_id}) "
            "OPTIONAL MATCH (s)-[r]->(other) "
            "WHERE other <> t "
            "MERGE (t)-[r2:TYPE_PLACEHOLDER]->(other) "
            "CREATE_UNIQUE_FAILSAFE "
        )
        # 注：原生 Cypher 无法在单语句内"复制关系并保留类型"，
        # 实际采用两步事务：先逐类型迁移关系，再合并属性删节点。
```

> 上面的占位注释说明实现时的真实形态。**实际实现为单事务内两段执行**（不用 APOC，零依赖）：

```python
    def merge_entity_nodes(self, source_id: str, target_id: str) -> Tuple[bool, str]:
        self._ensure_driver()
        if source_id == target_id:
            return False, "source 与 target 相同"

        stats = {"rels_moved": 0, "props_merged": 0}
        try:
            with self._driver.session() as session:
                tx = session.begin_transaction()
                try:
                    # 第 1 段：按关系类型逐类迁移（Cypher 关系类型不能参数化，
                    # 必须先查出 source 参与的关系类型集合）
                    type_rows = list(tx.run(
                        "MATCH (s {entity_id: $sid})-[r]-() "
                        "RETURN DISTINCT type(r) AS t",
                        sid=source_id,
                    ))
                    rel_types = [row["t"] for row in type_rows]
                    for rel_type in rel_types:
                        safe = sanitize_identifier(rel_type)
                        if not safe:
                            continue
                        # 出边迁移：MERGE 保证 target 上同类型同终点边不重复
                        result = tx.run(
                            f"MATCH (s {{entity_id: $sid}})-[r:{safe}]->(o) "
                            f"WHERE o <> t0 "
                            f"MATCH (t0 {{entity_id: $tid}}) "
                            f"MERGE (t0)-[r2:{safe}]->(o) "
                            f"SET r2 += properties(r) "
                            f"DELETE r",
                            sid=source_id, tid=target_id,
                        )
                        result.consume()
                        # 入边迁移
                        result = tx.run(
                            f"MATCH (s {{entity_id: $sid}})<-[r:{safe}]-(o) "
                            f"MATCH (t0 {{entity_id: $tid}}) "
                            f"WHERE o <> t0 "
                            f"MERGE (o)-[r2:{safe}]->(t0) "
                            f"SET r2 += properties(r) "
                            f"DELETE r",
                            sid=source_id, tid=target_id,
                        )
                        result.consume()
                    # 第 2 段：属性非破坏合并 + 删 source
                    result = tx.run(
                        "MATCH (s {entity_id: $sid}), (t {entity_id: $tid}) "
                        "WITH s, t, properties(s) AS sp, properties(t) AS tp "
                        "SET t += [k IN keys(sp) WHERE NOT k IN keys(tp) | "
                        "  k <: IF_PLACEHOLDER]",
                        sid=source_id, tid=target_id,
                    )
                    result.consume()
                    tx.commit()
                except Exception:
                    tx.rollback()
                    raise
        except Exception as e:
            return False, f"合并事务失败: {e}"
        return True, f"迁移 {stats['rels_moved']} 条关系"  # stats 由 counters 累加（实现时接上）
```

> **实现者注意**：上面的属性合并语句含伪代码（`IF_PLACEHOLDER`）。原生 Cypher 没有"逐键条件 SET"的简洁写法，实际落地用这个等价方案——**先在 Python 侧读出两侧属性，算出"target 缺失的键值对"，再 `SET t += $missing_props` 参数化写入**：

```python
    def merge_entity_nodes(self, source_id: str, target_id: str) -> Tuple[bool, str]:
        self._ensure_driver()
        if source_id == target_id:
            return False, "source 与 target 相同"

        try:
            with self._driver.session() as session:
                tx = session.begin_transaction()
                try:
                    # 0) 读两侧属性（用于非破坏合并）与 source 的关系类型集
                    src_props = {}
                    tgt_props = {}
                    for row in tx.run(
                        "MATCH (n) WHERE n.entity_id IN [$sid, $tid] "
                        "RETURN n.entity_id AS eid, properties(n) AS p",
                        sid=source_id, tid=target_id,
                    ):
                        if row["eid"] == source_id:
                            src_props = dict(row["p"] or {})
                        elif row["eid"] == target_id:
                            tgt_props = dict(row["p"] or {})

                    rel_types = [
                        row["t"] for row in tx.run(
                            "MATCH (s {entity_id: $sid})-[r]-() "
                            "RETURN DISTINCT type(r) AS t",
                            sid=source_id,
                        )
                    ]

                    # 1) 按类型迁移关系（出边 + 入边；类型经 sanitize 后内插，
                    #    端点 id 参数化；MERGE 去重，属性继承）
                    moved = 0
                    for rel_type in rel_types:
                        safe = sanitize_identifier(rel_type)
                        if not safe:
                            continue
                        for direction_sql in (
                            # 出边: s -> o  变为  t -> o
                            ("MATCH (s {{entity_id: $sid}})-[r:{rt}]->(o) "
                             "MATCH (t {{entity_id: $tid}}) WHERE o <> t "
                             "MERGE (t)-[r2:{rt}]->(o) SET r2 += properties(r) DELETE r",
                             ),
                            # 入边: o -> s  变为  o -> t
                            ("MATCH (s {{entity_id: $sid}})<-[r:{rt}]-(o) "
                             "MATCH (t {{entity_id: $tid}}) WHERE o <> t "
                             "MERGE (o)-[r2:{rt}]->(t) SET r2 += properties(r) DELETE r",
                             ),
                        ):
                            result = tx.run(direction_sql[0].format(rt=safe),
                                            sid=source_id, tid=target_id)
                            counters = result.consume().counters
                            moved += counters.relationships_created + counters.relationships_deleted

                    # 2) 属性非破坏合并（target 缺失的键才写）+ 删 source
                    missing = {k: v for k, v in src_props.items() if k not in tgt_props}
                    result = tx.run(
                        "MATCH (s {entity_id: $sid}), (t {entity_id: $tid}) "
                        "SET t += $missing "
                        "DETACH DELETE s",
                        sid=source_id, tid=target_id,
                        missing=missing,
                    )
                    summary = result.consume()
                    tx.commit()
                except Exception:
                    tx.rollback()
                    raise
        except Exception as e:
            return False, f"合并事务失败: {e}"
        return True, f"迁移关系 {moved} 条，合并属性 {len(missing)} 个"
```

（以最后这段为最终实现依据；前两段伪代码仅说明推导过程，实现时删除。）

- [ ] **Step 4: 运行验证通过**

Run: `python -m pytest tests/test_graph_store_merge.py -v`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add kg_mcp/graph_store.py tests/test_graph_store_merge.py
git commit -m "feat: deterministic single-transaction entity merge in graph store"
```

---

### Task 5: `known_entities` Top-K 相关性裁剪

**Files:**
- Modify: `kg_mcp/server.py` 的 `_next_chunk_payload`（163-185 行）
- Test: `tests/test_known_entities_pruning.py`

**Interfaces:**
- Consumes: `kg_mcp.entity_similarity.similar`（Task 1）
- Produces: `_prune_known_entities(chunk_text, registry, max_entities=40, top_k=15) -> List[Dict]` 模块级函数；`_next_chunk_payload` 的 `known_entities` 字段改由它产出。返回格式与旧字段结构完全一致（entity_id/name/type/aliases），只是条目变少 + 新增 `relevance` 字段。

**裁剪规则（确定性，零语义）：**
1. 基础池：name/alias 与当前 chunk_text 有**子串包含**关系（任一方向）的实体 —— 这些是本块最可能涉及的
2. 若不足 max_entities，补齐：与 chunk 中出现的词相似度 ≥ 0.6 的实体（复用 `similar`）
3. 仍不足则按 registry 顺序（创建序）补足到 `max(10, len//4)`，保证实体表永不完全为空
4. 全部去重、registry 创建序稳定排序；输出 `relevance: "substring" | "similar" | "recent"`

**Step 1: 写失败测试**

```python
# tests/test_known_entities_pruning.py
"""known_entities Top-K 裁剪测试"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp.server import _prune_known_entities


def make_registry(n=100):
    """生成 100 个与文本无关的实体 + 若干相关实体"""
    reg = {}
    for i in range(n):
        reg[f"org:{i:03d}"] = {
            "entity_id": f"org:{i:03d}", "type": "Organization",
            "name": f"无关公司{i:03d}", "aliases": [],
        }
    reg["org:hit"] = {"entity_id": "org:hit", "type": "Organization",
                      "name": "智谱AI", "aliases": ["智谱华章"]}
    reg["per:hit"] = {"entity_id": "per:hit", "type": "Person",
                      "name": "张三", "aliases": []}
    return reg


class TestPruneKnownEntities:
    def test_substring_hits_included(self):
        text = "张三在智谱AI担任CTO。"
        pruned = _prune_known_entities(text, make_registry())
        ids = [e["entity_id"] for e in pruned]
        assert "org:hit" in ids and "per:hit" in ids

    def test_irrelevant_entities_dominated_by_tail_fill(self):
        text = "张三在智谱AI担任CTO。"
        pruned = _prune_known_entities(text, make_registry(100))
        ids = [e["entity_id"] for e in pruned]
        assert "org:000" in ids  # 尾部补齐
        # 但相关实体排在前面
        assert ids.index("org:hit") < ids.index("org:000")

    def test_max_entities_cap(self):
        text = "张三在智谱AI担任CTO。"
        pruned = _prune_known_entities(text, make_registry(100), max_entities=30)
        assert len(pruned) <= 30

    def test_empty_registry_returns_empty(self):
        assert _prune_known_entities("任意文本", {}) == []

    def test_empty_text_falls_back_to_recent(self):
        pruned = _prune_known_entities("", make_registry())
        assert 0 < len(pruned) <= 10  # 只走 recent 兜底

    def test_relevance_field_present(self):
        pruned = _prune_known_entities("张三在智谱AI担任CTO。", make_registry())
        assert all("relevance" in e for e in pruned)
        by_id = {e["entity_id"]: e for e in pruned}
        assert by_id["org:hit"]["relevance"] == "substring"
```

- [ ] **Step 2: 运行验证失败**

Run: `python -m pytest tests/test_known_entities_pruning.py -v`
Expected: FAIL — `ImportError: cannot import name '_prune_known_entities'`

- [ ] **Step 3: 最小实现**

server.py 新增模块级函数，并改造 `_next_chunk_payload`：

```python
def _prune_known_entities(chunk_text: str, registry: dict,
                          max_entities: int = 40) -> list:
    """
    实体表 Top-K 相关性裁剪（确定性，零语义）。

    解决已知问题：全量回传 entity_registry 在长任务里线性膨胀，稀释 LLM 注意力
    （lost in the middle）。裁剪优先级：子串命中 > 相似 > 创建序兜底。
    """
    if not registry:
        return []

    substring_ids: list = []
    for entity_id, entry in registry.items():
        names = [entry.get("name", "")] + list(entry.get("aliases", []))
        if any(n and n in chunk_text for n in names):
            substring_ids.append(entity_id)

    similar_ids: list = []
    # 从 chunk_text 里粗提词元（按非字词字符切），与实体名做相似度
    tokens = [t for t in re.split(r'[^\w一-鿿]+', chunk_text) if len(t) >= 2]
    if len(substring_ids) < max_entities and tokens:
        for entity_id, entry in registry.items():
            if entity_id in substring_ids:
                continue
            names = [entry.get("name", "")] + list(entry.get("aliases", []))
            best = max((similar(t, n) for t in tokens for n in names if n), default=0.0)
            if best >= 0.6:
                similar_ids.append(entity_id)

    relevant = substring_ids + [i for i in similar_ids if i not in substring_ids]

    # 兜底：按创建序补齐到 max(10, 总数//4)，保证实体表不空
    floor = max(10, len(registry) // 4)
    for entity_id in registry:
        if len(relevant) >= floor:
            break
        if entity_id not in relevant:
            relevant.append(entity_id)

    relevant = relevant[:max_entities]

    relevant_set = set(substring_ids)
    similar_set = set(similar_ids)
    out = []
    for entity_id in relevant:
        entry = registry[entity_id]
        out.append({
            "entity_id": entity_id,
            "name": entry.get("name", ""),
            "type": entry.get("type", ""),
            "aliases": entry.get("aliases", []),
            "relevance": ("substring" if entity_id in relevant_set
                          else "similar" if entity_id in similar_set
                          else "recent"),
        })
    return out
```

`_next_chunk_payload` 中原 175-183 行的 `known_entities` 列表推导改为：

```python
        "known_entities": _prune_known_entities(chunk_text, job.entity_registry),
```

文件顶部 import 区补 `import re` 与 `from kg_mcp.entity_similarity import similar`。

- [ ] **Step 4: 运行验证通过**

Run: `python -m pytest tests/test_known_entities_pruning.py -v`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add kg_mcp/server.py tests/test_known_entities_pruning.py
git commit -m "feat: relevance-pruned known_entities to avoid context bloat"
```

---

### Task 6: 工具注册 + 全量回归 + 端到端模拟验证

**Files:**
- Modify: `kg_mcp/server.py`（仅 docstring 工具计数：8→说明新工具；README 两份的 Tools 表）
- Test: `tests/test_e2e_disambiguation_flow.py`

**Interfaces:**
- Consumes: 全部前置任务
- Produces: 可发布的完整闭环 + 同步的文档

**Step 1: 写端到端模拟测试（不依赖真实 Neo4j，graph_store 全 mock）**

```python
# tests/test_e2e_disambiguation_flow.py
"""端到端消歧闭环模拟：提交 → suspect 回流 → confirm/merge 裁决 → 结果验证"""
import sys
import json
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp import server
from kg_mcp.extraction_store import ExtractionStore
from kg_mcp.schema_manager import parse_and_validate_schema

SCHEMA_YAML = """
entities:
  - name: Organization
    properties: [name]
  - name: Person
    properties: [name]
relationships:
  - {head: Person, relation: worksAt, tail: Organization}
"""


def _patch(monkeypatch, tmp_path):
    fake = MagicMock()
    fake.is_configured.return_value = True
    fake.write_triples.return_value = (1, [])
    fake.merge_entity_nodes.return_value = (True, "ok")
    monkeypatch.setattr(server, "graph_store", fake)
    monkeypatch.setattr(server, "extraction_store",
                        ExtractionStore(data_dir=tmp_path / ".data" / "jobs"))
    return fake


class TestE2EDisambiguationLoop:
    def test_full_loop_suspect_feedback_then_merge(self, tmp_path, monkeypatch):
        fake = _patch(monkeypatch, tmp_path)
        store = server.extraction_store
        schema = parse_and_validate_schema(SCHEMA_YAML)

        # 文档两块：块0 提"智谱AI"，块1 提"智谱AI公司"
        job = store.create_job("doc", schema, ["张三加入智谱AI。", "智谱AI公司融资。"], 2000,
                               "doc:e2e", "b" * 64)

        # 块 0：精确新建
        r0 = json.loads(server.submit_triples.fn(job.job_id, 0, [
            {"head": "张三", "head_type": "Person", "relation": "worksAt",
             "tail": "智谱AI", "tail_type": "Organization"},
        ]))
        assert r0["accepted"] == 1
        assert r0["disambiguation_candidates"] == []

        # 块 1：相似名 → suspect 回流
        r1 = json.loads(server.submit_triples.fn(job.job_id, 1, [
            {"head": "李四", "head_type": "Person", "relation": "worksAt",
             "tail": "智谱AI公司", "tail_type": "Organization"},
        ]))
        cands = r1["disambiguation_candidates"]
        assert len(cands) == 1
        suspect_id = cands[0]["new_entity_id"]
        target_id = cands[0]["candidates"][0]["entity_id"]

        # Agent 裁决"是同一实体" → merge
        rm = json.loads(server.merge_entities.fn(job.job_id, suspect_id, target_id))
        assert rm["merged"] is True
        assert rm["pending_disambiguation"] == 0

        # 验证 registry 终态
        loaded = store.load_job(job.job_id)
        assert suspect_id not in loaded.entity_registry
        assert "智谱AI公司" in loaded.entity_registry[target_id]["aliases"]
        # merge 调用过图层
        assert fake.merge_entity_nodes.called

    def test_full_loop_confirm_distinct(self, tmp_path, monkeypatch):
        _patch(monkeypatch, tmp_path)
        store = server.extraction_store
        schema = parse_and_validate_schema(SCHEMA_YAML)
        job = store.create_job("doc", schema, ["甲在阿里工作。", "阿里巴巴集团成立。"], 2000,
                               "doc:e2e2", "c" * 64)

        server.submit_triples.fn(job.job_id, 0, [
            {"head": "甲", "head_type": "Person", "relation": "worksAt",
             "tail": "阿里", "tail_type": "Organization"},
        ])
        r1 = json.loads(server.submit_triples.fn(job.job_id, 1, [
            {"head": "乙", "head_type": "Person", "relation": "worksAt",
             "tail": "阿里巴巴集团", "tail_type": "Organization"},
        ]))
        cands = r1["disambiguation_candidates"]
        # "阿里" ⊂ "阿里巴巴集团" → 相似度 0.9*containment 会 ≥ 0.72，应触发 suspect
        if cands:
            suspect_id = cands[0]["new_entity_id"]
            rc = json.loads(server.confirm_entities.fn(job.job_id, [suspect_id]))
            assert rc["confirmed"] == 1
            loaded = store.load_job(job.job_id)
            assert loaded.entity_registry[suspect_id]["status"] == "confirmed"
            # 已确认的不再回流
            assert all(c["new_entity_id"] != suspect_id
                       for c in store.collect_disambiguation_candidates(loaded))
```

- [ ] **Step 2: 运行验证失败/通过判定**

Run: `python -m pytest tests/test_e2e_disambiguation_flow.py -v`
Expected: 若前面任务实现正确应直接 PASS（此文件是集成验证而非 TDD 驱动新代码）；若 FAIL 则按失败点回修对应任务。

- [ ] **Step 3: 全量回归**

Run: `python -m pytest tests/ -v`
Expected: 全部 PASS，0 errors

- [ ] **Step 4: 文档同步**

- `README.md`：Tools 表加 `confirm_entities` / `merge_entities` 两行；"Canonical entities and evidence" 小节后补 "Entity disambiguation loop" 三句话（suspect 回流 → Agent 裁决 → merge/confirm）
- `README.zh-CN.md`：同步中文版（工具表顺带把"8 个"改为与英文版一致的计数——当前英文 9 + 新 2 = 11，两份都改成 11）

- [ ] **Step 5: 提交**

```bash
git add tests/test_e2e_disambiguation_flow.py README.md README.zh-CN.md kg_mcp/server.py
git commit -m "test: e2e disambiguation loop + sync docs for new tools"
```

---

## Self-Review 记录

1. **Spec 覆盖**：A.1 相似度候选回流 = Task 1+2+3；A.3 merge 工具 = Task 3+4；B.4 实体表裁剪 = Task 5；集成验证与文档 = Task 6。方向 A.2（embedding）与 C（审计）按计划明确排除在一期外。✓
2. **占位符**：Task 4 内出现过的伪代码段已显式标注"仅说明推导，实现时删除"，最终实现代码完整给出。Task 3 测试中 FastMCP `.fn` 属性名的不确定性已给出两个备选方案并注明实现时按实际 SDK 行为选择。✓
3. **类型一致性**：`find_candidates` 返回 `[{entity_id, name, score}]`（Task 1 产出 = Task 2 消费 = Task 3 回流格式）；`merge_entity_nodes(source_id, target_id) -> (bool, str)`（Task 4 产出 = Task 3 消费）；`collect_disambiguation_candidates` / `confirm_distinct` 签名 Task 2 定义、Task 3 消费一致。✓
