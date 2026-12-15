"""Server 工具层测试（不连真实 Neo4j，测参数处理/校验/流程逻辑）"""

import json

import pytest

from kg_mcp.server import (
    _build_extraction_instructions,
    _resolve_schema,
    list_schema_templates,
    validate_schema,
)


class TestResolveSchema:

    def test_yaml_string(self, valid_schema_yaml):
        schema, err = _resolve_schema(valid_schema_yaml)
        assert err is None
        assert schema.entity_names == ["Person", "Company"]

    def test_template_dict(self):
        schema, err = _resolve_schema({"template": "人员组织关系"})
        assert err is None
        assert "Person" in schema.entity_names

    def test_unknown_template(self):
        schema, err = _resolve_schema({"template": "不存在"})
        assert err is not None
        assert "未知模板" in err

    def test_invalid_yaml(self):
        schema, err = _resolve_schema("entities: [{bad")
        assert err is not None
        assert "校验失败" in err


class TestValidateSchemaTool:

    def test_valid(self, valid_schema_yaml):
        out = validate_schema(valid_schema_yaml)
        assert "校验通过" in out
        assert "Person" in out

    def test_valid_schema_param_rename(self, valid_schema_yaml):
        """参数统一为 schema：与 start_extraction 的 schema 参数同名（新旧 API 一致性）"""
        out = validate_schema(schema=valid_schema_yaml)
        assert "校验通过" in out

    def test_schema_yaml_alias_compat(self, valid_schema_yaml):
        """schema_yaml 保留为兼容别名（一个过渡版本），旧调用不破坏"""
        out = validate_schema(schema_yaml=valid_schema_yaml)
        assert "校验通过" in out

    def test_both_params_rejected(self, valid_schema_yaml):
        """同时传 schema 和 schema_yaml 属于歧义调用，应错误回流而非静默取一
        （MCP 工具契约：错误以文案回流，不抛异常打断会话）"""
        out = validate_schema(schema=valid_schema_yaml, schema_yaml=valid_schema_yaml)
        assert "歧义" in out
        assert "schema" in out

    def test_missing_params_rejected(self):
        """两个参数都缺时明确提示，不静默返回空校验"""
        out = validate_schema()
        assert "缺少参数" in out

    def test_invalid_returns_error_list(self):
        yaml_text = """entities:
  - name: Person
    properties: [name]
relationships:
  - {head: Person, relation: likes, tail: Animal}
"""
        out = validate_schema(yaml_text)
        assert "校验失败" in out
        assert "Animal" in out
        # 错误清单应包含可用的实体类型供修正
        assert "Person" in out


class TestListTemplates:

    def test_contains_all_templates(self):
        out = list_schema_templates()
        for name in ["人员组织关系", "产品供应链", "学术论文引用", "医疗健康知识"]:
            assert name in out


class TestExtractionInstructions:

    def test_contains_constraints(self, valid_schema_yaml):
        schema = _resolve_schema(valid_schema_yaml)[0]
        text = _build_extraction_instructions(schema)
        assert "worksAt: Person -> Company" in text
        assert "head_type" in text  # JSON 输出格式说明


class TestStartExtractionValidation:
    """start_extraction 的参数校验路径（不连库，配置检查先于文档解析）"""

    def test_requires_neo4j(self, monkeypatch):
        from kg_mcp import server as srv

        # 清除配置与 env
        monkeypatch.delenv("NEO4J_PASSWORD", raising=False)
        monkeypatch.delenv("NEO4J_URI", raising=False)
        saved = srv.graph_store._driver, srv.graph_store._target
        srv.graph_store._driver, srv.graph_store._target = None, None
        try:
            out = srv.start_extraction(
                document={"type": "text", "content": "内容"},
                schema="entities: [{name: A, properties: [name]}]",
            )
            assert "Neo4j 未配置" in out
        finally:
            srv.graph_store._driver, srv.graph_store._target = saved

    def test_bad_chunk_size(self, monkeypatch):
        from kg_mcp import server as srv

        saved = srv.graph_store._driver, srv.graph_store._target
        srv.graph_store._driver, srv.graph_store._target = object(), object()  # 假装已配置
        try:
            out = srv.start_extraction(
                document={"type": "text", "content": "内容"},
                schema="""entities:
  - name: A
    properties: [name]
relationships:
  - {head: A, relation: knows, tail: A}""",
                chunk_size=10,
            )
            assert "chunk_size" in out
        finally:
            srv.graph_store._driver, srv.graph_store._target = saved


class TestSubmitTriplesValidation:
    """submit_triples 的校验路径（Mock 掉 Neo4j 写入）"""

    @pytest.fixture
    def job_with_store(self, tmp_store, valid_schema_yaml, monkeypatch):
        from kg_mcp import server as srv

        schema = _resolve_schema(valid_schema_yaml)[0]
        job = tmp_store.create_job("doc.txt", schema, ["块零文本", "块一文本"], 2000)
        saved_store = srv.extraction_store
        saved_driver = srv.graph_store._driver
        srv.extraction_store = tmp_store
        srv.graph_store._driver = object()  # 假装已配置
        yield srv, job
        srv.extraction_store = saved_store
        srv.graph_store._driver = saved_driver

    def test_job_not_found(self, job_with_store):
        srv, _ = job_with_store
        out = srv.submit_triples("j-nonexistent", 0, [])
        assert "任务不存在" in out

    def test_chunk_index_out_of_range(self, job_with_store):
        srv, job = job_with_store
        out = srv.submit_triples(job.job_id, 99, [])
        assert "越界" in out

    def test_triples_not_list(self, job_with_store):
        srv, job = job_with_store
        out = srv.submit_triples(job.job_id, 0, "not a list")
        assert "triples 必须是数组" in out

    def test_rejection_reason_in_response(self, job_with_store, monkeypatch):
        """拒绝原因必须回流给 Agent"""
        srv, job = job_with_store

        monkeypatch.setattr(srv.graph_store, "write_triples", lambda q: (len(q), []))

        triples = [
            {"head": "张三", "head_type": "Person", "head_properties": {},
             "relation": "worksAt", "tail": "ACME", "tail_type": "Company",
             "tail_properties": {}},
            {"head": "Bad", "head_type": "Animal", "head_properties": {},
             "relation": "worksAt", "tail": "ACME", "tail_type": "Company",
             "tail_properties": {}},
        ]
        out = srv.submit_triples(job.job_id, 0, triples)
        data = json.loads(out)
        assert data["accepted"] == 1
        assert len(data["rejected"]) == 1
        assert "Animal" in data["rejected"][0]["reason"]
        assert data["chunks_remaining"] == 1
        assert data["next_chunk"]["chunk_index"] == 1

    def test_empty_triples_advances(self, job_with_store):
        """空三元组视为本块无内容，直接推进"""
        srv, job = job_with_store
        out = srv.submit_triples(job.job_id, 0, [])
        data = json.loads(out)
        assert data["accepted"] == 0
        assert data["next_chunk"]["chunk_index"] == 1

    def test_duplicate_submit_idempotent(self, job_with_store, monkeypatch):
        """重复提交已完成的块：提示幂等并推进，不重复写入"""
        srv, job = job_with_store
        monkeypatch.setattr(srv.graph_store, "write_triples", lambda q: (len(q), []))
        first = json.loads(srv.submit_triples(job.job_id, 0, []))
        assert first["accepted"] == 0
        dup = json.loads(srv.submit_triples(job.job_id, 0, []))
        assert "已提交过" in dup["note"]
        assert dup["chunks_remaining"] == 1

    def test_finish_flow(self, job_with_store, monkeypatch):
        """最后一块提交后返回 finished + summary"""
        srv, job = job_with_store
        monkeypatch.setattr(srv.graph_store, "write_triples", lambda q: (len(q), []))
        out = srv.submit_triples(job.job_id, 0, [])
        assert json.loads(out)["chunks_remaining"] == 1
        out = srv.submit_triples(job.job_id, 1, [])
        data = json.loads(out)
        assert data["state"] == "finished"
        assert "summary" in data

    def test_evidence_quote_must_exist_in_chunk(self, job_with_store, monkeypatch):
        srv, job = job_with_store
        monkeypatch.setattr(srv.graph_store, "write_triples", lambda q: (len(q), []))
        triple = {
            "head": "张三", "head_type": "Person", "head_properties": {},
            "relation": "worksAt", "tail": "ACME", "tail_type": "Company",
            "tail_properties": {}, "evidence_quote": "不存在的原文",
        }
        out = json.loads(srv.submit_triples(job.job_id, 0, [triple]))
        assert out["accepted"] == 0
        assert "原文" in out["semantic_rejected"][0]["reason"]

    def test_cross_chunk_duplicate_not_written_twice(self, job_with_store, monkeypatch):
        srv, job = job_with_store
        writes = []
        monkeypatch.setattr(
            srv.graph_store,
            "write_triples",
            lambda q: (writes.append(q) or len(q), []),
        )
        triple = {
            "head": "张三", "head_type": "Person", "head_properties": {},
            "relation": "worksAt", "tail": "ACME", "tail_type": "Company",
            "tail_properties": {},
        }
        first = json.loads(srv.submit_triples(job.job_id, 0, [triple]))
        second = json.loads(srv.submit_triples(job.job_id, 1, [triple]))
        assert first["new_triples"] == 1
        assert second["new_triples"] == 0
        assert second["duplicate_count"] >= 1
        assert len(writes) == 1


class TestResubmitTriples:
    """resubmit_triples：重提被拒/修正三元组，不推进块进度"""

    @pytest.fixture
    def env(self, tmp_store, valid_schema_yaml, monkeypatch):
        from kg_mcp import server as srv

        schema = _resolve_schema(valid_schema_yaml)[0]
        job = tmp_store.create_job("doc.txt", schema, ["块零文本", "块一文本"], 2000)
        saved_store = srv.extraction_store
        saved_driver = srv.graph_store._driver
        srv.extraction_store = tmp_store
        srv.graph_store._driver = object()  # 假装已配置
        yield srv, job
        srv.extraction_store = saved_store
        srv.graph_store._driver = saved_driver

    def _valid_triple(self, **overrides):
        t = {"head": "张三", "head_type": "Person", "head_properties": {},
             "relation": "worksAt", "tail": "ACME", "tail_type": "Company",
             "tail_properties": {}}
        t.update(overrides)
        return t

    def test_valid_resubmit(self, env, monkeypatch):
        """有效三元组重提 → 写入被调用，且不推进块进度"""
        srv, job = env
        writes = []

        def fake_write(queries):
            writes.append(queries)
            return (len(queries), [])

        monkeypatch.setattr(srv.graph_store, "write_triples", fake_write)
        # 先提交块0（含一条非法），块0已完成
        json.loads(srv.submit_triples(job.job_id, 0, [
            self._valid_triple(),
            self._valid_triple(head="ACME", head_type="Company", tail="张三", tail_type="Person"),
        ]))
        before = json.loads(srv.get_job_status(job.job_id))
        assert before["state"] == "in_progress"

        # resubmit 修正后的三元组
        out = json.loads(srv.resubmit_triples(job.job_id, [self._valid_triple()]))
        assert out["accepted"] == 1
        assert not out["rejected"]
        assert "不计入块进度" in out["note"]

        after = json.loads(srv.get_job_status(job.job_id))
        # 块进度 / completed / triples 计数不变
        assert after["progress"]["completed"] == before["progress"]["completed"]
        assert after["total_triples"] == before["total_triples"]
        assert after["state"] == "in_progress"

    def test_invalid_resubmit_reason_returned(self, env, monkeypatch):
        """非法三元组重提 → rejected 带 reason 回流，不推进块进度"""
        srv, job = env
        out = json.loads(srv.resubmit_triples(job.job_id, [
            self._valid_triple(head_type="Animal"),  # 未知类型
        ]))
        assert out["accepted"] == 0
        assert len(out["rejected"]) == 1
        assert "Animal" in out["rejected"][0]["reason"]
        status = json.loads(srv.get_job_status(job.job_id))
        assert status["progress"]["completed"] == 0

    def test_job_not_found(self, env):
        srv, _ = env
        out = srv.resubmit_triples("j-nonexistent", [])
        assert "任务不存在" in out

    def test_triples_not_list(self, env):
        srv, job = env
        out = srv.resubmit_triples(job.job_id, "not a list")
        assert "必须" in out


class TestQueryGraphWhitelist:
    """query_graph 只读白名单（Mock driver 层）"""

    def test_forbidden_write(self, monkeypatch):
        from kg_mcp import server as srv

        saved = srv.graph_store._driver
        srv.graph_store._driver = object()
        try:
            assert "DELETE" in srv.query_graph("MATCH (n) DETACH DELETE n")
            # 非只读开头的写语句被开头白名单拒绝
            assert "只读查询" in srv.query_graph("CREATE (n:X)")
            # CALL db.labels() 现为受允许的只读系统调用 —— 不再被白名单拒绝
            assert "只读查询" not in srv.query_graph("CALL db.labels()")
        finally:
            srv.graph_store._driver = saved

    def test_forbidden_via_comment_trick(self, monkeypatch):
        """注释里藏写关键字不应误判；真实写语句即使混注释也应拒绝"""
        from kg_mcp import server as srv

        saved = srv.graph_store._driver
        srv.graph_store._driver = object()
        try:
            # 注释中的 CREATE 被剥离 -> 放行到执行层（mock 会报执行失败，但不是白名单拒绝）
            out = srv.query_graph("MATCH (n) // CREATE in comment\nRETURN n")
            assert "禁止" not in out
            # 真实写语句 -> 拒绝
            assert "SET" in srv.query_graph("MATCH (n) SET n.x = 1 RETURN n")
        finally:
            srv.graph_store._driver = saved

    def test_non_read_start_rejected(self, monkeypatch):
        from kg_mcp import server as srv

        saved = srv.graph_store._driver
        srv.graph_store._driver = object()
        try:
            # 非只读开头的语句（RETURN 单独出现是允许的，此处用非法起始词验证开头校验）
            out = srv.query_graph("EXPLAIN MATCH (n) RETURN n")
            assert "只读查询" in out
        finally:
            srv.graph_store._driver = saved

    def test_limit_auto_appended(self, monkeypatch):
        """未写 LIMIT 时自动追加安全上限（在 graph_store 层验证）"""
        from kg_mcp.graph_store import GraphStore

        gs = GraphStore()
        gs._driver = object()

        captured = {}

        class FakeResult:
            def __iter__(self):
                return iter([])

        class FakeSession:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def run(self, q, **kw):
                captured["query"] = q
                return FakeResult()

        class FakeDriver:
            def session(self):
                return FakeSession()

        gs._driver = FakeDriver()
        records, err = gs.query_readonly("MATCH (n) RETURN n", limit=50)
        assert err is None
        assert captured["query"].endswith("LIMIT 50")
