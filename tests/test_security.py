"""安全修复测试：HTTP 鉴权、路径沙箱、query_readonly LIMIT 夹紧与 db.* 放行"""

import asyncio
import os

import pytest

from kg_mcp.doc_loader import _check_sandbox, _validate_path, load_and_chunk
from kg_mcp.graph_store import GraphStore
from kg_mcp.server import StaticTokenVerifier, _make_server


# ==================== 1. HTTP Bearer 鉴权 ====================

class TestStaticTokenVerifier:

    def test_valid_token(self):
        v = StaticTokenVerifier("secret")
        info = asyncio.run(v.verify_token("secret"))
        assert info is not None
        assert info.token == "secret"
        assert info.scopes == ["*"]

    def test_wrong_token(self):
        v = StaticTokenVerifier("secret")
        assert asyncio.run(v.verify_token("nope")) is None


class TestMakeServerAuth:

    def test_no_token_no_verifier(self, monkeypatch):
        monkeypatch.delenv("MCP_AUTH_TOKEN", raising=False)
        srv = _make_server()
        assert srv._token_verifier is None  # 向后兼容：无 token 不鉴权

    def test_with_token_has_verifier(self, monkeypatch):
        monkeypatch.setenv("MCP_AUTH_TOKEN", "secret456")
        srv = _make_server()
        assert srv._token_verifier is not None
        assert isinstance(srv._token_verifier, StaticTokenVerifier)


# ==================== 2. 路径沙箱（MCP_INGEST_ROOT） ====================

class TestIngestSandbox:

    def test_no_root_allows_any(self, tmp_path, monkeypatch):
        """未设置 MCP_INGEST_ROOT -> 任意路径放行（向后兼容）"""
        monkeypatch.delenv("MCP_INGEST_ROOT", raising=False)
        f = tmp_path / "x.txt"
        f.write_text("hello", encoding="utf-8")
        assert _validate_path(str(f)) is None

    def test_within_root_allowed(self, tmp_path, monkeypatch):
        monkeypatch.setenv("MCP_INGEST_ROOT", str(tmp_path))
        f = tmp_path / "in.txt"
        f.write_text("hello", encoding="utf-8")
        assert _validate_path(str(f)) is None

    def test_outside_root_rejected(self, tmp_path, tmp_path_factory, monkeypatch):
        monkeypatch.setenv("MCP_INGEST_ROOT", str(tmp_path))
        outside = tmp_path_factory.mktemp("outside") / "secret.txt"
        outside.write_text("h", encoding="utf-8")
        err = _validate_path(str(outside))
        assert err is not None and "MCP_INGEST_ROOT" in err

    def test_folder_outside_root_rejected(self, tmp_path, tmp_path_factory, monkeypatch):
        """type=folder 同样受沙箱约束"""
        monkeypatch.setenv("MCP_INGEST_ROOT", str(tmp_path))
        outside_dir = tmp_path_factory.mktemp("outside_dir")
        (outside_dir / "a.txt").write_text("x" * 20, encoding="utf-8")
        chunks, err = load_and_chunk({"type": "folder", "path": str(outside_dir)})
        assert err is not None and "MCP_INGEST_ROOT" in err
        assert chunks == []

    def test_relative_to_resolves_symlink(self, tmp_path, monkeypatch):
        """resolve() 后判定，绕过 .. 或符号链接指向沙箱外也应拒绝"""
        root = tmp_path / "root"
        root.mkdir()
        # 真实存在的、位于沙箱根之外的兄弟文件
        outside_file = tmp_path / "secret.txt"
        outside_file.write_text("s", encoding="utf-8")
        monkeypatch.setenv("MCP_INGEST_ROOT", str(root))
        # 通过目录穿越 .. 构造路径，resolve() 后会解析到沙箱外 -> 拒绝
        evil = str(root / ".." / "secret.txt")
        err = _validate_path(evil)
        assert err is not None and "MCP_INGEST_ROOT" in err


# ==================== 3. query_readonly LIMIT 夹紧 + db.* 放行 ====================

class _FakeResult:
    def __iter__(self):
        return iter([])


class _FakeSession:
    _captured = {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def run(self, q, **kw):
        type(self)._captured["query"] = q
        return _FakeResult()


class _FakeDriver:
    def session(self):
        return _FakeSession()


@pytest.fixture
def read_gs(monkeypatch):
    gs = GraphStore()
    gs._driver = _FakeDriver()
    _FakeSession._captured = {}
    return gs, _FakeSession._captured


class TestQueryReadonlyLimit:

    def test_clamps_huge_self_limit(self, read_gs):
        gs, cap = read_gs
        records, err = gs.query_readonly("MATCH (n) RETURN n LIMIT 999999999")
        assert err is None
        # 夹紧到 cap=100（工具层 limit 默认 100）
        assert cap["query"].endswith("LIMIT 100")

    def test_appends_when_no_limit(self, read_gs):
        gs, cap = read_gs
        gs.query_readonly("MATCH (n) RETURN n")
        assert cap["query"].endswith("LIMIT 100")

    def test_keeps_smaller_explicit_limit(self, read_gs):
        gs, cap = read_gs
        gs.query_readonly("MATCH (n) RETURN n LIMIT 5")
        assert cap["query"].endswith("LIMIT 5")

    def test_respects_requested_limit(self, read_gs):
        gs, cap = read_gs
        gs.query_readonly("MATCH (n) RETURN n", limit=30)
        assert cap["query"].endswith("LIMIT 30")


class TestQueryReadonlyDbCalls:

    def test_allows_db_labels(self, read_gs):
        gs, cap = read_gs
        records, err = gs.query_readonly("CALL db.labels()")
        assert err is None
        assert cap["query"].startswith("CALL db.labels()")

    def test_allows_db_schema(self, read_gs):
        gs, _ = read_gs
        records, err = gs.query_readonly("CALL db.schema()")
        assert err is None

    def test_rejects_unknown_db_call(self, read_gs):
        gs, _ = read_gs
        records, err = gs.query_readonly("CALL db.dynamic()")
        assert err is not None and "只读" in err

    def test_rejects_anonymous_transactions(self, read_gs):
        gs, _ = read_gs
        records, err = gs.query_readonly("CALL { MATCH (n) RETURN n } IN TRANSACTIONS")
        assert err is not None

    def test_still_rejects_write_keywords(self, read_gs):
        gs, _ = read_gs
        records, err = gs.query_readonly("MATCH (n) CREATE (m) RETURN n LIMIT 99")
        assert err is not None and "CREATE" in err

    def test_default_readonly_start_unaffected(self, read_gs):
        gs, _ = read_gs
        records, err = gs.query_readonly("RETURN 1 AS one")
        assert err is None