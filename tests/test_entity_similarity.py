"""entity_similarity 相似度模块测试"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp.entity_similarity import find_candidates, similar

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


class TestSubstringAliasChannel:
    """真子串别名通道：短名是长名的子串 → 必须回流 suspect（别名型重复）。

    背景：containment×0.9 打分下 0.25×0.9≈0.4 < 0.72 阈值，导致
    "腾讯" vs "腾讯控股有限公司"、"涿县" vs "涿郡涿县" 这类别名
    静默新建重复节点（README 承诺的行为与实现不符）。
    """

    def test_short_brand_vs_full_company_name_is_candidate(self):
        # 真子串：腾讯 ⊂ 腾讯控股有限公司 → 候选回流
        registry = {"org:t": {"entity_id": "org:t", "type": "Organization",
                              "name": "腾讯控股有限公司", "aliases": []}}
        cands = find_candidates("腾讯", registry, "Organization", threshold=0.72)
        assert "org:t" in [c["entity_id"] for c in cands]
        # 无子串关系的名字不受影响
        assert find_candidates("阿里巴巴集团", registry, "Organization") == []

    def test_containment_pairs_reach_threshold(self):
        # 与 REGISTRY 无关的直接包含对：短串⊂长串 → similar() 必须按子串通道计满分域
        from kg_mcp.entity_similarity import similar
        # 设计：真子串时 score = containment，且相似度通道对"别名型包含"
        # 不再用 0.9 折扣压缩——由 find_candidates 的子串旁路保证触发
        s = similar("涿县", "涿郡涿县")
        assert 0.0 < s < 1.0  # containment=2/4=0.5

    def test_prefix_substring_is_candidate(self):
        # "智谱" ⊂ "智谱AI"：前缀型别名 → 候选
        cands = find_candidates("智谱", REGISTRY, "Organization", threshold=0.72)
        ids = [c["entity_id"] for c in cands]
        assert "org:aaa" in ids

    def test_suffix_substring_is_candidate(self):
        # "华章科技" ⊂ "智谱华章科技有限公司"：中缀/后缀型别名 → 候选
        cands = find_candidates("华章科技", REGISTRY, "Organization", threshold=0.72)
        ids = [c["entity_id"] for c in cands]
        assert "org:ddd" in ids

    def test_tiny_substring_still_triggers(self):
        # 极短子串（单字）也触发——宁可回流误报让 Agent confirm，
        # 不可静默新建重复节点。但完全无子串关系的名字不触发。
        cands = find_candidates("巴", REGISTRY, "Organization", threshold=0.72)
        assert "org:bbb" in [c["entity_id"] for c in cands]

    def test_no_substring_relation_stays_silent(self):
        # 无包含关系、字面不相似 → 不回流（保持既有降噪行为）
        assert find_candidates("特朗普大厦", REGISTRY, "Organization") == []

    def test_reverse_containment_mention_contains_name(self):
        # mention 包含已有实体名（"腾讯控股有限公司广州分公司" ⊃ "腾讯"）
        # 现有 REGISTRY 无此对，构造验证方向性：双向包含都算别名型
        registry = {"org:x": {"entity_id": "org:x", "type": "Organization",
                              "name": "腾讯", "aliases": []}}
        cands = find_candidates("腾讯控股有限公司广州分公司", registry, "Organization", threshold=0.72)
        assert "org:x" in [c["entity_id"] for c in cands]
