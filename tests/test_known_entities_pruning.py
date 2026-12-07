"""known_entities Top-K 裁剪测试"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp.server import _prune_known_entities


def make_registry(n=100):
    """生成 n 个与文本无关的实体 + 2 个相关实体"""
    reg = {}
    for i in range(n):
        reg[f"org:{i:03d}"] = {
            "entity_id": f"org:{i:03d}", "type": "Organization",
            "name": f"无关公司{i:03d}", "aliases": [],
        }
    reg["org:hit"] = {"entity_id": "org:hit", "type": "Organization",
                      "name": "智谱AI", "aliases": ["智谱华章"]}
    reg["per:hit"] = {"entity_id": "per:hit", "type": "Person",
                      "name": "张三", "aliases": []}
    return reg


TEXT = "张三在智谱AI担任CTO。"


class TestPruneKnownEntities:
    def test_substring_hits_included(self):
        pruned = _prune_known_entities(TEXT, make_registry())
        ids = [e["entity_id"] for e in pruned]
        assert "org:hit" in ids and "per:hit" in ids

    def test_relevant_entities_rank_before_tail_fill(self):
        pruned = _prune_known_entities(TEXT, make_registry(100))
        ids = [e["entity_id"] for e in pruned]
        assert "org:000" in ids  # 尾部按创建序补齐
        assert ids.index("org:hit") < ids.index("org:000")

    def test_max_entities_cap(self):
        pruned = _prune_known_entities(TEXT, make_registry(100), max_entities=30)
        assert len(pruned) <= 30

    def test_empty_registry_returns_empty(self):
        assert _prune_known_entities("任意文本", {}) == []

    def test_empty_text_falls_back_to_recent(self):
        # 20 个实体 → floor = max(10, 20//4) = 10，只走 recent 兜底
        pruned = _prune_known_entities("", make_registry(20))
        assert 0 < len(pruned) <= 10
        assert all(e["relevance"] == "recent" for e in pruned)

    def test_relevance_field_present(self):
        pruned = _prune_known_entities(TEXT, make_registry())
        assert all("relevance" in e for e in pruned)
        by_id = {e["entity_id"]: e for e in pruned}
        assert by_id["org:hit"]["relevance"] == "substring"

    def test_entry_shape_matches_legacy_known_entities(self):
        # 与旧字段结构兼容：entity_id/name/type/aliases 必在（relevance 是新增）
        pruned = _prune_known_entities(TEXT, make_registry())
        for e in pruned:
            assert set(e.keys()) == {"entity_id", "name", "type", "aliases", "relevance"}
            assert isinstance(e["aliases"], list)
