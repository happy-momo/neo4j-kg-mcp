"""模板工具 token 经济性：列表只给摘要，全文按需获取"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp import server
from kg_mcp.schema_manager import SCHEMA_TEMPLATES


class TestListSchemaTemplates:
    def test_returns_json_summary_without_full_yaml(self):
        resp = json.loads(server.list_schema_templates())
        names = [t["name"] for t in resp["templates"]]
        assert names == list(SCHEMA_TEMPLATES.keys())
        assert "hint" in resp and "get_schema_template" in resp["hint"]
        # 摘要中不携带任何 YAML 代码块
        assert "```" not in json.dumps(resp, ensure_ascii=False)
        for t in resp["templates"]:
            assert isinstance(t["entity_types"], int) and t["entity_types"] > 0
            assert isinstance(t["relationships"], int) and t["relationships"] > 0
            assert t["description"]

    def test_summary_smaller_than_full_yaml(self):
        summary_len = len(server.list_schema_templates())
        full_len = sum(len(t["yaml"]) for t in SCHEMA_TEMPLATES.values())
        assert summary_len < full_len


class TestGetSchemaTemplate:
    def test_returns_parseable_yaml_for_known_name(self):
        import yaml
        text = server.get_schema_template("人员组织关系")
        data = yaml.safe_load(text)
        assert "entities" in data and "relationships" in data

    def test_unknown_name_lists_available(self):
        out = server.get_schema_template("不存在的模板")
        assert "未知模板" in out
        for name in SCHEMA_TEMPLATES:
            assert name in out
