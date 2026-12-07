"""MCP Prompt：抽取指令作为一等公民，支持聚焦定制"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp import server

SCHEMA_YAML = """
entities:
  - name: Person
    properties: [name]
  - name: Organization
    properties: [name]
relationships:
  - {head: Person, relation: worksAt, tail: Organization}
"""


class TestExtractionPrompt:
    def test_prompt_registered_and_listed(self):
        import anyio
        prompts = anyio.run(server.mcp.list_prompts)
        names = [p.name for p in prompts]
        assert "kg_extraction_prompt" in names

    def test_returns_instructions_with_schema_constraints(self):
        out = server.kg_extraction_prompt(SCHEMA_YAML)
        assert "三元组" in out
        assert "worksAt" in out          # Schema 约束已内嵌
        assert "Person" in out

    def test_focus_appended(self):
        plain = server.kg_extraction_prompt(SCHEMA_YAML)
        focused = server.kg_extraction_prompt(SCHEMA_YAML, focus="只抽取 Person->Organization 关系")
        assert "只抽取 Person->Organization 关系" in focused
        assert focused.startswith(plain)

    def test_invalid_schema_returns_error_text(self):
        out = server.kg_extraction_prompt("entities: []")
        assert "Schema" in out and ("校验失败" in out or "无效" in out)
