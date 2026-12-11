"""Schema 解析/校验/三元组校验测试"""

import pytest

from kg_mcp.schema_manager import (
    SchemaValidationError,
    get_template_yaml,
    parse_and_validate_schema,
    validate_triples,
)


class TestParseAndValidateSchema:

    def test_valid_schema(self, valid_schema_yaml):
        schema = parse_and_validate_schema(valid_schema_yaml)
        assert set(schema.entity_names) == {"Person", "Company"}
        assert schema.relationships["worksAt"] == {"head": "Person", "tail": "Company"}

    def test_invalid_yaml(self):
        with pytest.raises(SchemaValidationError) as exc:
            parse_and_validate_schema("entities: [{{{bad")
        assert "YAML 解析失败" in exc.value.errors[0]

    def test_missing_entities(self):
        with pytest.raises(SchemaValidationError) as exc:
            parse_and_validate_schema("relationships: []")
        assert any("entities" in e for e in exc.value.errors)

    def test_relation_endpoint_not_defined(self):
        yaml_text = """entities:
  - name: Person
    properties: [name]
relationships:
  - {head: Company, relation: worksAt, tail: Person}
"""
        with pytest.raises(SchemaValidationError) as exc:
            parse_and_validate_schema(yaml_text)
        assert any("Company" in e and "未在 entities" in e for e in exc.value.errors)

    def test_duplicate_relation(self):
        yaml_text = """entities:
  - name: Person
    properties: [name]
relationships:
  - {head: Person, relation: knows, tail: Person}
  - {head: Person, relation: knows, tail: Person}
"""
        with pytest.raises(SchemaValidationError) as exc:
            parse_and_validate_schema(yaml_text)
        assert any("重复定义" in e for e in exc.value.errors)

    def test_illegal_identifier(self):
        yaml_text = """entities:
  - name: Person
    properties: [name]
relationships:
  - {head: Person, relation: "my-rel", tail: Person}
"""
        with pytest.raises(SchemaValidationError) as exc:
            parse_and_validate_schema(yaml_text)
        assert any("my-rel" in e for e in exc.value.errors)

    def test_error_messages_mention_available_types(self):
        """错误清单应包含可用类型，供 Agent 修正"""
        yaml_text = """entities:
  - name: Person
    properties: [name]
relationships:
  - {head: Person, relation: likes, tail: Animal}
"""
        with pytest.raises(SchemaValidationError) as exc:
            parse_and_validate_schema(yaml_text)
        assert any("Animal" in e and "Person" in e for e in exc.value.errors)


class TestValidateTriples:

    def _t(self, **overrides):
        base = {
            "head": "张三", "head_type": "Person", "head_properties": {"age": "30"},
            "relation": "worksAt", "tail": "ACME", "tail_type": "Company",
            "tail_properties": {"industry": "科技"},
        }
        base.update(overrides)
        return base

    def test_accepts_valid_triple(self, valid_schema_yaml):
        schema = parse_and_validate_schema(valid_schema_yaml)
        result = validate_triples([self._t()], schema)
        assert result.accepted_count == 1
        assert not result.rejected

    def test_duplicate_triples_are_deduplicated(self, valid_schema_yaml):
        schema = parse_and_validate_schema(valid_schema_yaml)
        triple = self._t()
        result = validate_triples([triple, dict(triple)], schema)
        assert result.accepted_count == 1
        assert result.duplicate_count == 1

    def test_typed_properties_are_validated_and_preserved(self):
        yaml_text = """entities:
  - name: Person
    properties:
      - {name: age, type: integer}
      - {name: active, type: boolean}
relationships:
  - {head: Person, relation: knows, tail: Person}
"""
        schema = parse_and_validate_schema(yaml_text)
        result = validate_triples([{
            "head": "A", "head_type": "Person",
            "head_properties": {"age": 30, "active": True},
            "relation": "knows", "tail": "B", "tail_type": "Person",
            "tail_properties": {},
        }], schema)
        assert result.accepted_count == 1
        bad = validate_triples([{
            "head": "A", "head_type": "Person",
            "head_properties": {"age": "30"},
            "relation": "knows", "tail": "B", "tail_type": "Person",
            "tail_properties": {},
        }], schema)
        assert bad.accepted_count == 0
        assert "integer" in bad.rejected[0].reason

    def test_rejects_unknown_entity_type(self, valid_schema_yaml):
        schema = parse_and_validate_schema(valid_schema_yaml)
        result = validate_triples([self._t(head_type="Animal")], schema)
        assert result.accepted_count == 0
        assert "Animal" in result.rejected[0].reason

    def test_rejects_unknown_relation(self, valid_schema_yaml):
        schema = parse_and_validate_schema(valid_schema_yaml)
        result = validate_triples([self._t(relation="owns")], schema)
        assert "owns" in result.rejected[0].reason

    def test_rejects_endpoint_mismatch(self, valid_schema_yaml):
        # knows 要求 Person -> Person，实际 Person -> Company
        schema = parse_and_validate_schema(valid_schema_yaml)
        result = validate_triples([self._t(relation="knows")], schema)
        assert result.accepted_count == 0
        assert "端点" in result.rejected[0].reason or "worksAt" not in result.rejected[0].reason

    def test_rejects_bad_prop_key(self, valid_schema_yaml):
        schema = parse_and_validate_schema(valid_schema_yaml)
        result = validate_triples([self._t(head_properties={"1bad": "x"})], schema)
        assert "1bad" in result.rejected[0].reason

    def test_normalizes_camel_case_keys(self, valid_schema_yaml):
        schema = parse_and_validate_schema(valid_schema_yaml)
        triple = {
            "head": "张三", "headType": "Person", "headProperties": {},
            "relation": "worksAt", "tail": "ACME", "tailType": "Company",
            "tailProperties": {},
        }
        result = validate_triples([triple], schema)
        assert result.accepted_count == 1

    def test_rejects_missing_head(self, valid_schema_yaml):
        schema = parse_and_validate_schema(valid_schema_yaml)
        result = validate_triples([self._t(head="")], schema)
        assert "head" in result.rejected[0].reason


class TestTemplates:

    def test_all_templates_valid(self):
        """所有内置模板必须通过校验"""
        from kg_mcp.schema_manager import SCHEMA_TEMPLATES
        for name, tpl in SCHEMA_TEMPLATES.items():
            schema = parse_and_validate_schema(tpl["yaml"])
            assert schema.entity_names, f"模板 {name} 无实体"
            assert schema.relation_names, f"模板 {name} 无关系"

    def test_get_template_yaml(self):
        assert get_template_yaml("人员组织关系") is not None
        assert get_template_yaml("不存在") is None
