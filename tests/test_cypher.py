"""Cypher 生成测试"""

from kg_mcp.cypher import generate_batch_queries, generate_upsert_query, sanitize_identifier


class TestSanitizeIdentifier:

    def test_basic(self):
        assert sanitize_identifier("Person") == "Person"

    def test_removes_illegal(self):
        assert sanitize_identifier("my-rel") == "myrel"
        assert sanitize_identifier("a b") == "ab"

    def test_leading_digit(self):
        assert sanitize_identifier("1abc") == "_1abc"

    def test_empty(self):
        assert sanitize_identifier("") == ""


class TestGenerateUpsertQuery:

    def test_basic_merge(self):
        q = generate_upsert_query({
            "head": "张三", "head_type": "Person", "head_properties": {},
            "relation": "worksAt", "tail": "ACME", "tail_type": "Company",
            "tail_properties": {},
        })
        assert "MERGE (h:Person {name: $head_name})" in q.query
        assert "MERGE (t:Company {name: $tail_name})" in q.query
        assert "MERGE (h)-[:worksAt]->(t)" in q.query
        assert q.parameters == {"head_name": "张三", "tail_name": "ACME"}

    def test_properties_parameterized(self):
        q = generate_upsert_query({
            "head": "张三", "head_type": "Person",
            "head_properties": {"age": "30", "name": "应被忽略"},
            "relation": "worksAt", "tail": "ACME", "tail_type": "Company",
            "tail_properties": {},
        })
        assert "h.age = $head_age" in q.query
        assert q.parameters["head_age"] == "30"
        # name 键被忽略（作为 MERGE 主键）
        assert "h.name" not in q.query

    def test_numeric_boolean_and_list_properties_keep_native_types(self):
        q = generate_upsert_query({
            "head": "张三", "head_type": "Person",
            "head_properties": {"age": 30, "active": True, "scores": [90, 95]},
            "relation": "worksAt", "tail": "ACME", "tail_type": "Company",
            "tail_properties": {},
        })
        assert q.parameters["head_age"] == 30
        assert q.parameters["head_active"] is True
        assert q.parameters["head_scores"] == [90, 95]

    def test_canonical_entities_and_evidence_are_parameterized(self):
        q = generate_upsert_query({
            "head": "张三", "head_type": "Person",
            "head_canonical_id": "person:zhang",
            "head_properties": {},
            "relation": "worksAt", "tail": "ACME", "tail_type": "Company",
            "tail_canonical_id": "company:acme",
            "tail_properties": {},
            "job_id": "j-123",
            "document_id": "doc:abc",
            "chunk_index": 2,
            "evidence_quote": "张三在ACME工作",
            "confidence": 0.95,
        })
        assert "entity_id" in q.query
        assert q.parameters["head_entity_id"] == "person:zhang"
        assert q.parameters["tail_entity_id"] == "company:acme"
        assert q.parameters["relation_properties"]["job_id"] == "j-123"
        assert q.parameters["relation_properties"]["evidence_quote"] == "张三在ACME工作"

    def test_no_injection_via_prop_value(self):
        """属性值含 Cypher 语法时不影响查询结构（参数化传递）"""
        q = generate_upsert_query({
            "head": "x', DETACH DELETE h //", "head_type": "Person",
            "head_properties": {"age": "1'}) DETACH DELETE h //"},
            "relation": "knows", "tail": "y", "tail_type": "Person",
            "tail_properties": {},
        })
        # 值只能出现在 parameters 中，不出现在查询文本
        assert "DETACH" not in q.query
        assert any("DETACH" in str(v) for v in q.parameters.values())

    def test_no_injection_via_type(self):
        """类型已在上游校验，但生成层仍需兜底清洗（非法字符被剔除，无法注入）"""
        q = generate_upsert_query({
            "head": "x", "head_type": "Person DETACH DELETE h",
            "head_properties": {}, "relation": "knows",
            "tail": "y", "tail_type": "Person", "tail_properties": {},
        })
        # 清洗后非法字符全部剔除，只剩字母数字下划线拼成的单词标签，语法结构不被破坏
        assert "MERGE (h:" in q.query
        assert " " not in q.query.split("MERGE (h:")[1].split(" {")[0]
        assert "->(t)" in q.query


class TestBatch:

    def test_batch_split(self):
        triples = [{
            "head": f"p{i}", "head_type": "Person", "head_properties": {},
            "relation": "knows", "tail": f"q{i}", "tail_type": "Person",
            "tail_properties": {},
        } for i in range(120)]
        batches = generate_batch_queries(triples, batch_size=50)
        assert len(batches) == 3
        assert [len(b) for b in batches] == [50, 50, 20]
