"""aliases 接线测试：resolve_entity 返回的 aliases 必须进入写入 Cypher 的参数。

缺陷 2 的另一半：cypher.generate_upsert_query 支持 head_aliases/tail_aliases，
但 server 提交路径从未把 registry 的 aliases 塞进 triple → 子句永远不触发。
"""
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
  - name: Product
    properties: [name]
relationships:
  - {head: Organization, relation: owns, tail: Product}
"""


def _setup(tmp_path, monkeypatch):
    fake_store = MagicMock()
    fake_store.is_configured.return_value = True
    fake_store.write_triples.return_value = (1, [])
    fake_store.configure.return_value = (True, "ok")
    fake_store.merge_entity_nodes.return_value = (True, "ok")
    monkeypatch.setattr(server, "graph_store", fake_store)
    store = ExtractionStore(data_dir=tmp_path / ".data" / "jobs")
    monkeypatch.setattr(server, "extraction_store", store)
    return store, fake_store


class TestAliasesWiring:
    def test_resolved_aliases_reach_write_queries(self, tmp_path, monkeypatch):
        """块0 建"腾讯控股有限公司"；块1 提交"腾讯"（子串通道命中 suspect，裁决 merge
        之后别名进 registry）——再次提交 mention"腾讯"时，写入 Cypher 的参数
        应带上 registry 累积的 aliases。"""
        store, fake = _setup(tmp_path, monkeypatch)
        schema = parse_and_validate_schema(SCHEMA_YAML)
        job = store.create_job("doc", schema, ["块零文本。", "块一文本。", "块二文本。"],
                               2000, "doc:x", "a" * 64)

        # 块0：主名节点
        server.submit_triples(job.job_id, 0, [
            {"head": "腾讯控股有限公司", "head_type": "Organization", "relation": "owns",
             "tail": "微信", "tail_type": "Product"},
        ])
        # 块1：别名 mention（子串通道 → suspect）
        resp = json.loads(server.submit_triples(job.job_id, 1, [
            {"head": "腾讯", "head_type": "Organization", "relation": "owns",
             "tail": "王者荣耀", "tail_type": "Product"},
        ]))
        cands = resp.get("disambiguation_candidates", [])
        assert len(cands) == 1, f"子串通道应回流 suspect: {cands}"

        # 裁决：merge suspect → 主实体（registry 收编别名）
        target_id = cands[0]["candidates"][0]["entity_id"]
        merged = json.loads(server.merge_entities(
            job.job_id, cands[0]["new_entity_id"], target_id))
        assert merged["merged"] is True
        entry = store.load_job(job.job_id).entity_registry[target_id]
        assert "腾讯" in entry["aliases"]

        # 块2：再次用别名 mention 提交 → Cypher 参数应携带 aliases
        server.submit_triples(job.job_id, 2, [
            {"head": "腾讯", "head_type": "Organization", "relation": "owns",
             "tail": "腾讯文档", "tail_type": "Product"},
        ])
        batches = [c for call in fake.write_triples.call_args_list
                   for c in call[0][0]]
        alias_queries = [q for q in batches if "head_aliases" in q.query]
        assert alias_queries, f"应有携带 aliases 的写入查询，实际: {[q.query for q in batches]}"
        q = alias_queries[-1]
        # 别名 mention "腾讯" 进 aliases；主名"腾讯控股有限公司"是节点 name 属性，
        # 由 coalesce 保住，不重复进 aliases
        assert "腾讯" in q.parameters["head_aliases"]
        assert "腾讯控股有限公司" not in q.parameters["head_aliases"]
        # mention 不覆盖主名
        assert "coalesce(h.name" in q.query

    def test_no_alias_history_no_aliases_param(self, tmp_path, monkeypatch):
        # 无别名历史：不产生 aliases 参数（避免每个三元组都带冗余子句）
        store, fake = _setup(tmp_path, monkeypatch)
        schema = parse_and_validate_schema(SCHEMA_YAML)
        job = store.create_job("doc", schema, ["单块文本。"], 2000, "doc:y", "b" * 64)
        server.submit_triples(job.job_id, 0, [
            {"head": "谷歌", "head_type": "Organization", "relation": "owns",
             "tail": "谷歌地图", "tail_type": "Product"},
        ])
        batches = [c for call in fake.write_triples.call_args_list
                   for c in call[0][0]]
        assert all("aliases" not in q.query for q in batches)
