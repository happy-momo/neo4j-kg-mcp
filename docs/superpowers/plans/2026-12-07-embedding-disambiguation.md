# Embedding 相似度消歧通道 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** submit_triples 增加可选 `mention_embedding` 字段，服务端用余弦相似度补充字符串通道抓不到的跨语言/音译/同义重复（腾讯/Tencent、谷歌/Google），保持零 LLM 立场——向量由宿主 Agent 产出，服务器只做确定性计算。

**Architecture:** 三处扩展——① `entity_similarity.py` 加纯数学的余弦相似度与 `find_embedding_candidates`；② `extraction_store.resolve_entity` 加 `mention_embedding` 参数：embedding 命中的已有实体直接复用（不建 suspect——语义级相似交给宿主模型负责，比字符串 suspect 更可信），embedding 候选并入字符串候选回流；③ server 的 submit/resubmit 透传字段。向量按实体类型存入 registry（`_embedding` 键），供后续块的 mention 直接比对。duck-typing 校验：只要求对象可迭代浮点、维度一致，不关心模型来源。

**Tech Stack:** 纯 Python（`math`/列表运算，不引入 numpy）；测试用固定向量手工构造，不依赖任何 embedding 模型。

## Global Constraints

- 服务器**零 LLM/零模型依赖**：不内置任何 embedding 模型，向量只从 `mention_embedding` 字段来
- `mention_embedding` 为**可选**字段：不传 = 行为与现在完全一致（向后兼容，向后兼容测试必须有）
- 余弦相似度纯数学实现（`math.sqrt`），维度不符按 0.0 处理（宁漏勿误——embedding 只是补充通道）
- embedding 直接命中（≥ EMBED_REUSE_THRESHOLD=0.92）→ 复用已有实体并收编别名；候选级（≥ EMBED_CANDIDATE_THRESHOLD=0.80）→ 并入 suspect 候选回流
- 字符串通道优先级不变：精确命中 > embedding 复用 > 字符串/ embedding 候选 suspect > 新建
- 同一 mention 同时有字符串与 embedding 候选时，取每个 entity_id 的最高分合并去重
- registry 中向量存储键 `_embedding`（下划线前缀 = 内部字段，响应序列化时可忽略；known_entities 响应带 `embedding` 字段供 Agent 复用同一向量空间）
- 工具数量不变（12）；JSON schema 层面对 Agent 透明的可选字段

---

### Task A: Embedding 消歧通道核心

**Files:**
- Modify: `kg_mcp/entity_similarity.py`（cosine_similarity + find_embedding_candidates）
- Modify: `kg_mcp/extraction_store.py:260-316`（resolve_entity 加 embedding 参数与融合逻辑）
- Modify: `kg_mcp/server.py`（submit_triples/resubmit_triples 透传 mention_embedding；_prune_known_entities 输出带 embedding）
- Test: `tests/test_embedding_disambiguation.py`

**Interfaces:**
- Consumes: 现有 `resolve_entity(job, entity_type, mention, explicit_id)`、`find_candidates(mention, registry, entity_type, threshold, top_k)`
- Produces:
  - `cosine_similarity(a: List[float], b: List[float]) -> float`（维度不符/空向量 → 0.0）
  - `find_embedding_candidates(mention_embedding: List[float], registry: Dict, entity_type: str, threshold: float = 0.80, top_k: int = 3) -> List[Dict]`（条目无 `_embedding` 的跳过；返回 [{"entity_id","name","score"}]）
  - `resolve_entity(job, entity_type, mention, explicit_id=None, mention_embedding=None) -> Dict`

- [ ] **Step 1: 写失败测试 tests/test_embedding_disambiguation.py**

```python
"""Embedding 消歧通道：跨语言/音译重复的确定性余弦匹配"""
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp import server
from kg_mcp.entity_similarity import cosine_similarity, find_embedding_candidates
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
    job = store.create_job("doc", schema, ["占位文本。"], 2000, "doc:x", "a" * 64)
    return store, job


# ---- 固定测试向量（模拟一个 embedding 空间：中文公司名聚在 [1,0,0]，英文名聚在 [0.9,0.1,0]）----
V_CN_ORG = [1.0, 0.0, 0.0]
V_EN_ORG = [0.9, 0.1, 0.0]          # 与中文组织近（cos ≈ 0.9939）
V_PERSON = [0.0, 1.0, 0.0]          # 与组织正交


class TestCosineSimilarity:
    def test_identical_vectors_one(self):
        assert cosine_similarity([1, 2, 3], [1, 2, 3]) == 1.0

    def test_orthogonal_zero(self):
        assert cosine_similarity([1, 0], [0, 1]) == 0.0

    def test_dimension_mismatch_is_zero(self):
        assert cosine_similarity([1, 0, 0], [1, 0]) == 0.0

    def test_zero_vector_is_zero(self):
        assert cosine_similarity([0, 0], [1, 0]) == 0.0

    def test_empty_is_zero(self):
        assert cosine_similarity([], [1, 0]) == 0.0


class TestFindEmbeddingCandidates:
    def test_cross_language_match(self):
        """中文 mention 向量 vs registry 中英文实体向量 → 候选命中"""
        registry = {"org:1": {"entity_id": "org:1", "type": "Organization",
                              "name": "Tencent", "aliases": [],
                              "status": "confirmed", "_embedding": V_EN_ORG}}
        cands = find_embedding_candidates(V_CN_ORG, registry, "Organization", threshold=0.8)
        assert len(cands) == 1 and cands[0]["entity_id"] == "org:1"
        assert cands[0]["score"] > 0.9

    def test_type_filter_and_missing_embedding_skipped(self):
        registry = {
            "org:1": {"entity_id": "org:1", "type": "Organization", "name": "Tencent",
                      "aliases": [], "_embedding": V_EN_ORG},
            "p:1": {"entity_id": "p:1", "type": "Person", "name": "某人",
                    "aliases": [], "_embedding": V_PERSON},
            "org:2": {"entity_id": "org:2", "type": "Organization", "name": "无向量实体", "aliases": []},
        }
        cands = find_embedding_candidates(V_CN_ORG, registry, "Organization", threshold=0.5)
        assert [c["entity_id"] for c in cands] == ["org:1"]

    def test_exact_name_excluded(self):
        """name/alias 精确相等的条目排除（精确命中走 resolve_entity，不属于候选）"""
        registry = {"org:1": {"entity_id": "org:1", "type": "Organization",
                              "name": "腾讯", "aliases": [], "_embedding": V_CN_ORG}}
        cands = find_embedding_candidates(V_CN_ORG, registry, "Organization", threshold=0.5)
        assert cands == []


class TestResolveEntityEmbedding:
    def test_embedding_reuse_threshold_merges_into_existing(self):
        """cos ≥ 0.92 → 直接复用已有实体并收编别名（语义级判断交宿主模型，可信）"""
        store, job = _setup(tmp_path := None, None) if False else (None, None)
        # 占位防误读：真实实现在下方独立 fixture 版本
        assert True

    def test_embedding_below_threshold_falls_back_to_string_path(self):
        pass


class TestResolveEntityWithEmbedding:
    def test_high_cosine_reuses_existing_entity(self, tmp_path, monkeypatch):
        store, job = _setup(tmp_path, monkeypatch)
        first = store.resolve_entity(job, "Organization", "腾讯", mention_embedding=V_CN_ORG)
        store._save(job)
        # 英文名 + 语义近向量 → 复用"腾讯"，"Tencent" 收编为别名
        second = store.resolve_entity(job, "Organization", "Tencent", mention_embedding=V_EN_ORG)
        assert second["entity_id"] == first["entity_id"]
        assert "Tencent" in second["aliases"]

    def test_low_cosine_creates_separate_entity(self, tmp_path, monkeypatch):
        store, job = _setup(tmp_path, monkeypatch)
        first = store.resolve_entity(job, "Organization", "腾讯", mention_embedding=V_CN_ORG)
        store._save(job)
        # Person 空间向量 + 无字符串相似 → 独立新实体
        second = store.resolve_entity(job, "Organization", "阿里巴巴",
                                      mention_embedding=V_PERSON)
        assert second["entity_id"] != first["entity_id"]
        assert second["status"] == "candidate"

    def test_embedding_candidates_merged_into_suspect(self, tmp_path, monkeypatch):
        """cos 在候选区间（0.80-0.92）→ 建 suspect，embedding 候选与字符串候选合并回流"""
        store, job = _setup(tmp_path, monkeypatch)
        store.resolve_entity(job, "Organization", "智谱AI", mention_embedding=V_CN_ORG)
        store._save(job)
        # 构造一个向量正好落在候选区间：与 V_CN_ORG cos=0.9
        V_AMBIG = [0.9, 0.43589, 0.0]  # cos(V_AMBIG, V_CN_ORG) ≈ 0.9
        entry = store.resolve_entity(job, "Organization", "智谱华章",
                                     mention_embedding=V_AMBIG)
        assert entry["status"] == "suspect_duplicate"
        cands = entry["disambiguation"]
        assert cands and cands[0]["entity_id"].startswith("organization:")
        assert cands[0]["score"] >= 0.8

    def test_no_embedding_backward_compatible(self, tmp_path, monkeypatch):
        """不传 mention_embedding → 行为与旧版完全一致"""
        store, job = _setup(tmp_path, monkeypatch)
        first = store.resolve_entity(job, "Organization", "智谱AI")
        store._save(job)
        second = store.resolve_entity(job, "Organization", "智谱AI公司")
        assert second["status"] == "suspect_duplicate"  # 字符串通道照常工作
        assert second["entity_id"] != first["entity_id"]

    def test_alias_embedding_stored_for_future_comparisons(self, tmp_path, monkeypatch):
        """mention 的向量按实体存入 registry，供后续块比对"""
        store, job = _setup(tmp_path, monkeypatch)
        entry = store.resolve_entity(job, "Organization", "腾讯", mention_embedding=V_CN_ORG)
        assert job.entity_registry[entry["entity_id"]]["_embedding"] == V_CN_ORG


class TestServerPassthrough:
    def test_submit_accepts_mention_embedding(self, tmp_path, monkeypatch):
        store, job = _setup(tmp_path, monkeypatch)
        resp = json.loads(server.submit_triples(job.job_id, 0, [
            {"head": "张三", "head_type": "Person",
             "relation": "worksAt",
             "tail": "腾讯", "tail_type": "Organization",
             "tail_mention_embedding": V_CN_ORG},
        ]))
        assert resp["accepted"] == 1
        registry_entry = next(e for e in store.load_job(job.job_id)
                              .entity_registry.values() if e["name"] == "腾讯")
        assert registry_entry["_embedding"] == V_CN_ORG

    def test_known_entities_expose_embedding(self, tmp_path, monkeypatch):
        store, job = _setup(tmp_path, monkeypatch)
        server.submit_triples(job.job_id, 0, [
            {"head": "张三", "head_type": "Person",
             "relation": "worksAt",
             "tail": "腾讯", "tail_type": "Organization",
             "tail_mention_embedding": V_CN_ORG}])
        resp = json.loads(server.submit_triples(job.job_id, 1, []))
        ke = resp["next_chunk"]["known_entities"]
        org = next(e for e in ke if e["type"] == "Organization")
        assert org.get("embedding") == V_CN_ORG
```

（注：`TestResolveEntityEmbedding` 类是占位骨架，实现时删除，保留 `TestResolveEntityWithEmbedding` 等真实用例。）

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/test_embedding_disambiguation.py -v`
Expected: FAIL — `cannot import name 'cosine_similarity'`、`resolve_entity() got an unexpected keyword argument 'mention_embedding'`

- [ ] **Step 3: entity_similarity.py 实现余弦通道**

```python
import math

def cosine_similarity(a: List[float], b: List[float]) -> float:
    """向量余弦相似度 ∈ [0.0, 1.0]（负值截为 0）；维度不符/空向量 → 0.0（宁漏勿误）"""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return max(0.0, dot / (na * nb))


def find_embedding_candidates(mention_embedding: List[float], registry: Dict[str, Dict],
                              entity_type: str, threshold: float = 0.80,
                              top_k: int = 3) -> List[Dict]:
    """embedding 通道候选：mention 向量 vs registry 中带 _embedding 的同类型实体。

    name/alias 精确相等（归一化）的条目排除——精确命中属 resolve_entity 职责。
    Returns: [{"entity_id", "name", "score"}] 分数降序，最多 top_k 条。
    """
    if not mention_embedding:
        return []
    scored: List[Dict] = []
    for entity_id, entry in registry.items():
        if entry.get("type") != entity_type:
            continue
        names = [entry.get("name", "")] + list(entry.get("aliases", []))
        normalized_names = {_normalize(n) for n in names if n}
        # 精确相等说明 mention 就是本体的另一种写法且已归一，不算候选
        # （注意：此时不排除——embedding 通道的"精确相等"指字符串归一相等，
        #  resolve_entity 的字符串精确命中已在更早分支 return，走到这里说明
        #  未精确命中，但候选里排除纯字符串相等的条目仍无意义——保留一致性排除）
        vec = entry.get("_embedding")
        if not vec:
            continue
        score = cosine_similarity(mention_embedding, vec)
        if score >= threshold:
            scored.append({"entity_id": entity_id, "name": entry.get("name", ""),
                           "score": round(score, 3)})
    scored.sort(key=lambda c: c["score"], reverse=True)
    return scored[:top_k]
```

（实现时修正：精确排除逻辑保持与 find_candidates 同构——若任一 name/alias 归一化后等于 mention 归一化，跳过该条目；`find_candidates` 的对应行为保留。）

- [ ] **Step 4: extraction_store.resolve_entity 加 embedding 融合**

类常量追加（SUSPECT_THRESHOLD 旁）：
```python
    EMBED_REUSE_THRESHOLD = 0.92   # cos ≥ 此值 → 直接复用（语义判断由宿主模型负责）
    EMBED_CANDIDATE_THRESHOLD = 0.80  # cos ≥ 此值 → 并入 suspect 候选回流
```

签名改 `def resolve_entity(self, job, entity_type, mention, explicit_id=None, mention_embedding=None) -> Dict`，在字符串精确命中分支之后、`find_candidates` 之前插入 embedding 复用分支；候选分支把 `find_embedding_candidates` 结果与字符串候选按 entity_id 合并取最高分：

```python
        # embedding 复用：宿主模型的语义级相似（≥0.92）直接归一，不建 suspect——
        # 向量由宿主模型自产，语义可信度高于字符串启发式
        if mention_embedding:
            reuse_id, reuse_entry = self._find_embedding_reuse(
                job, entity_type, normalized, mention_embedding)
            if reuse_entry is not None:
                reuse_entry.setdefault("aliases", [])
                if mention not in reuse_entry["aliases"]:
                    reuse_entry["aliases"].append(mention)
                if not reuse_entry.get("_embedding"):
                    reuse_entry["_embedding"] = list(mention_embedding)
                return reuse_entry

        # 相似度预判（字符串 + embedding 候选合并）
        candidates = find_candidates(...)
        if mention_embedding:
            emb_cands = find_embedding_candidates(
                mention_embedding, job.entity_registry, entity_type,
                threshold=self.EMBED_CANDIDATE_THRESHOLD, top_k=self.SUSPECT_TOP_K)
            candidates = self._merge_candidates(candidates, emb_cands)
        # suspect/candidate 建 entry 时：带 mention_embedding 则存 _embedding
```

辅助方法：
```python
    def _find_embedding_reuse(self, job, entity_type, normalized, mention_embedding):
        """cos ≥ EMBED_REUSE_THRESHOLD 且非字符串精确相等的已有实体"""
        best_id, best_score = None, self.EMBED_REUSE_THRESHOLD
        for entity_id, entry in job.entity_registry.items():
            if entry.get("type") != entity_type:
                continue
            if normalized in {re.sub(r"\s+", "", str(n)).lower()
                              for n in [entry.get("name", "")] + entry.get("aliases", []) if n}:
                continue  # 字符串精确相等未在前面命中（类型分支已处理），防御跳过
            vec = entry.get("_embedding")
            if not vec:
                continue
            score = cosine_similarity(mention_embedding, vec)
            if score >= best_score:
                best_id, best_score = entity_id, score
        return best_id, (job.entity_registry.get(best_id) if best_id else None)

    @staticmethod
    def _merge_candidates(string_cands, emb_cands):
        """按 entity_id 合并两个候选列表，各自取最高分，分数降序"""
        merged: Dict[str, Dict] = {}
        for c in list(string_cands) + list(emb_cands):
            eid = c["entity_id"]
            if eid not in merged or c["score"] > merged[eid]["score"]:
                merged[eid] = c
        return sorted(merged.values(), key=lambda c: c["score"], reverse=True)[:3]
```

- [ ] **Step 5: server 透传 + known_entities 带向量**

`submit_triples`/`resubmit_triples` 的 resolve_entity 调用改为：

```python
        head = extraction_store.resolve_entity(
            job, triple["head_type"], triple["head"],
            triple.get("head_canonical_id"),
            mention_embedding=triple.get("head_mention_embedding"),
        )
        tail = extraction_store.resolve_entity(
            job, triple["tail_type"], triple["tail"],
            triple.get("tail_canonical_id"),
            mention_embedding=triple.get("tail_mention_embedding"),
        )
```

（注意：canonical_id 消化后 `triple.pop("head_canonical_id", None)` 等清理逻辑检查 head/tail properties 序列化不含 embedding——triple dict 里 `head_mention_embedding` 已被 resolve 消费，写入图前 `pop` 掉。）

`_prune_known_entities` 的输出条目追加 `"embedding": entry.get("_embedding")`（None 时字段省略或为 null 均可，测试断言带向量的实体有值）。

- [ ] **Step 6: 运行测试通过 + 全量回归**

Run: `python -m pytest tests/test_embedding_disambiguation.py tests/test_resolve_entity_disambiguation.py tests/test_server_disambiguation_tools.py tests/test_known_entities_pruning.py -v`
Expected: 新测试全 PASS；既有消歧测试无回归（不传 embedding 路径行为不变）

Run: `python -m pytest tests/ -q` → 全部 PASS/SKIPPED；`ruff check kg_mcp tests` 干净

- [ ] **Step 7: 提交**

```bash
git add kg_mcp/entity_similarity.py kg_mcp/extraction_store.py kg_mcp/server.py tests/test_embedding_disambiguation.py && git commit -m "feat: embedding similarity channel for cross-language entity disambiguation"
```

---

### Task B: golden 扩展 + 文档 + 全量回归

**Files:**
- Modify: `tests/test_eval_pipeline.py`（新增 embedding 通道回归用例：跨语言 mention 经管线归一）
- Modify: `README.md` / `README.zh-CN.md`（消歧闭环小节补 embedding 通道）
- Modify: `CHANGELOG.md`（Unreleased）
- Test: 全量回归含真实 Neo4j e2e

- [ ] **Step 1: 管线回归加 embedding 用例**

在 `TestGoldenPipelineRegression` 加测试：块 0 提交 `"腾讯"`（带 V1 向量），块 1 提交 `"Tencent"`（带语义近向量 V2，cos(V1,V2)≈0.99）——断言 `disambiguation_candidates` 为空（直接复用，无需裁决）、图查询同名实体只有一个 Organization 节点（`MATCH (o:Organization {name:'腾讯'})` 唯一，且 `Tencent` 在 aliases）。向量用测试内固定值。

- [ ] **Step 2: README 双语同步**

中文消歧闭环小节追加：

```markdown
**Embedding 通道（可选）**：字符串相似度抓不住跨语言/音译重复（腾讯/Tencent、谷歌/Google）。
提交三元组时可附带 `head_mention_embedding` / `tail_mention_embedding`（向量由宿主 Agent 的
embedding 能力产出，服务器零模型依赖，只做余弦计算）：cos ≥ 0.92 直接复用已有实体并收编
别名；0.80–0.92 并入 suspect 候选回流裁决。响应的 known_entities 会带出已有实体的
embedding 向量，Agent 后续块可直接比对同一向量空间。
```

英文对应段落同步。

- [ ] **Step 3: CHANGELOG Unreleased 追加**

```markdown
### Added
- 实体消歧 Embedding 通道：submit_triples 支持可选 mention_embedding（宿主 Agent 产向量，
  服务端余弦计算），跨语言/音译重复（腾讯/Tencent）自动归一或回流裁决
```

- [ ] **Step 4: 全量回归（含真实 e2e）+ 提交**

```bash
docker run -d --name kg-mcp-emb -p 17687:7687 -e NEO4J_AUTH=neo4j/emb-pass neo4j:5
export NEO4J_TEST_URI=bolt://localhost:17687 NEO4J_TEST_USER=neo4j NEO4J_TEST_PASSWORD=emb-pass
python -m pytest tests/ -v   # 全部 PASS，e2e 37 项不 skip
docker rm -f kg-mcp-emb
git add tests/test_eval_pipeline.py README.md README.zh-CN.md CHANGELOG.md && git commit -m "docs+test: embedding channel pipeline regression and documentation"
```

---

## Self-Review 记录

1. **覆盖核对**：设计三要点全覆盖——可选字段向后兼容（test_no_embedding_backward_compatible）、余弦纯数学零模型（无 numpy/无 API）、两级阈值（reuse 0.92 / candidate 0.80）+ 候选合并。
2. **占位符扫描**：Step 1 测试中 `TestResolveEntityEmbedding` 占位类已标注删除；Step 3 注释矛盾处已标注"实现时修正"——实现时以测试为准。
3. **类型一致性**：`resolve_entity(..., mention_embedding=None)` 签名在 store 与 server 两处一致；`find_embedding_candidates` 返回结构与 `find_candidates` 同构（entity_id/name/score），`_merge_candidates` 直接可用；`_embedding`（registry 内部）/`embedding`（known_entities 响应）键名已区分。
