"""server 层消歧闭环测试：响应字段 + merge/confirm 工具"""
import json
import sys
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


def _setup(tmp_path, monkeypatch):
    """建一个 mock graph_store + 真实 extraction_store（隔离数据目录）"""
    fake_store = MagicMock()
    fake_store.is_configured.return_value = True
    fake_store.write_triples.return_value = (1, [])
    fake_store.configure.return_value = (True, "ok")
    monkeypatch.setattr(server, "graph_store", fake_store)
    store = ExtractionStore(data_dir=tmp_path / ".data" / "jobs")
    monkeypatch.setattr(server, "extraction_store", store)
    return store, fake_store


class TestSubmitResponseCarriesCandidates:
    def test_submit_response_has_disambiguation_candidates_field(self, tmp_path, monkeypatch):
        store, _ = _setup(tmp_path, monkeypatch)
        schema = parse_and_validate_schema(SCHEMA_YAML)
        job = store.create_job("doc", schema, ["张三在智谱AI工作。"], 2000, "doc:x", "a" * 64)
        triples = [
            {"head": "张三", "head_type": "Person", "relation": "worksAt",
             "tail": "智谱AI", "tail_type": "Organization"},
        ]
        resp = json.loads(server.submit_triples(job.job_id, 0, triples))
        assert "disambiguation_candidates" in resp
        assert resp["disambiguation_candidates"] == []

    def test_submit_response_carries_suspect(self, tmp_path, monkeypatch):
        store, _ = _setup(tmp_path, monkeypatch)
        schema = parse_and_validate_schema(SCHEMA_YAML)
        # 两块文本：块0 提"智谱AI"，块1 提"智谱AI公司"
        job = store.create_job("doc", schema, ["张三在智谱AI工作。", "智谱AI公司融资。"],
                               2000, "doc:x", "a" * 64)
        server.submit_triples(job.job_id, 0, [
            {"head": "张三", "head_type": "Person", "relation": "worksAt",
             "tail": "智谱AI", "tail_type": "Organization"},
        ])
        resp = json.loads(server.submit_triples(job.job_id, 1, [
            {"head": "李四", "head_type": "Person", "relation": "worksAt",
             "tail": "智谱AI公司", "tail_type": "Organization"},
        ]))
        assert len(resp["disambiguation_candidates"]) == 1
        cand = resp["disambiguation_candidates"][0]
        assert cand["new_mention"] == "智谱AI公司"
        assert cand["candidates"][0]["name"] == "智谱AI"

    def test_resubmit_response_has_disambiguation_candidates_field(self, tmp_path, monkeypatch):
        store, _ = _setup(tmp_path, monkeypatch)
        schema = parse_and_validate_schema(SCHEMA_YAML)
        job = store.create_job("doc", schema, ["智谱AI发布新品。"], 2000, "doc:x", "a" * 64)
        store.resolve_entity(job, "Organization", "智谱AI")
        store._save(job)
        resp = json.loads(server.resubmit_triples(job.job_id, [
            {"head": "张三", "head_type": "Person", "relation": "worksAt",
             "tail": "智谱AI公司", "tail_type": "Organization"},
        ]))
        assert "disambiguation_candidates" in resp
        assert len(resp["disambiguation_candidates"]) == 1
        assert resp["disambiguation_candidates"][0]["new_mention"] == "智谱AI公司"


class TestMergeAndConfirmTools:
    def test_confirm_entities_flips_status_and_persists(self, tmp_path, monkeypatch):
        store, _ = _setup(tmp_path, monkeypatch)
        schema = parse_and_validate_schema(SCHEMA_YAML)
        job = store.create_job("doc", schema, ["智谱AI。"], 2000, "doc:x", "a" * 64)
        store.resolve_entity(job, "Organization", "智谱AI")
        suspect = store.resolve_entity(job, "Organization", "智谱AI公司")
        store._save(job)  # resolve_entity 契约：调用方负责落盘

        out = json.loads(server.confirm_entities(job.job_id, [suspect["entity_id"]]))
        assert out["confirmed"] == 1
        loaded = store.load_job(job.job_id)
        assert loaded.entity_registry[suspect["entity_id"]]["status"] == "confirmed"

    def test_confirm_entities_rejects_bad_input(self, tmp_path, monkeypatch):
        store, _ = _setup(tmp_path, monkeypatch)
        out = server.confirm_entities("j-none", [])
        # 任务不存在优先报错（纯文本）
        assert "任务不存在" in out
        schema = parse_and_validate_schema(SCHEMA_YAML)
        job = store.create_job("doc", schema, ["x"], 2000, "doc:x", "a" * 64)
        out2 = server.confirm_entities(job.job_id, [])
        assert "非空数组" in out2  # 错误分支返回纯文本

    def test_merge_entities_merges_registry_and_graph(self, tmp_path, monkeypatch):
        store, fake = _setup(tmp_path, monkeypatch)
        fake.merge_entity_nodes.return_value = (True, "merged")
        schema = parse_and_validate_schema(SCHEMA_YAML)
        job = store.create_job("doc", schema, ["智谱AI。"], 2000, "doc:x", "a" * 64)
        base = store.resolve_entity(job, "Organization", "智谱AI")
        suspect = store.resolve_entity(job, "Organization", "智谱AI公司")
        store._save(job)  # resolve_entity 契约：调用方负责落盘

        out = json.loads(server.merge_entities(job.job_id, suspect["entity_id"], base["entity_id"]))
        assert out["merged"] is True
        assert out["pending_disambiguation"] == 0
        loaded = store.load_job(job.job_id)
        assert suspect["entity_id"] not in loaded.entity_registry
        assert "智谱AI公司" in loaded.entity_registry[base["entity_id"]]["aliases"]
        assert fake.merge_entity_nodes.called

    def test_merge_entities_rejects_unknown_ids(self, tmp_path, monkeypatch):
        store, _ = _setup(tmp_path, monkeypatch)
        schema = parse_and_validate_schema(SCHEMA_YAML)
        job = store.create_job("doc", schema, ["x"], 2000, "doc:x", "a" * 64)
        base = store.resolve_entity(job, "Organization", "智谱AI")
        store._save(job)
        out = json.loads(server.merge_entities(job.job_id, "org:nope", base["entity_id"]))
        assert out["merged"] is False and "error" in out

    def test_merge_entities_rejects_same_id(self, tmp_path, monkeypatch):
        store, _ = _setup(tmp_path, monkeypatch)
        schema = parse_and_validate_schema(SCHEMA_YAML)
        job = store.create_job("doc", schema, ["x"], 2000, "doc:x", "a" * 64)
        base = store.resolve_entity(job, "Organization", "智谱AI")
        store._save(job)
        out = json.loads(server.merge_entities(job.job_id, base["entity_id"], base["entity_id"]))
        assert out["merged"] is False

    def test_merge_entities_rejects_type_mismatch(self, tmp_path, monkeypatch):
        store, _ = _setup(tmp_path, monkeypatch)
        schema = parse_and_validate_schema(SCHEMA_YAML)
        job = store.create_job("doc", schema, ["x"], 2000, "doc:x", "a" * 64)
        org = store.resolve_entity(job, "Organization", "智谱AI")
        person = store.resolve_entity(job, "Person", "张三")
        store._save(job)
        out = json.loads(server.merge_entities(job.job_id, person["entity_id"], org["entity_id"]))
        assert out["merged"] is False and "类型不同" in out["error"]

    def test_merge_entities_graph_failure_aborts_registry_update(self, tmp_path, monkeypatch):
        store, fake = _setup(tmp_path, monkeypatch)
        fake.merge_entity_nodes.return_value = (False, "bolt down")
        schema = parse_and_validate_schema(SCHEMA_YAML)
        job = store.create_job("doc", schema, ["智谱AI。"], 2000, "doc:x", "a" * 64)
        base = store.resolve_entity(job, "Organization", "智谱AI")
        suspect = store.resolve_entity(job, "Organization", "智谱AI公司")
        store._save(job)  # resolve_entity 契约：调用方负责落盘
        out = json.loads(server.merge_entities(job.job_id, suspect["entity_id"], base["entity_id"]))
        assert out["merged"] is False
        loaded = store.load_job(job.job_id)
        # 图层失败 → registry 不得变更
        assert suspect["entity_id"] in loaded.entity_registry
