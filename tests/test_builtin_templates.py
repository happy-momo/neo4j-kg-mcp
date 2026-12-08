"""内置 schema 模板：所有模板 YAML 必须可直接通过本体校验。

守卫测试——模板是手写 YAML，端点引用错漏（head/tail 未定义等）会直接
导致 get_schema_template → start_extraction 链路在用户侧校验失败。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp import server
from kg_mcp.schema_manager import SCHEMA_TEMPLATES, parse_and_validate_schema

# 本测试锁定的模板集：新增模板时同步补充
EXPECTED_TEMPLATES = {
    "人员组织关系", "产品供应链", "学术论文引用", "医疗健康知识",
    "电商零售", "金融投资", "网络安全威胁情报", "生物分子通路",
    "软件系统架构", "影视作品",
}


class TestBuiltinTemplatesValid:
    def test_every_template_yaml_passes_validation(self):
        """每个内置模板的 YAML 都必须通过 parse_and_validate_schema"""
        for name, tpl in SCHEMA_TEMPLATES.items():
            schema = parse_and_validate_schema(tpl["yaml"])  # 不应抛 SchemaValidationError
            assert schema.entities, name
            assert schema.relationships, name

    def test_template_descriptions_present(self):
        for name, tpl in SCHEMA_TEMPLATES.items():
            assert tpl.get("description"), f"模板 '{name}' 缺少 description"

    def test_no_duplicate_relation_names_within_template(self):
        """关系名在模板内必须唯一（写入校验拒绝重名关系）"""
        import yaml
        for name, tpl in SCHEMA_TEMPLATES.items():
            data = yaml.safe_load(tpl["yaml"])
            rels = [r["relation"] for r in data["relationships"]]
            assert len(rels) == len(set(rels)), f"模板 '{name}' 关系名重复: {sorted(rels)}"


class TestExpectedTemplateSet:
    def test_all_expected_templates_registered(self):
        assert EXPECTED_TEMPLATES == set(SCHEMA_TEMPLATES.keys()), (
            f"模板集不一致: 缺少 {EXPECTED_TEMPLATES - set(SCHEMA_TEMPLATES.keys())}, "
            f"多出 {set(SCHEMA_TEMPLATES.keys()) - EXPECTED_TEMPLATES}"
        )

    def test_list_schema_templates_includes_new_domains(self):
        resp = json.loads(server.list_schema_templates())
        by_name = {t["name"]: t for t in resp["templates"]}
        for name in ("电商零售", "金融投资", "网络安全威胁情报"):
            assert name in by_name
            assert by_name[name]["entity_types"] > 0
            assert by_name[name]["relationships"] > 0
