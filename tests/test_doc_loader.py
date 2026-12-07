"""doc_loader 分块约束测试（真实 e2e 发现的 bug 回归）"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp.doc_loader import load_and_chunk, smart_text_segmentation


class TestMaxChunkSizeInvariant:
    def test_final_min_merge_never_exceeds_max(self):
        """短段落多、min 合并触发时，任何块都不得超过 max_chunk_size"""
        paras = [f"这是第{i}个段落，内容较短但独立。补充：{('细节说明%d。' % i) * 5}" for i in range(6)]
        text = "\n".join(paras)
        chunks = smart_text_segmentation(text, max_chunk_size=200, min_chunk_size=200, overlap=0)
        assert len(chunks) > 1, "短段落场景应产生多块"
        for c in chunks:
            assert len(c) <= 200, f"块长 {len(c)} 超过 max_chunk_size=200: {c[:50]}"

    def test_single_short_paragraphs_stay_split(self):
        text = "\n".join(["段落甲。" + "甲" * 150, "段落乙。" + "乙" * 150, "段落丙。" + "丙" * 150])
        chunks = smart_text_segmentation(text, max_chunk_size=200, min_chunk_size=200, overlap=0)
        assert len(chunks) >= 2
        assert all(len(c) <= 200 for c in chunks)

    def test_load_and_chunk_respects_chunk_size(self):
        doc = {"type": "text", "content": "\n".join(
            f"员工{i}在公司{i%3}任职，负责项目{i}，年度考核良好。" for i in range(10))}
        chunks, err = load_and_chunk(doc, max_chunk_size=150, min_chunk_size=min(500, 150), overlap=0)
        assert err is None
        assert len(chunks) >= 2
        assert all(len(c) <= 150 for c in chunks), [len(c) for c in chunks]

    def test_max_invariant_with_overlap_enabled(self):
        """开启 overlap 时块长不变量同样成立（回填后 ≤ max）"""
        paras = [f"这是第{i}个段落，内容较长一些以便分块。补充：{('细节说明%d。' % i) * 8}" for i in range(8)]
        text = "\n".join(paras)
        chunks = smart_text_segmentation(text, max_chunk_size=300, min_chunk_size=100, overlap=80)
        assert len(chunks) > 1
        assert all(len(c) <= 300 for c in chunks), [len(c) for c in chunks]


class TestClampLimitStandaloneCall:
    """真实 e2e 发现：standalone CALL 直接接 LIMIT 是 Neo4j 语法错误"""

    def _store(self):
        from kg_mcp.graph_store import GraphStore
        return GraphStore()

    def test_standalone_call_gets_yield_return_wrapped(self):
        from kg_mcp.graph_store import GraphStore
        gs = GraphStore()
        out = gs._clamp_limit("CALL db.labels()", "CALL DB.LABELS()", 100)
        # Neo4j 5: CALL 后不能直接 LIMIT，也不能 YIELD *，须显式列名
        assert out == "CALL db.labels() YIELD label RETURN * LIMIT 100", out

    def test_standalone_call_unknown_proc_conservative(self):
        from kg_mcp.graph_store import GraphStore
        gs = GraphStore()
        # 白名单外的程序（理论不可达）→ 不包装不夹紧
        out = gs._clamp_limit("CALL db.someOtherProc()", "CALL DB.SOMEOTHERPROC()", 100)
        assert out == "CALL db.someOtherProc()"

    def test_call_with_return_keeps_plain_limit(self):
        from kg_mcp.graph_store import GraphStore
        gs = GraphStore()
        out = gs._clamp_limit(
            "CALL db.labels() YIELD label RETURN count(label) AS c",
            "CALL DB.LABELS() YIELD LABEL RETURN COUNT(LABEL) AS C", 100)
        assert out.endswith("LIMIT 100")
        assert "YIELD * RETURN *" not in out

    def test_call_with_existing_limit_untouched_shape(self):
        from kg_mcp.graph_store import GraphStore
        gs = GraphStore()
        out = gs._clamp_limit(
            "CALL db.labels() YIELD label RETURN label LIMIT 5",
            "CALL DB.LABELS() YIELD LABEL RETURN LABEL LIMIT 5", 100)
        assert "LIMIT 5" in out or "LIMIT 100" in out


class TestShowCommandsAllowed:
    """真实 e2e 发现：Neo4j 5 移除 db.schema/db.indexes/db.constraints，改用 SHOW"""

    def test_show_indexes_passes_whitelist(self):
        from kg_mcp.graph_store import GraphStore
        gs = GraphStore()
        gs._driver = None  # 不触发真连接；只测 query_readonly 的白名单逻辑前半段
        # 直接测白名单校验段：构造已配置状态用 mock
        from unittest.mock import MagicMock
        session = MagicMock()
        session.__enter__.return_value = session
        session.run.return_value = []
        gs._driver = MagicMock()
        gs._driver.session.return_value = session
        records, err = gs.query_readonly("SHOW INDEXES")
        assert err is None, err

    def test_show_constraints_clamped(self):
        from kg_mcp.graph_store import GraphStore
        gs = GraphStore()
        from unittest.mock import MagicMock
        session = MagicMock()
        session.__enter__.return_value = session
        session.run.return_value = []
        gs._driver = MagicMock()
        gs._driver.session.return_value = session
        records, err = gs.query_readonly("SHOW CONSTRAINTS", limit=50)
        assert err is None
        executed = session.run.call_args[0][0]
        # SHOW 不能直接接 LIMIT：须 YIELD * RETURN * 包装
        assert executed == "SHOW CONSTRAINTS YIELD * RETURN * LIMIT 50", executed

    def test_standalone_db_labels_yield_column(self):
        from kg_mcp.graph_store import GraphStore
        gs = GraphStore()
        out = gs._clamp_limit("CALL db.labels()", "CALL DB.LABELS()", 100)
        assert out == "CALL db.labels() YIELD label RETURN * LIMIT 100"
