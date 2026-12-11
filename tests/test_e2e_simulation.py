"""端到端流程模拟测试（Fake Neo4j driver，验证完整抽取循环）"""

import json

import pytest

from kg_mcp import server as srv

VALID_SCHEMA = """entities:
  - name: Person
    properties: [name, age]
  - name: Company
    properties: [name, industry]

relationships:
  - {head: Person, relation: worksAt, tail: Company}
"""


class FakeTransaction:
    """模拟事务对象：记录 run 的语句，commit/rollback 均成功"""

    def run(self, query, **params):
        FakeSession.received.append((query, params))

    def commit(self):
        pass

    def rollback(self):
        pass


class FakeSession:
    """记录收到的 Cypher 语句与参数（匹配真实 driver 接口）"""

    received = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def begin_transaction(self):
        return FakeTransaction()


class FakeDriver:
    """匹配真实 driver 接口：.session() 返回上下文管理器"""

    def session(self):
        return FakeSession()


class FakeDriver:
    def session(self):
        return FakeSession()


@pytest.fixture
def e2e(monkeypatch, tmp_store, tmp_path):
    """完整环境：fake Neo4j + 临时 job 存储 + 两个临时文档"""
    from kg_mcp.extraction_store import ExtractionStore

    store = ExtractionStore(data_dir=tmp_store.data_dir)
    saved = (srv.extraction_store, srv.graph_store._driver, srv.graph_store._target)
    srv.extraction_store = store
    srv.graph_store._driver = FakeDriver()
    srv.graph_store._target = object()
    FakeSession.received.clear()

    # 临时文档（生成多个独立段落，确保分出多块）
    doc = tmp_path / "doc.txt"
    doc.write_text(
        "\n".join(f"第{i}段：张三在ACME工作，年龄三十岁，负责AI项目。" for i in range(200)),
        encoding="utf-8",
    )

    yield srv, store, str(doc)

    srv.extraction_store, srv.graph_store._driver, srv.graph_store._target = saved
    FakeSession.received.clear()


class TestEndToEndFlow:

    def test_full_loop(self, e2e):
        """start → 逐块 submit（含一次被拒修正）→ finished → query 验证"""
        srv, store, doc_path = e2e

        # 1. 开始任务
        out = json.loads(srv.start_extraction(
            document={"type": "path", "path": doc_path},
            schema=VALID_SCHEMA,
            chunk_size=1000,
        ))
        assert out["total_chunks"] >= 2
        assert out["chunk_index"] == 0
        assert "张三" in out["chunk_text"]
        job_id = out["job_id"]

        # 2. 块0：提交一条合法 + 一条非法（端点错）
        triples0 = [
            {"head": "张三", "head_type": "Person", "head_properties": {"age": "30"},
             "relation": "worksAt", "tail": "ACME", "tail_type": "Company",
             "tail_properties": {"industry": "科技"}},
            {"head": "ACME", "head_type": "Company", "head_properties": {},
             "relation": "worksAt", "tail": "张三", "tail_type": "Person",
             "tail_properties": {}},  # 端点反了
        ]
        out = json.loads(srv.submit_triples(job_id, 0, triples0))
        assert out["accepted"] == 1
        assert len(out["rejected"]) == 1
        assert "端点" in out["rejected"][0]["reason"]
        assert out["next_chunk"]["chunk_index"] == 1

        # 3. 剩余块：空结果推进直到完成
        out = json.loads(srv.submit_triples(job_id, 1, []))
        while out.get("chunks_remaining"):
            idx = out["next_chunk"]["chunk_index"]
            out = json.loads(srv.submit_triples(job_id, idx, []))

        assert out["state"] == "finished"
        assert out["summary"]["progress"]["completed"] == out["summary"]["progress"]["total_chunks"]
        assert out["summary"]["total_triples"] == 1

        # 4. 验证 Cypher 写入内容：MERGE 语句 + 参数化值
        # （无证据三元组带 statement_type=unverified，关系写入走 SET r += $relation_properties 分支）
        merges = [q for q, _ in FakeSession.received]
        assert any("MERGE (h:Person" in q for q in merges)
        assert any("MERGE (h)-[r:worksAt]->(t)" in q for q in merges)
        params_all = [p for _, p in FakeSession.received]
        assert any(p.get("head_name") == "张三" and p.get("tail_name") == "ACME"
                   for p in params_all)
        # 被拒绝的三元组不应产生写入（ACME 作 head 的 worksAt）
        assert not any(p.get("head_name") == "ACME" and p.get("tail_name") == "张三"
                       for p in params_all)

    def test_resume_after_interrupt(self, e2e):
        """中断后 resume：从未完成块继续，已完成块幂等跳过"""
        srv, store, doc_path = e2e

        out = json.loads(srv.start_extraction(
            document={"type": "text", "content": "内容块。" * 2000, "name": "inline.txt"},
            schema=VALID_SCHEMA,
            chunk_size=800,
        ))
        job_id = out["job_id"]
        total = out["total_chunks"]

        # 处理完第一块后"中断"
        json.loads(srv.submit_triples(job_id, 0, []))

        # resume
        out = json.loads(srv.resume_extraction(job_id))
        assert out["chunk_index"] == 1
        assert out["chunks_remaining"] == total - 1

        # 跑完剩余块（resume 响应的下一块在顶层，submit 响应在 next_chunk 内）
        while out.get("chunks_remaining"):
            if "next_chunk" in out:
                idx = out["next_chunk"]["chunk_index"]
            elif "chunk_index" in out:
                idx = out["chunk_index"]
            else:
                break  # finished
            out = json.loads(srv.submit_triples(job_id, idx, []))
        assert out.get("state") == "finished"

        # 再次 resume：已完成
        out = json.loads(srv.resume_extraction(job_id))
        assert out["state"] == "finished"

        # 重复提交块0：幂等提示
        out = json.loads(srv.submit_triples(job_id, 0, []))
        assert "已提交过" in out["note"]

    def test_status_tracking(self, e2e):
        """get_job_status 全程可查询，计数准确"""
        srv, store, doc_path = e2e

        out = json.loads(srv.start_extraction(
            document={"type": "text", "content": "内容。" * 2000, "name": "s.txt"},
            schema=VALID_SCHEMA,
            chunk_size=800,
        ))
        job_id = out["job_id"]

        status = json.loads(srv.get_job_status(job_id))
        assert status["state"] == "started"
        assert status["progress"]["completed"] == 0

        json.loads(srv.submit_triples(
            job_id, 0,
            [{"head": "X", "head_type": "Person", "head_properties": {},
              "relation": "worksAt", "tail": "Y", "tail_type": "Company",
              "tail_properties": {}}]))

        status = json.loads(srv.get_job_status(job_id))
        assert status["state"] == "in_progress"
        assert status["progress"]["completed"] == 1
        assert status["total_triples"] == 1
