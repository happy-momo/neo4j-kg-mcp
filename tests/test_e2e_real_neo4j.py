"""真实 Neo4j e2e 的 pytest 包装。

设置 NEO4J_TEST_URI / NEO4J_TEST_USER / NEO4J_TEST_PASSWORD 指向一个可写的
Neo4j 5.x 实例后自动启用；未设置时整体 skip（CI 的 e2e job 会设置这些变量）。
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent / "e2e_real_neo4j.py"
REQUIRED_ENV = ("NEO4J_TEST_URI", "NEO4J_TEST_USER", "NEO4J_TEST_PASSWORD")

pytestmark = pytest.mark.skipif(
    not all(os.environ.get(v) for v in REQUIRED_ENV),
    reason="需要 NEO4J_TEST_URI/NEO4J_TEST_USER/NEO4J_TEST_PASSWORD 指向真实 Neo4j",
)


def test_full_flow_against_real_neo4j():
    result = subprocess.run(
        [sys.executable, str(SCRIPT)],
        capture_output=True, text=True, timeout=900,
    )
    detail = (result.stdout or "")[-3000:] + (result.stderr or "")[-2000:]
    assert result.returncode == 0, f"e2e 退出码 {result.returncode}:\n{detail}"
    assert "[FAIL]" not in result.stdout, detail
