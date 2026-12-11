"""Job 进度存储测试"""

import pytest

from kg_mcp.extraction_store import ExtractionStore
from kg_mcp.schema_manager import parse_and_validate_schema


@pytest.fixture
def schema(valid_schema_yaml):
    return parse_and_validate_schema(valid_schema_yaml)


class TestExtractionStore:

    def test_create_and_load(self, tmp_store, schema):
        job = tmp_store.create_job("doc.txt", schema, ["块0", "块1", "块2"], 2000)
        assert job.job_id.startswith("j-")
        assert job.total_chunks == 3
        assert job.state() == "started"

        loaded = tmp_store.load_job(job.job_id)
        assert loaded is not None
        assert loaded.chunk_texts == ["块0", "块1", "块2"]
        assert loaded.schema_yaml == schema.raw_yaml

    def test_load_missing(self, tmp_store):
        assert tmp_store.load_job("j-nonexistent") is None

    def test_mark_chunk_done(self, tmp_store, schema):
        job = tmp_store.create_job("doc.txt", schema, ["块0", "块1"], 2000)
        tmp_store.mark_chunk_done(job, 0, accepted=5, rejected=1)

        loaded = tmp_store.load_job(job.job_id)
        assert 0 in loaded.completed
        assert loaded.total_triples == 5
        assert loaded.total_rejected == 1
        assert loaded.state() == "in_progress"
        assert loaded.pending_chunks() == [1]

    def test_finish_state(self, tmp_store, schema):
        job = tmp_store.create_job("doc.txt", schema, ["块0"], 2000)
        tmp_store.mark_chunk_done(job, 0, accepted=2, rejected=0)
        loaded = tmp_store.load_job(job.job_id)
        assert loaded.state() == "finished"
        assert loaded.pending_chunks() == []
        assert loaded.progress_percent() == 100.0

    def test_failed_chunk(self, tmp_store, schema):
        job = tmp_store.create_job("doc.txt", schema, ["块0", "块1"], 2000)
        tmp_store.mark_chunk_failed(job, 0)
        loaded = tmp_store.load_job(job.job_id)
        assert loaded.pending_chunks() == [1]
        assert loaded.state() == "in_progress"

    def test_double_mark_not_duplicated(self, tmp_store, schema):
        job = tmp_store.create_job("doc.txt", schema, ["块0", "块1"], 2000)
        tmp_store.mark_chunk_done(job, 0, accepted=3, rejected=0)
        tmp_store.mark_chunk_done(job, 0, accepted=3, rejected=0)
        loaded = tmp_store.load_job(job.job_id)
        assert loaded.completed.count(0) == 1
        assert loaded.total_triples == 3  # 重复标记不重复计数

    def test_list_jobs(self, tmp_store, schema):
        tmp_store.create_job("a.txt", schema, ["x"], 2000)
        tmp_store.create_job("b.txt", schema, ["y", "z"], 2000)
        jobs = tmp_store.list_jobs()
        assert len(jobs) == 2
        assert {j["document"] for j in jobs} == {"a.txt", "b.txt"}

    def test_delete_job(self, tmp_store, schema):
        job = tmp_store.create_job("doc.txt", schema, ["x"], 2000)
        assert tmp_store.delete_job(job.job_id) is True
        assert tmp_store.load_job(job.job_id) is None
        assert tmp_store.delete_job(job.job_id) is False

    def test_survives_restart(self, tmp_store, schema):
        """模拟重启：新建 store 实例读取同一目录"""
        job = tmp_store.create_job("doc.txt", schema, ["块0", "块1"], 2000)
        tmp_store.mark_chunk_done(job, 0, accepted=4, rejected=0)

        new_store = ExtractionStore(data_dir=tmp_store.data_dir)
        loaded = new_store.load_job(job.job_id)
        assert loaded.total_triples == 4
        assert loaded.pending_chunks() == [1]

    def test_entity_alias_resolution_is_persistent(self, tmp_store, schema):
        job = tmp_store.create_job("doc.txt", schema, ["块0"], 2000)
        first = tmp_store.resolve_entity(job, "Person", "张三")
        second = tmp_store.resolve_entity(job, "Person", "张三")
        assert first["entity_id"] == second["entity_id"]

        alias_entry = tmp_store.resolve_entity(job, "Person", "张总", first["entity_id"])
        assert "张总" in alias_entry["aliases"]
        tmp_store.record_submission(job, 0, [], 0, 0)
        loaded = tmp_store.load_job(job.job_id)
        assert "张总" in loaded.entity_registry[first["entity_id"]]["aliases"]

    def test_cross_chunk_triple_deduplication(self, tmp_store, schema):
        job = tmp_store.create_job("doc.txt", schema, ["块0", "块1"], 2000)
        triple = {
            "head": "张三",
            "head_type": "Person",
            "head_canonical_id": "person:zhang",
            "relation": "worksAt",
            "tail": "ACME",
            "tail_type": "Company",
            "tail_canonical_id": "company:acme",
            "head_properties": {},
            "tail_properties": {},
        }
        assert tmp_store.record_submission(job, 0, [triple], 0, 0) == 1
        assert tmp_store.record_submission(job, 1, [triple], 0, 0) == 0
        assert job.write_stats["duplicate_triples"] == 1
        assert job.triple_registry
