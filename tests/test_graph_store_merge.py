"""merge_entity_nodes 图层合并测试（mock driver，验证 Cypher 结构与事务语义）"""
import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp.graph_store import GraphStore


def _fake_counters(rels_created=0, rels_deleted=0, props=0, nodes_deleted=0):
    c = MagicMock()
    c.relationships_created = rels_created
    c.relationships_deleted = rels_deleted
    c.properties_set = props
    c.nodes_deleted = nodes_deleted
    return c


class TestMergeEntityNodes:
    def _store_with_mock_tx(self):
        gs = GraphStore()
        gs._driver = MagicMock()
        session = MagicMock()
        # with session as s: 走 __enter__，需返回 session 本身
        session.__enter__.return_value = session
        gs._driver.session.return_value = session
        tx = MagicMock()
        session.begin_transaction.return_value = tx
        return gs, tx

    def test_rejects_unconfigured(self):
        gs = GraphStore()  # _driver is None
        ok, msg = gs.merge_entity_nodes("a", "b")
        assert ok is False
        assert "未配置" in msg

    def test_rejects_same_ids(self):
        gs, tx = self._store_with_mock_tx()
        ok, msg = gs.merge_entity_nodes("org:x", "org:x")
        assert ok is False
        assert tx.run.called is False

    def test_reads_props_and_rel_types_in_transaction(self):
        gs, tx = self._store_with_mock_tx()
        tx.run.return_value = MagicMock(
            consume=MagicMock(return_value=MagicMock(counters=_fake_counters())),
            __iter__=lambda self: iter([]),
        )
        ok, msg = gs.merge_entity_nodes("org:aaa", "org:bbb")
        assert ok is True
        assert tx.commit.called and not tx.rollback.called
        # 首条查询读两侧属性
        first_call = tx.run.call_args_list[0]
        assert "properties(n)" in first_call[0][0]

    def test_no_rel_types_skips_migration(self):
        gs, tx = self._store_with_mock_tx()
        # 属性查询返回空行；关系类型查询返回空
        empty_result = MagicMock(consume=MagicMock(return_value=MagicMock(counters=_fake_counters())))
        empty_result.__iter__ = lambda self: iter([])
        tx.run.return_value = empty_result
        ok, msg = gs.merge_entity_nodes("org:aaa", "org:bbb")
        assert ok is True
        # 属性读取 + 关系类型查询 + 合并删除语句 = 3 条 run；无关系类型 → 无中间迁移语句
        assert tx.run.call_count == 3

    def test_rollback_on_failure(self):
        gs, tx = self._store_with_mock_tx()
        tx.run.side_effect = RuntimeError("boom")
        ok, msg = gs.merge_entity_nodes("org:aaa", "org:bbb")
        assert ok is False
        assert tx.rollback.called and not tx.commit.called

    def test_params_always_parameterized(self):
        gs, tx = self._store_with_mock_tx()
        empty_result = MagicMock(consume=MagicMock(return_value=MagicMock(counters=_fake_counters())))
        empty_result.__iter__ = lambda self: iter([])
        tx.run.return_value = empty_result
        gs.merge_entity_nodes("org:aaa", "org:bbb")
        for call in tx.run.call_args_list:
            query, params = call[0][0], call[1]
            # 所有引用 $xxx 的占位符必须以参数提供（不允许裸值内插 id）
            import re as _re
            placeholders = set(_re.findall(r"\$(\w+)", query))
            for ph in placeholders:
                assert ph in params, f"占位符 ${ph} 未参数化: {query[:60]}"


class TestMergePreservesSourceNameAsAlias(TestMergeEntityNodes):
    """图层合并应把 source.name 收进 target.aliases 属性（与 registry 收编对齐），
    且 target.name 不被覆盖。缺省实现只做 SET t += $missing，source.name 因
    target 已有 name 被丢弃 → 图层 aliases 恒为空。"""

    def _run_merge(self, src_props, tgt_props):
        gs, tx = self._store_with_mock_tx()
        probe_row_src = {"eid": "org:src", "p": src_props}
        probe_row_tgt = {"eid": "org:tgt", "p": tgt_props}
        empty = MagicMock(consume=MagicMock(return_value=MagicMock(counters=_fake_counters())))
        calls = []

        def fake_run(query, **params):
            calls.append((query, params))
            if "properties(n)" in query:
                return MagicMock(__iter__=lambda self: iter([probe_row_src, probe_row_tgt]))
            if "RETURN DISTINCT type(r)" in query:
                return MagicMock(__iter__=lambda self: iter([]))
            return empty

        tx.run.side_effect = fake_run
        ok, msg = gs.merge_entity_nodes("org:src", "org:tgt")
        assert ok is True
        return calls

    def test_source_name_appended_to_target_aliases(self):
        calls = self._run_merge(
            src_props={"name": "腾讯", "entity_id": "org:src"},
            tgt_props={"name": "腾讯控股有限公司", "entity_id": "org:tgt"},
        )
        merge_calls = [(q, p) for q, p in calls if "SET t += $missing" in q]
        assert merge_calls, "属性合并查询应执行"
        query, params = merge_calls[0]
        # 查询必须把 source.name 并进 target.aliases（list 协调），不能丢弃
        assert "$merge_aliases" in query, f"合并查询应包含 aliases 收编子句: {query}"
        assert params["merge_aliases"] == ["腾讯"]
        # target.name 不被覆盖
        assert "name" not in params["missing"]

    def test_source_name_deduped_against_existing_aliases(self):
        calls = self._run_merge(
            src_props={"name": "腾讯", "entity_id": "org:src"},
            tgt_props={"name": "腾讯控股有限公司", "entity_id": "org:tgt",
                       "aliases": ["腾讯"]},
        )
        merge_calls = [(q, p) for q, p in calls if "SET t += $missing" in q]
        query, params = merge_calls[0]
        # 已有同名别名 → merge_aliases 为空列表（查询仍可执行，收编空集无操作）
        assert params["merge_aliases"] == []
