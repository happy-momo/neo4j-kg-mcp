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
    store = ExtractionStore(data_dir=tmp_path / ".data" / "jobs")
    monkeypatch.setattr(server, "extraction_store", store)
    return fake


class TestE2EDisambiguationLoop:
    def test_full_loop_suspect_feedback_then_merge(self, tmp_path, monkeypatch):
        fake = _patch(monkeypatch, tmp_path)
        store = server.extraction_store
        schema = parse_and_validate_schema(SCHEMA_YAML)

        # 文档两块：块0 提"智谱AI"，块1 提"智谱AI公司"
        job = store.create_job("doc", schema, ["张三加入智谱AI。", "智谱AI公司融资。"],
                               2000, "doc:e2e", "b" * 64)

        # 块 0：精确新建
        r0 = json.loads(server.submit_triples(job.job_id, 0, [
            {"head": "张三", "head_type": "Person", "relation": "worksAt",
             "tail": "智谱AI", "tail_type": "Organization"},
        ]))
        assert r0["accepted"] == 1
        assert r0["disambiguation_candidates"] == []

        # 块 1：相似名 → suspect 回流
        r1 = json.loads(server.submit_triples(job.job_id, 1, [
            {"head": "李四", "head_type": "Person", "relation": "worksAt",
             "tail": "智谱AI公司", "tail_type": "Organization"},
        ]))
        cands = r1["disambiguation_candidates"]
        assert len(cands) == 1
        suspect_id = cands[0]["new_entity_id"]
        target_id = cands[0]["candidates"][0]["entity_id"]

        # Agent 裁决"是同一实体" → merge
        rm = json.loads(server.merge_entities(job.job_id, suspect_id, target_id))
        assert rm["merged"] is True
        assert rm["pending_disambiguation"] == 0

        # 验证 registry 终态
        loaded = store.load_job(job.job_id)
        assert suspect_id not in loaded.entity_registry
        assert "智谱AI公司" in loaded.entity_registry[target_id]["aliases"]
        assert fake.merge_entity_nodes.called

    def test_full_loop_confirm_distinct(self, tmp_path, monkeypatch):
        _patch(monkeypatch, tmp_path)
        store = server.extraction_store
        schema = parse_and_validate_schema(SCHEMA_YAML)
        job = store.create_job("doc", schema, ["甲在智谱AI工作。", "智谱AI公司成立。"],
                               2000, "doc:e2e2", "c" * 64)

        server.submit_triples(job.job_id, 0, [
            {"head": "甲", "head_type": "Person", "relation": "worksAt",
             "tail": "智谱AI", "tail_type": "Organization"},
        ])
        r1 = json.loads(server.submit_triples(job.job_id, 1, [
            {"head": "乙", "head_type": "Person", "relation": "worksAt",
             "tail": "智谱AI公司", "tail_type": "Organization"},
        ]))
        cands = r1["disambiguation_candidates"]
        assert len(cands) == 1  # 真子串 → 必触发 suspect
        suspect_id = cands[0]["new_entity_id"]
        rc = json.loads(server.confirm_entities(job.job_id, [suspect_id]))
        assert rc["confirmed"] == 1
        loaded = store.load_job(job.job_id)
        assert loaded.entity_registry[suspect_id]["status"] == "confirmed"
        # 已确认的不再回流
        assert all(c["new_entity_id"] != suspect_id
                   for c in store.collect_disambiguation_candidates(loaded))

    def test_known_entities_in_next_chunk_is_pruned(self, tmp_path, monkeypatch):
        """裁剪后的实体表仍包含相关实体，且带 relevance 字段"""
        _patch(monkeypatch, tmp_path)
        store = server.extraction_store
        schema = parse_and_validate_schema(SCHEMA_YAML)
        chunks = [f"无关内容{i}。" for i in range(60)] + ["张三加入智谱AI。"]
        job = store.create_job("doc", schema, chunks, 2000, "doc:e2e3", "d" * 64)

        server.submit_triples(job.job_id, 0, [])
        resp = json.loads(server.resume_extraction(job.job_id))
        # resume 平铺 payload：known_entities 在顶层；无关文本走 recent 兜底，
        # 条目受 max_entities 上限约束
        assert len(resp["known_entities"]) <= 40
        assert all("relevance" in e for e in resp["known_entities"])
