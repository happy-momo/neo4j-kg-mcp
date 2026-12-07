"""任务级文件锁：同 job 并发提交互斥（HTTP 多客户端场景）"""
import json
import sys
import threading
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).parent.parent))

from filelock import FileLock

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
    fake_store = MagicMock()
    fake_store.is_configured.return_value = True
    fake_store.write_triples.return_value = (1, [])
    monkeypatch.setattr(server, "graph_store", fake_store)
    store = ExtractionStore(data_dir=tmp_path / ".data" / "jobs")
    monkeypatch.setattr(server, "extraction_store", store)
    schema = parse_and_validate_schema(SCHEMA_YAML)
    chunks = [f"员工{i}在公司{i % 2}任职。" for i in range(8)]
    job = store.create_job("doc", schema, chunks, 2000, "doc:x", "a" * 64)
    return store, job


class TestJobLock:
    def test_job_lock_returns_filelock_at_expected_path(self, tmp_path):
        store = ExtractionStore(data_dir=tmp_path / "jobs")
        lock = store.job_lock("j-abc123")
        assert isinstance(lock, FileLock)
        assert str(tmp_path / "jobs" / "j-abc123.lock") == str(lock.lock_file)

    def test_lock_is_reentrant_same_process(self, tmp_path):
        store = ExtractionStore(data_dir=tmp_path / "jobs")
        with store.job_lock("j-x"):
            with store.job_lock("j-x"):  # 同进程重入不死锁
                pass

    def test_concurrent_submits_are_mutually_exclusive(self, tmp_path, monkeypatch):
        """两个线程并发提交不同块：全部成功，计数无丢失（无锁时 read-modify-write 会互相覆盖）"""
        store, job = _setup(tmp_path, monkeypatch)
        results = []

        def worker(i):
            resp = json.loads(server.submit_triples(
                job.job_id, i,
                [{"head": f"员工{i}", "head_type": "Person",
                  "relation": "worksAt", "tail": f"公司{i % 2}", "tail_type": "Organization"}]))
            results.append(resp)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        reloaded = store.load_job(job.job_id)
        assert len(reloaded.completed) == 8, f"应有 8 块完成，实际 {len(reloaded.completed)}"
        assert reloaded.total_triples == 8, \
            f"并发覆盖导致计数丢失: {reloaded.total_triples}"
