"""resolve_entity 相似度预判 + suspect_duplicate 状态测试"""
import sys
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


def make_store(tmp_path):
    return ExtractionStore(data_dir=tmp_path / ".data" / "jobs")


def make_job(store):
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
        job = make_job(store)
        first = store.resolve_entity(job, "Organization", "智谱AI")
        again = store.resolve_entity(job, "Organization", "智谱AI")
        assert first["entity_id"] == again["entity_id"]
        assert first["status"] == "candidate"

    def test_high_similarity_creates_suspect(self, tmp_path):
        store = make_store(tmp_path)
        job = make_job(store)
        base = store.resolve_entity(job, "Organization", "智谱AI")
        suspect = store.resolve_entity(job, "Organization", "智谱AI公司")
        # 真子串 → 相似度高 → suspect_duplicate，而非静默新建 candidate
        assert suspect["status"] == "suspect_duplicate"
        assert suspect["entity_id"] != base["entity_id"]
        assert suspect["disambiguation"][0]["name"] == "智谱AI"
        assert suspect["disambiguation"][0]["score"] >= 0.72

    def test_low_similarity_creates_plain_candidate(self, tmp_path):
        store = make_store(tmp_path)
        job = make_job(store)
        store.resolve_entity(job, "Organization", "智谱AI")
        other = store.resolve_entity(job, "Organization", "特朗普大厦")
        assert other["status"] == "candidate"
        assert "disambiguation" not in other

    def test_suspect_mention_reuses_suspect_entry(self, tmp_path):
        # 同一个可疑 mention 第二次出现 → 复用同一个 suspect 实体
        store = make_store(tmp_path)
        job = make_job(store)
        store.resolve_entity(job, "Organization", "智谱AI")
        first = store.resolve_entity(job, "Organization", "智谱AI公司")
        second = store.resolve_entity(job, "Organization", "智谱AI公司")
        assert first["entity_id"] == second["entity_id"]
        assert first["status"] == "suspect_duplicate"

    def test_exact_match_after_suspect_reuses_original(self, tmp_path):
        # 后续块精确出现"智谱AI" → 仍复用原 candidate 实体
        store = make_store(tmp_path)
        job = make_job(store)
        base = store.resolve_entity(job, "Organization", "智谱AI")
        store.resolve_entity(job, "Organization", "智谱AI公司")
        exact = store.resolve_entity(job, "Organization", "智谱AI")
        assert exact["entity_id"] == base["entity_id"]
        assert exact["status"] == "candidate"

    def test_confirm_distinct_flips_status(self, tmp_path):
        store = make_store(tmp_path)
        job = make_job(store)
        store.resolve_entity(job, "Organization", "智谱AI")
        suspect = store.resolve_entity(job, "Organization", "智谱AI公司")
        ok = store.confirm_distinct(job, suspect["entity_id"])
        assert ok is True
        assert job.entity_registry[suspect["entity_id"]]["status"] == "confirmed"
        assert store.confirm_distinct(job, "nonexistent:id") is False

    def test_collect_disambiguation_candidates(self, tmp_path):
        store = make_store(tmp_path)
        job = make_job(store)
        store.resolve_entity(job, "Organization", "智谱AI")
        store.resolve_entity(job, "Organization", "智谱AI公司")
        cands = store.collect_disambiguation_candidates(job)
        assert len(cands) == 1
        assert cands[0]["new_mention"] == "智谱AI公司"
        assert cands[0]["new_type"] == "Organization"
        assert cands[0]["candidates"][0]["name"] == "智谱AI"

    def test_collect_empty_when_no_suspects(self, tmp_path):
        store = make_store(tmp_path)
        job = make_job(store)
        store.resolve_entity(job, "Organization", "智谱AI")
        store.resolve_entity(job, "Organization", "特朗普大厦")
        assert store.collect_disambiguation_candidates(job) == []

    def test_old_job_json_loads_without_new_fields(self, tmp_path):
        # 向后兼容：旧格式 registry entry（无 status/disambiguation 字段）能正常加载与消解
        store = make_store(tmp_path)
        job = make_job(store)
        job.entity_registry["org:legacy"] = {
            "entity_id": "org:legacy", "type": "Organization",
            "name": "旧实体", "aliases": [],
        }
        store._save(job)
        loaded = store.load_job(job.job_id)
        resolved = store.resolve_entity(loaded, "Organization", "旧实体")
        assert resolved["entity_id"] == "org:legacy"

    def test_alias_match_on_legacy_entry_appends_status(self, tmp_path):
        # 旧 entry 无 status 字段，别名命中后补上 status（新代码写出的字段）
        store = make_store(tmp_path)
        job = make_job(store)
        job.entity_registry["org:legacy"] = {
            "entity_id": "org:legacy", "type": "Organization",
            "name": "旧实体", "aliases": [],
        }
        resolved = store.resolve_entity(job, "Organization", "旧实体")
        assert resolved["entity_id"] == "org:legacy"
