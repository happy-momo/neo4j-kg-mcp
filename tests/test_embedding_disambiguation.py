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
    job = store.create_job("doc", schema, ["占位文本。", "第二块占位文本。"], 2000, "doc:x", "a" * 64)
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
        cands = find_embedding_candidates("腾讯", V_CN_ORG, registry, "Organization", threshold=0.8)
        assert len(cands) == 1 and cands[0]["entity_id"] == "org:1"
        assert cands[0]["score"] > 0.9

    def test_type_filter_and_missing_embedding_skipped(self):
        registry = {
            "org:1": {"entity_id": "org:1", "type": "Organization", "name": "Tencent",
                      "aliases": [], "_embedding": V_EN_ORG},
            "p:1": {"entity_id": "p:1", "type": "Person", "name": "某人",
                    "aliases": [], "_embedding": V_PERSON},
            "org:2": {"entity_id": "org:2", "type": "Organization", "name": "无向量实体",
                      "aliases": []},
        }
        cands = find_embedding_candidates("腾讯", V_CN_ORG, registry, "Organization", threshold=0.5)
        assert [c["entity_id"] for c in cands] == ["org:1"]

    def test_exact_name_excluded(self):
        """name/alias 精确相等（归一化）的条目排除——精确命中走 resolve_entity"""
        registry = {"org:1": {"entity_id": "org:1", "type": "Organization",
                              "name": "腾讯", "aliases": [], "_embedding": V_CN_ORG}}
        cands = find_embedding_candidates("腾讯", V_CN_ORG, registry, "Organization", threshold=0.5)
        assert cands == []

    def test_empty_mention_vector_returns_empty(self):
        registry = {"org:1": {"entity_id": "org:1", "type": "Organization",
                              "name": "Tencent", "aliases": [], "_embedding": V_EN_ORG}}
        assert find_embedding_candidates("腾讯", [], registry, "Organization") == []


class TestResolveEntityWithEmbedding:
    def test_high_cosine_reuses_existing_entity(self, tmp_path, monkeypatch):
        """cos ≥ 0.92 → 直接复用已有实体并收编别名（语义级判断交宿主模型，可信）"""
        store, job = _setup(tmp_path, monkeypatch)
        first = store.resolve_entity(job, "Organization", "腾讯", mention_embedding=V_CN_ORG)
        store._save(job)
        second = store.resolve_entity(job, "Organization", "Tencent", mention_embedding=V_EN_ORG)
        assert second["entity_id"] == first["entity_id"]
        assert "Tencent" in second["aliases"]

    def test_low_cosine_creates_separate_entity(self, tmp_path, monkeypatch):
        store, job = _setup(tmp_path, monkeypatch)
        first = store.resolve_entity(job, "Organization", "腾讯", mention_embedding=V_CN_ORG)
        store._save(job)
        second = store.resolve_entity(job, "Organization", "阿里巴巴",
                                      mention_embedding=V_PERSON)
        assert second["entity_id"] != first["entity_id"]
        assert second["status"] == "candidate"

    def test_embedding_candidates_merged_into_suspect(self, tmp_path, monkeypatch):
        """cos 在候选区间（0.80–0.92）→ 建 suspect，embedding 候选回流"""
        store, job = _setup(tmp_path, monkeypatch)
        store.resolve_entity(job, "Organization", "智谱AI", mention_embedding=V_CN_ORG)
        store._save(job)
        # cos([0.9, 0.43589, 0], [1,0,0]) ≈ 0.9 → 候选区间
        V_AMBIG = [0.9, 0.43589, 0.0]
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

    def test_mention_embedding_stored_for_future_comparisons(self, tmp_path, monkeypatch):
        """mention 的向量按实体存入 registry，供后续块比对"""
        store, job = _setup(tmp_path, monkeypatch)
        entry = store.resolve_entity(job, "Organization", "腾讯", mention_embedding=V_CN_ORG)
        assert job.entity_registry[entry["entity_id"]]["_embedding"] == V_CN_ORG

    def test_reuse_keeps_existing_embedding(self, tmp_path, monkeypatch):
        """复用命中时保留首个实体的原始向量，不被后来向量覆盖"""
        store, job = _setup(tmp_path, monkeypatch)
        first = store.resolve_entity(job, "Organization", "腾讯", mention_embedding=V_CN_ORG)
        store._save(job)
        store.resolve_entity(job, "Organization", "Tencent", mention_embedding=V_EN_ORG)
        assert job.entity_registry[first["entity_id"]]["_embedding"] == V_CN_ORG


class TestServerPassthrough:
    def test_submit_accepts_head_and_tail_embedding(self, tmp_path, monkeypatch):
        store, job = _setup(tmp_path, monkeypatch)
        resp = json.loads(server.submit_triples(job.job_id, 0, [
            {"head": "张三", "head_type": "Person", "head_mention_embedding": V_PERSON,
             "relation": "worksAt",
             "tail": "腾讯", "tail_type": "Organization", "tail_mention_embedding": V_CN_ORG},
        ]))
        assert resp["accepted"] == 1
        registry = store.load_job(job.job_id).entity_registry
        assert next(e for e in registry.values() if e["name"] == "腾讯")["_embedding"] == V_CN_ORG
        assert next(e for e in registry.values() if e["name"] == "张三")["_embedding"] == V_PERSON

    def test_known_entities_expose_embedding(self, tmp_path, monkeypatch):
        store, job = _setup(tmp_path, monkeypatch)
        resp = json.loads(server.submit_triples(job.job_id, 0, [
            {"head": "张三", "head_type": "Person",
             "relation": "worksAt",
             "tail": "腾讯", "tail_type": "Organization",
             "tail_mention_embedding": V_CN_ORG}]))
        assert "next_chunk" in resp, f"任务还有未完成块，应返回 next_chunk: {list(resp)}"
        ke = resp["next_chunk"]["known_entities"]
        org = next(e for e in ke if e["type"] == "Organization")
        assert org.get("embedding") == V_CN_ORG
