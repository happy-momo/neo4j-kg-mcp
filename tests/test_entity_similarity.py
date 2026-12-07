"""entity_similarity 相似度模块测试"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp.entity_similarity import similar, find_candidates


REGISTRY = {
    "org:aaa": {"entity_id": "org:aaa", "type": "Organization", "name": "智谱AI", "aliases": ["智谱华章"]},
    "org:bbb": {"entity_id": "org:bbb", "type": "Organization", "name": "阿里巴巴集团", "aliases": []},
    "per:ccc": {"entity_id": "per:ccc", "type": "Person", "name": "张三", "aliases": ["老张"]},
    "org:ddd": {"entity_id": "org:ddd", "type": "Organization", "name": "智谱华章科技有限公司", "aliases": []},
}


class TestSimilar:
    def test_identical_strings_score_one(self):
        assert similar("智谱AI", "智谱AI") == 1.0

    def test_whitespace_and_case_normalized(self):
        # 空格与大小写归一化后相等
        assert similar("ACME 科技", "acme科技") == 1.0

    def test_partial_similarity_between_zero_and_one(self):
        s = similar("智谱AI公司", "智谱AI")
        assert 0.5 < s < 1.0

    def test_completely_different_scores_low(self):
        assert similar("阿里巴巴集团", "张三") < 0.2

    def test_empty_string_safe(self):
        assert similar("", "智谱AI") == 0.0
        assert similar("", "") == 0.0


class TestFindCandidates:
    def test_exact_alias_mention_excluded_from_candidates(self):
        # "老张" 与 per:ccc 的别名精确相等 → 排除，不是候选
        assert find_candidates("老张", REGISTRY, "Person") == []

    def test_similar_name_returns_candidates(self):
        # "智谱人工智能公司" 与 "智谱AI"/"智谱华章科技有限公司" 字符相似但不精确相等
        cands = find_candidates("智谱人工智能", REGISTRY, "Organization", threshold=0.3)
        ids = [c["entity_id"] for c in cands]
        assert "org:aaa" in ids or "org:ddd" in ids
        assert all(c["score"] >= 0.3 for c in cands)

    def test_default_threshold_filters(self):
        # 默认阈值 0.72：完全无关的名字不进候选
        assert find_candidates("特朗普大厦", REGISTRY, "Organization") == []

    def test_different_type_never_a_candidate(self):
        assert find_candidates("张三", REGISTRY, "Location") == []

    def test_no_similar_entity_returns_empty(self):
        assert find_candidates("完全无关的名字xyz", REGISTRY, "Organization") == []

    def test_candidates_sorted_desc_and_capped(self):
        cands = find_candidates("智谱", REGISTRY, "Organization", threshold=0.1, top_k=2)
        scores = [c["score"] for c in cands]
        assert scores == sorted(scores, reverse=True)
        assert len(cands) <= 2

    def test_candidates_carry_entity_id_name_score(self):
        cands = find_candidates("智谱人工智能", REGISTRY, "Organization", threshold=0.3)
        for c in cands:
            assert set(c.keys()) == {"entity_id", "name", "score"}
