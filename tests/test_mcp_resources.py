"""MCP Resources：任务与模板可通过 resources/list + read 读取"""
import sys
from pathlib import Path
from unittest.mock import MagicMock

import anyio

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp import server
from kg_mcp.extraction_store import ExtractionStore
from kg_mcp.schema_manager import parse_and_validate_schema

SCHEMA_YAML = """
entities:
  - name: Person
    properties: [name]
  - name: Organization
    properties: [name]
relationships:
  - {head: Person, relation: worksAt, tail: Organization}
"""


def _setup(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "graph_store", MagicMock())
    store = ExtractionStore(data_dir=tmp_path / "jobs")
    monkeypatch.setattr(server, "extraction_store", store)
    schema = parse_and_validate_schema(SCHEMA_YAML)
    job = store.create_job("doc", schema, ["张三。"], 2000, "doc:x", "a" * 64)
    return store, job


def _run(coro_fn):
    return anyio.run(coro_fn)


def _read_text(uri: str) -> str:
    """FastMCP 的 read_resource 直接返回 ReadResourceContents 列表；取首个 content"""
    contents = _run(lambda: server.mcp.read_resource(uri))
    return contents[0].content


class TestJobResources:
    def test_jobs_listed_and_readable(self, tmp_path, monkeypatch):
        store, job = _setup(tmp_path, monkeypatch)

        uris = [str(r.uri) for r in _run(server.mcp.list_resources)]
        assert "kg://jobs" in uris

        assert job.job_id in _read_text("kg://jobs")

    def test_single_job_resource(self, tmp_path, monkeypatch):
        store, job = _setup(tmp_path, monkeypatch)

        text = _read_text(f"kg://jobs/{job.job_id}")
        assert job.job_id in text and '"state"' in text

    def test_unknown_job_resource_reports_error(self, tmp_path, monkeypatch):
        _setup(tmp_path, monkeypatch)
        assert "任务不存在" in _read_text("kg://jobs/j-nonexistent")


class TestTemplateResources:
    def test_templates_listed(self):
        assert "人员组织关系" in _read_text("kg://schema-templates")

    def test_template_yaml_readable(self):
        assert "entities:" in _read_text("kg://schema-templates/人员组织关系")
