"""golden 标准三元组过真实 server 管线的回归基准（CI 必跑，无 LLM、无 Neo4j 依赖）。

验证的是服务器管线对标准三元组"零丢失、零损坏"：分块不切断事实、
Schema 校验放行全部合法三元组、证据定位不误拒。F1 < 1.0 即回归。
"""
import json
import re
import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent))

from eval_harness import evaluate

from kg_mcp import server
from kg_mcp.extraction_store import ExtractionStore
from kg_mcp.schema_manager import parse_and_validate_schema

GOLDEN_DIR = Path(__file__).parent / "golden"

SCHEMA_YAML = """
entities:
  - name: Person
    properties: [name, role]
  - name: Organization
    properties: [name, hq]
  - name: Location
    properties: [name]
relationships:
  - {head: Person, relation: worksAt, tail: Organization}
  - {head: Person, relation: reportsTo, tail: Person}
  - {head: Person, relation: manages, tail: Person}
  - {head: Organization, relation: headquarteredIn, tail: Location}
"""

GOLDEN_DOC = (GOLDEN_DIR / "document.txt").read_text(encoding="utf-8")
GOLDEN = json.loads((GOLDEN_DIR / "golden_triples.json").read_text(encoding="utf-8"))


def _norm_in(name: str, text: str) -> bool:
    return re.sub(r"\s+", "", name).lower() in re.sub(r"\s+", "", text).lower()


def quote_for(g: dict) -> str:
    """在 golden 文档中定位同时包含头尾实体的句子（证据句）"""
    for sent in filter(None, map(str.strip, GOLDEN_DOC.replace("\n", " ").split("。"))):
        if _norm_in(g["head"], sent) and _norm_in(g["tail"], sent):
            return sent + "。"
    return ""


def _setup(tmp_path, monkeypatch):
    fake_store = MagicMock()
    fake_store.is_configured.return_value = True
    fake_store.write_triples.return_value = (1, [])
    monkeypatch.setattr(server, "graph_store", fake_store)
    store = ExtractionStore(data_dir=tmp_path / "jobs")
    monkeypatch.setattr(server, "extraction_store", store)
    return store


class TestGoldenPipelineRegression:
    def test_pipeline_preserves_all_golden_triples(self, tmp_path, monkeypatch):
        store = _setup(tmp_path, monkeypatch)
        schema = parse_and_validate_schema(SCHEMA_YAML)
        job = store.create_job("golden-doc", schema,
                               [GOLDEN_DOC], 2000, "doc:golden", "g" * 64)
        assert job.total_chunks == 1, "golden 文档应整体成单块"

        # 逐条 golden 三元组带原文证据提交（模拟一个完美 Agent 的管线输入）
        triples = []
        for g in GOLDEN:
            quote = quote_for(g)
            assert quote, f"golden 三元组在文档中找不到同句证据: {g}"
            triples.append({**g,
                            "head_properties": {}, "tail_properties": {},
                            "evidence_quote": quote, "confidence": 1.0,
                            "statement_type": "explicit"})

        resp = json.loads(server.submit_triples(job.job_id, 0, triples))
        assert resp["rejected"] == [], f"管线拒绝了合法 golden 三元组: {resp['rejected']}"
        assert not resp["semantic_rejected"], f"证据定位误拒: {resp['semantic_rejected']}"
        assert resp["accepted"] == len(GOLDEN), \
            f"管线丢失了 golden 三元组: accepted={resp['accepted']}, expected={len(GOLDEN)}"
        assert resp["new_triples"] == len(GOLDEN), \
            f"去重层误伤了 golden 三元组: new_triples={resp['new_triples']}"

        # 二次提交同一批（幂等路径）：全部 duplicate，不得新增
        resp2 = json.loads(server.submit_triples(job.job_id, 0, triples))
        assert "已提交过" in resp2.get("note", ""), resp2

        report = evaluate(GOLDEN, GOLDEN)
        assert report["f1"] == 1.0, json.dumps(report, ensure_ascii=False)

    def test_every_golden_triple_has_document_evidence(self):
        """golden 自检：每条标准答案都能在文档中定位到同句证据（数据集一致性前提）"""
        for g in GOLDEN:
            assert quote_for(g), f"无同句证据: {g}"

    def test_evaluate_metrics(self):
        """评估器指标口径：全对 F1=1；漏抽 recall 降；多抽 precision 降"""
        assert evaluate(GOLDEN, GOLDEN)["f1"] == 1.0
        r = evaluate([], GOLDEN)
        assert r["recall"] == 0.0 and r["precision"] == 0.0
        r = evaluate(GOLDEN + [{"head": "幻觉", "head_type": "Person",
                                "relation": "worksAt", "tail": "不存在",
                                "tail_type": "Organization"}], GOLDEN)
        assert r["recall"] == 1.0 and r["precision"] < 1.0 and r["f1"] < 1.0
        assert r["unexpected"] and r["unexpected"][0]["head"] == "幻觉"
