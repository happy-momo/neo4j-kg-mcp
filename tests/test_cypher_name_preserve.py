"""generate_upsert_query name 保留与 aliases 写入测试

缺陷 2：带 canonical_id 的 MERGE 无条件 SET h.name = $head_name，
后提交的别名 mention（腾讯）覆盖先建主名（腾讯控股有限公司）→
节点主名取决于提交顺序。且 registry 收编的 alias 从不写进节点属性。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp.cypher import generate_upsert_query


def _triple(**over):
    t = {
        "head": "腾讯", "head_type": "Organization",
        "head_properties": {}, "relation": "owns",
        "tail": "微信", "tail_type": "Product", "tail_properties": {},
        "head_canonical_id": "org:abc", "tail_canonical_id": "product:xyz",
        "head_aliases": ["腾讯控股有限公司", "Tencent"],
        "tail_aliases": [],
    }
    t.update(over)
    return t


class TestHeadNamePreservation:
    def test_canonical_hit_does_not_overwrite_name(self):
        # canonical_id 命中已有节点：name 用 coalesce——已有 name 不被别名覆盖
        q = generate_upsert_query(_triple())
        assert "coalesce(h.name, $head_name)" in q.query
        assert "SET h.name = $head_name" not in q.query

    def test_new_node_without_canonical_sets_name(self):
        # 无 canonical_id（新建路径，MERGE on name）：name 必须写入
        q = generate_upsert_query(_triple(head_canonical_id=None,
                                          tail_canonical_id=None))
        assert "MERGE (h:Organization {name: $head_name})" in q.query
        # 新建路径没有既存 name，等值 SET 是允许的实现，但 MERGE on name 本身保证主名
        assert "coalesce" not in q.query

    def test_params_still_carry_head_name(self):
        q = generate_upsert_query(_triple())
        assert q.parameters["head_name"] == "腾讯"

    def test_tail_name_preserved_too(self):
        q = generate_upsert_query(_triple())
        assert "coalesce(t.name, $tail_name)" in q.query

    def test_idempotent_rerun_keeps_first_name(self):
        # 幂等重放（同 canonical_id、不同 mention 顺序）语义：先到先得主名
        q1 = generate_upsert_query(_triple(head="腾讯控股有限公司",
                                           head_aliases=["腾讯"]))
        q2 = generate_upsert_query(_triple(head="腾讯",
                                           head_aliases=["腾讯控股有限公司"]))
        # 两条查询都不得有对已存在 name 的等值覆盖
        assert "SET h.name = $head_name" not in q1.query
        assert "SET h.name = $head_name" not in q2.query


class TestAliasesToNode:
    def test_head_aliases_written_to_node(self):
        q = generate_upsert_query(_triple())
        # aliases 通过参数写入，list 协调合并
        assert q.parameters.get("head_aliases") == ["腾讯控股有限公司", "Tencent"]
        assert "head_aliases" in q.query

    def test_tail_aliases_written_to_node(self):
        q = generate_upsert_query(_triple(tail_aliases=["WeChat"]))
        assert q.parameters.get("tail_aliases") == ["WeChat"]
        assert "tail_aliases" in q.query

    def test_aliases_merged_not_overwritten(self):
        # 节点已有的 aliases 数组与新 aliases 做并集，不覆盖既有别名
        q = generate_upsert_query(_triple())
        assert "+" in q.query  # list 拼接
        # 参数是 list
        assert isinstance(q.parameters["head_aliases"], list)

    def test_empty_aliases_noop(self):
        # 空别名列表不产生子句、不写入参数
        q = generate_upsert_query(_triple(head_aliases=[]))
        assert "head_aliases" not in q.query
        assert "head_aliases" not in q.parameters

    def test_no_canonical_no_aliases_clause(self):
        # 新建路径（无 canonical_id）不写 aliases 子句——首名即主名
        q = generate_upsert_query(_triple(head_canonical_id=None))
        assert "head_aliases" not in q.query
