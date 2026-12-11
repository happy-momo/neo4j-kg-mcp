"""pytest 共享夹具"""

import sys
from pathlib import Path

import pytest

# 保证 kg_mcp 可导入
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))


VALID_SCHEMA = """entities:
  - name: Person
    properties: [name, age]
  - name: Company
    properties: [name, industry]

relationships:
  - {head: Person, relation: worksAt, tail: Company}
  - {head: Person, relation: knows, tail: Person}
"""


@pytest.fixture
def valid_schema_yaml() -> str:
    return VALID_SCHEMA


@pytest.fixture
def tmp_store(tmp_path):
    """使用临时目录的 ExtractionStore"""
    from kg_mcp.extraction_store import ExtractionStore
    return ExtractionStore(data_dir=tmp_path / "jobs")
