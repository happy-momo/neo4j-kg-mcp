"""v0.2.x 优化批次测试：分片持久化 / 写入失败隔离 / unverified 打标 /
token 经济 / 批量提交 / 消歧可见性 / embedding_model 空间标记"""

import json

import pytest

sys_path_guard = None  # conftest 已处理 sys.path

from kg_mcp import server as srv
from kg_mcp.extraction_store import ExtractionStore
from kg_mcp.graph_store import GraphStore
from kg_mcp.cypher import CypherQuery
from kg_mcp.schema_manager import parse_and_validate_schema

SCHEMA = """entities:
  - name: A
    properties: [name]
relationships:
  - {head: A, relation: knows, tail: A}
"""


def _valid_triple(head="x", tail="y"):
    return {"head": head, "head_type": "A", "head_properties": {},
            "relation": "knows", "tail": tail, "tail_type": "A",
            "tail_properties": {}}


# ==================== 修复 1：状态分片 ====================

class TestShardedPersistence:

    def _mk_store(self, tmp_path):
        return ExtractionStore(data_dir=tmp_path / "jobs")

    def test_roundtrip_all_sections(self, tmp_path):
        """create→mark→record→load 重建，四分片字段全部还原"""
        store = self._mk_store(tmp_path)
        schema = parse_and_validate_schema(SCHEMA)
        job = store.create_job("doc", schema, ["块0", "块1"], 2000,
                               document_id="doc:x", document_sha256="a" * 64)
        store.mark_chunk_done(job, 0, accepted=2, rejected=1)
        loaded = store.load_job(job.job_id)
        assert loaded.completed == [0]
        assert loaded.total_triples == 2
        assert loaded.total_rejected == 1
        assert loaded.chunk_texts == ["块0", "块1"]
        assert loaded.document_id == "doc:x"
        assert loaded.schema_yaml == schema.raw_yaml

    def test_legacy_single_file_migrates(self, tmp_path):
        """旧单文件 job.json 惰性迁移为分片，数据完整"""
        store = self._mk_store(tmp_path)
        schema = parse_and_validate_schema(SCHEMA)
        job = store.create_job("doc", schema, ["块0"], 2000)
        store.mark_chunk_done(job, 0, accepted=3, rejected=0)

        # 手工模拟旧格式：读出分片状态写成单文件 job.json
        from kg_mcp.extraction_store import asdict
        legacy_dir = store.data_dir / job.job_id
        legacy = {}
        for section_file in legacy_dir.glob("*.json"):
            legacy.update(json.loads(section_file.read_text(encoding="utf-8")))
        for section_file in legacy_dir.glob("*.json"):
            section_file.unlink()
        (legacy_dir / "job.json").write_text(
            json.dumps(legacy, ensure_ascii=False), encoding="utf-8")

        loaded = store.load_job(job.job_id)
        assert loaded is not None
        assert loaded.completed == [0]
        assert loaded.total_triples == 3
        # 迁移后分片文件已生成
        assert (legacy_dir / "meta.json").exists()
        assert (legacy_dir / "chunks.json").exists()

    def test_chunks_section_not_rewritten_on_submit(self, tmp_path):
        """提交后 chunks.json 不被重写（分片写范围收窄）"""
        store = self._mk_store(tmp_path)
        schema = parse_and_validate_schema(SCHEMA)
        job = store.create_job("doc", schema, ["块0", "块1"], 2000)
        chunks_path = store.data_dir / job.job_id / "chunks.json"
        m0 = chunks_path.stat().st_mtime_ns

        store.resolve_entity(job, "A", "实体甲")
        store.record_submission(job, 0, [_valid_triple()], 0, 0)
        store.mark_chunk_done(job, 0, 1, 0)

        m1 = chunks_path.stat().st_mtime_ns
        assert m1 == m0  # chunks 分片未被触碰

    def test_corrupt_section_degrades_gracefully(self, tmp_path):
        """单个分片损坏 → 该分片按空兜底，其余分片仍可读"""
        store = self._mk_store(tmp_path)
        schema = parse_and_validate_schema(SCHEMA)
        job = store.create_job("doc", schema, ["块0"], 2000)
        store.mark_chunk_done(job, 0, 1, 0)

        (store.data_dir / job.job_id / "entities.json").write_text(
            "{corrupt", encoding="utf-8")
        loaded = store.load_job(job.job_id)
        assert loaded is not None
        assert loaded.completed == [0]
        assert loaded.entity_registry == {}


# ==================== 修复 2：写入失败隔离 ====================

class _FlakyTx:
    """批事务中遇到 BAD 查询抛错（触发整批回滚）"""

    def run(self, q, **p):
        if "BAD" in q:
            raise ValueError("type conflict")
    def commit(self):
        pass
    def rollback(self):
        pass


class _IsolationSession:
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False
    def begin_transaction(self):
        return _FlakyTx()
    def run(self, q, **p):
        if "BAD" in q:
            raise ValueError("type conflict (replay)")
        return None


class TestWriteFailureIsolation:

    def test_bad_triple_does_not_poison_batch(self):
        """1 条坏查询被隔离，其余 4 条照常入库"""
        gs = GraphStore()
        gs._driver = type("D", (object,), {"session": lambda self: _IsolationSession()})()
        queries = [CypherQuery(f"MERGE (n:Q{i})", {}) for i in range(3)]
        queries.append(CypherQuery("MERGE (n:BAD)", {}))
        queries.append(CypherQuery("MERGE (n:Z)", {}))
        succeeded, errors = gs.write_triples(queries)
        assert succeeded == 4
        assert len(errors) == 1
        assert "BAD" in errors[0]


# ==================== 修复 3：unverified 打标 ====================

class TestUnverifiedTagging:

    @pytest.fixture
    def env(self, tmp_store, monkeypatch):
        fake = type("F", (), {})()
        fake.is_configured = lambda: True
        fake.write_triples = lambda q: (len(q), [])
        monkeypatch.setattr(srv, "graph_store", fake)
        monkeypatch.setattr(srv, "extraction_store", tmp_store)
        schema = parse_and_validate_schema(SCHEMA)
        job = tmp_store.create_job("doc", schema, ["块0", "块1"], 2000)
        return tmp_store, job

    def test_no_evidence_tagged_unverified(self, env):
        """无证据三元组入库带 statement_type=unverified + confidence=0"""
        store, job = env
        out = json.loads(srv.submit_triples(job.job_id, 0, [_valid_triple()]))
        assert out["accepted"] == 1
        assert out["unverified_count"] == 1
        assert "semantic_pending" not in out
        # 落盘的三元组带标记（submit 内部加载副本，需重读）
        loaded = store.load_job(job.job_id)
        keys = list(loaded.triple_registry.keys())
        stored = loaded.triple_registry[keys[0]]["triple"]
        assert stored["statement_type"] == "unverified"
        assert stored["confidence"] == 0.0

    def test_unverified_relation_props_written(self, env):
        """unverified 三元组的关系属性进 Cypher 参数（无条件写入分支）"""
        store, job = env
        captured = {}
        fake = srv.graph_store
        original = fake.write_triples

        def capture(queries):
            for q in queries:
                captured.update(q.parameters)
            return original(queries)

        fake.write_triples = capture
        srv.submit_triples(job.job_id, 0, [_valid_triple()])
        assert captured.get("relation_properties", {}).get("statement_type") == "unverified"


# ==================== 修复 4：token 经济 ====================

class TestTokenEconomy:

    def test_chunk0_full_instructions_later_reminder(self, tmp_store):
        """块 0 带完整 instructions；块 1 只带 reminder"""
        schema = parse_and_validate_schema(SCHEMA)
        job = tmp_store.create_job("doc", schema, ["块0", "块1"], 2000)
        from kg_mcp.server import _next_chunk_payload
        p0 = _next_chunk_payload(job, 0)
        p1 = _next_chunk_payload(job, 1)
        assert "instructions" in p0 and len(p0["instructions"]) > 100
        assert "instructions" not in p1
        assert p1.get("instructions_unchanged") is True
        assert "instructions_reminder" in p1

    def test_schema_parse_cached(self, valid_schema_yaml):
        """同一 yaml 反复解析命中缓存（同一对象）"""
        s1 = srv._parse_schema_cached(valid_schema_yaml)
        s2 = srv._parse_schema_cached(valid_schema_yaml)
        assert s1 is s2


# ==================== 修复 5：批量提交 ====================

class TestSubmitBatch:

    @pytest.fixture
    def env(self, tmp_store, monkeypatch):
        fake = type("F", (), {})()
        fake.is_configured = lambda: True
        fake.write_triples = lambda q: (len(q), [])
        monkeypatch.setattr(srv, "graph_store", fake)
        monkeypatch.setattr(srv, "extraction_store", tmp_store)
        schema = parse_and_validate_schema(SCHEMA)
        job = tmp_store.create_job("doc", schema, ["块0", "块1", "块2"], 2000)
        return tmp_store, job

    def test_multi_chunk_one_roundtrip(self, env):
        store, job = env
        out = json.loads(srv.submit_triples_batch(job.job_id, [
            {"chunk_index": 0, "triples": [_valid_triple()]},
            {"chunk_index": 1, "triples": []},
        ]))
        assert len(out["results"]) == 2
        assert out["results"][0]["accepted"] == 1
        assert out["chunks_remaining"] == 1
        status = json.loads(srv.get_job_status(job.job_id))
        assert status["progress"]["completed"] == 2

    def test_single_failure_isolated(self, env):
        """一条越界不影响后续条目"""
        store, job = env
        out = json.loads(srv.submit_triples_batch(job.job_id, [
            {"chunk_index": 99, "triples": []},
            {"chunk_index": 0, "triples": [_valid_triple()]},
        ]))
        assert "error" in out["results"][0]
        assert out["results"][1]["accepted"] == 1

    def test_duplicate_submit_idempotent_in_batch(self, env):
        store, job = env
        out = json.loads(srv.submit_triples_batch(job.job_id, [
            {"chunk_index": 0, "triples": []},
            {"chunk_index": 0, "triples": []},  # 重复 → 幂等 note
        ]))
        assert "已提交过" in out["results"][1]["note"]

    def test_batch_size_limit(self, env):
        store, job = env
        subs = [{"chunk_index": 0, "triples": []} for _ in range(11)]
        out = srv.submit_triples_batch(job.job_id, subs)
        assert "最多" in out

    def test_batch_finish_returns_summary(self, env):
        store, job = env
        out = json.loads(srv.submit_triples_batch(job.job_id, [
            {"chunk_index": i, "triples": []} for i in range(3)
        ]))
        assert out["state"] == "finished"
        assert "summary" in out


# ==================== 修复 6：消歧可见性 ====================

class TestDisambiguationVisibility:

    def test_summary_carries_pending_disambiguation(self, tmp_store):
        schema = parse_and_validate_schema(SCHEMA)
        job = tmp_store.create_job("doc", schema, ["块0"], 2000)
        tmp_store.resolve_entity(job, "A", "智谱")
        suspect = tmp_store.resolve_entity(job, "A", "智谱公司")
        tmp_store._save(job)
        summary = job.summary()
        assert summary["pending_disambiguation"] == 1
        assert len(summary["disambiguation_candidates"]) == 1
        assert summary["disambiguation_candidates"][0]["new_mention"] == "智谱公司"

    def test_finished_summary_lists_candidates(self, tmp_store, monkeypatch):
        """finished 状态的 summary 带全量未裁决项"""
        fake = type("F", (), {})()
        fake.is_configured = lambda: True
        fake.write_triples = lambda q: (len(q), [])
        monkeypatch.setattr(srv, "graph_store", fake)
        monkeypatch.setattr(srv, "extraction_store", tmp_store)
        schema = parse_and_validate_schema(SCHEMA)
        job = tmp_store.create_job("doc", schema, ["块0"], 2000)
        tmp_store.resolve_entity(job, "A", "智谱")
        tmp_store.resolve_entity(job, "A", "智谱公司")
        tmp_store._save(job)
        import json as J
        out = J.loads(srv.submit_triples(job.job_id, 0, []))
        assert out["state"] == "finished"
        assert out["summary"]["pending_disambiguation"] == 1
        assert "note" in out["summary"]


# ==================== 修复 7：embedding_model 空间标记 ====================

class TestEmbeddingModelTag:

    def test_reuse_skipped_on_tag_mismatch(self, tmp_store):
        """不同 model_tag 的向量不可比 → 不复用，建 suspect"""
        schema = parse_and_validate_schema(SCHEMA)
        job = tmp_store.create_job("doc", schema, ["块0"], 2000)
        vec = [1.0, 0.0, 0.0]
        e1 = tmp_store.resolve_entity(job, "A", "智谱", mention_embedding=vec,
                                      model_tag="model-A")
        # 同向量但不同模型 → 不应复用 e1（空间不同）
        e2 = tmp_store.resolve_entity(job, "A", "智谱AI", mention_embedding=vec,
                                      model_tag="model-B")
        assert e1["entity_id"] != e2["entity_id"]
        assert e2["status"] == "suspect_duplicate"

    def test_reuse_works_on_tag_match(self, tmp_store):
        """同 model_tag 且 cos≥0.92 → 复用"""
        schema = parse_and_validate_schema(SCHEMA)
        job = tmp_store.create_job("doc", schema, ["块0"], 2000)
        vec = [1.0, 0.0, 0.0]
        e1 = tmp_store.resolve_entity(job, "A", "智谱", mention_embedding=vec,
                                      model_tag="model-A")
        e2 = tmp_store.resolve_entity(job, "A", "智谱AI", mention_embedding=vec,
                                      model_tag="model-A")
        assert e1["entity_id"] == e2["entity_id"]

    def test_no_tags_still_compatible(self, tmp_store):
        """双方均无 tag → 保持向后兼容可比"""
        schema = parse_and_validate_schema(SCHEMA)
        job = tmp_store.create_job("doc", schema, ["块0"], 2000)
        vec = [1.0, 0.0, 0.0]
        e1 = tmp_store.resolve_entity(job, "A", "智谱", mention_embedding=vec)
        e2 = tmp_store.resolve_entity(job, "A", "智谱AI", mention_embedding=vec)
        assert e1["entity_id"] == e2["entity_id"]


# ==================== 工具补全 ====================

class TestNewTools:

    def test_list_jobs(self, tmp_store, monkeypatch):
        monkeypatch.setattr(srv, "extraction_store", tmp_store)
        schema = parse_and_validate_schema(SCHEMA)
        tmp_store.create_job("doc", schema, ["x"], 2000)
        out = json.loads(srv.list_jobs())
        assert out["count"] == 1
        assert out["jobs"][0]["document"] == "doc"

    def test_delete_job_stdio(self, tmp_store, monkeypatch):
        monkeypatch.setattr(srv, "extraction_store", tmp_store)
        monkeypatch.delenv("MCP_AUTH_TOKEN", raising=False)
        schema = parse_and_validate_schema(SCHEMA)
        job = tmp_store.create_job("doc", schema, ["x"], 2000)
        out = srv.delete_job(job.job_id)
        assert "已删除" in out
        assert tmp_store.load_job(job.job_id) is None

    def test_delete_job_disabled_under_http_auth(self, tmp_store, monkeypatch):
        monkeypatch.setattr(srv, "extraction_store", tmp_store)
        monkeypatch.setenv("MCP_AUTH_TOKEN", "secret")
        schema = parse_and_validate_schema(SCHEMA)
        job = tmp_store.create_job("doc", schema, ["x"], 2000)
        out = srv.delete_job(job.job_id)
        assert "禁用" in out
        assert tmp_store.load_job(job.job_id) is not None

    def test_get_graph_stats_requires_neo4j(self, monkeypatch):
        saved = srv.graph_store._driver, srv.graph_store._target
        srv.graph_store._driver, srv.graph_store._target = None, None
        monkeypatch.delenv("NEO4J_PASSWORD", raising=False)
        try:
            out = srv.get_graph_stats()
            assert "Neo4j 未配置" in out
        finally:
            srv.graph_store._driver, srv.graph_store._target = saved
