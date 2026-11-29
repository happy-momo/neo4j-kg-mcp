"""
抽取任务进度持久化

按 job_id 落盘于 .data/jobs/<job_id>/job.json，支持：
- 断点续传（resume 返回第一个未完成块）
- Server 重启后状态仍在
- 原子写（临时文件 + os.replace）

写入幂等性由 Cypher MERGE 保证，重复提交同一块不会产生重复节点。
"""

import json
import os
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from kg_mcp.settings import get_data_dir
from kg_mcp.schema_manager import Schema


@dataclass
class JobState:
    """抽取任务状态"""
    job_id: str
    document_name: str
    schema_yaml: str
    chunk_size: int
    total_chunks: int
    chunk_texts: List[str]          # 全部分块文本（重启后可恢复循环）
    completed: List[int] = field(default_factory=list)   # 已完成块索引
    failed: List[int] = field(default_factory=list)      # 抽取失败（Agent 放弃）的块索引
    total_triples: int = 0
    total_rejected: int = 0
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    # 当前游标：下一块索引（仅内存使用，落盘由 completed 推导）

    def pending_chunks(self) -> List[int]:
        done = set(self.completed) | set(self.failed)
        return [i for i in range(self.total_chunks) if i not in done]

    def progress_percent(self) -> float:
        if self.total_chunks == 0:
            return 100.0
        return round((len(self.completed) + len(self.failed)) / self.total_chunks * 100, 1)

    def summary(self) -> Dict:
        return {
            "job_id": self.job_id,
            "document": self.document_name,
            "state": self.state(),
            "progress": {
                "total_chunks": self.total_chunks,
                "completed": len(self.completed),
                "failed": len(self.failed),
                "percent": self.progress_percent(),
            },
            "total_triples": self.total_triples,
            "total_rejected": self.total_rejected,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    def state(self) -> str:
        if len(self.completed) + len(self.failed) >= self.total_chunks:
            return "finished"
        if self.completed or self.failed:
            return "in_progress"
        return "started"


class ExtractionStore:
    """Job 进度存储（文件系统后端）"""

    def __init__(self, data_dir: Optional[Path] = None):
        self.data_dir = data_dir or get_data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def _job_path(self, job_id: str) -> Path:
        return self.data_dir / job_id / "job.json"

    def create_job(self, document_name: str, schema: Schema,
                   chunk_texts: List[str], chunk_size: int) -> JobState:
        """创建新任务并落盘"""
        job_id = f"j-{uuid.uuid4().hex[:8]}"
        job = JobState(
            job_id=job_id,
            document_name=document_name,
            schema_yaml=schema.raw_yaml,
            chunk_size=chunk_size,
            total_chunks=len(chunk_texts),
            chunk_texts=chunk_texts,
        )
        self._save(job)
        return job

    def load_job(self, job_id: str) -> Optional[JobState]:
        """加载任务（含全部状态）；不存在返回 None"""
        path = self._job_path(job_id)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return JobState(
                job_id=data["job_id"],
                document_name=data["document_name"],
                schema_yaml=data["schema_yaml"],
                chunk_size=data["chunk_size"],
                total_chunks=data["total_chunks"],
                chunk_texts=data["chunk_texts"],
                completed=data.get("completed", []),
                failed=data.get("failed", []),
                total_triples=data.get("total_triples", 0),
                total_rejected=data.get("total_rejected", 0),
                created_at=data.get("created_at", 0),
                updated_at=data.get("updated_at", 0),
            )
        except (json.JSONDecodeError, KeyError) as e:
            return None

    def list_jobs(self) -> List[Dict]:
        """列出所有任务摘要"""
        jobs = []
        for d in self.data_dir.iterdir():
            if d.is_dir() and d.name.startswith("j-"):
                job = self.load_job(d.name)
                if job:
                    jobs.append(job.summary())
        return sorted(jobs, key=lambda j: j["updated_at"], reverse=True)

    def mark_chunk_done(self, job: JobState, chunk_index: int,
                        accepted: int, rejected: int):
        """标记某块完成并落盘（重复标记不重复计数）"""
        if chunk_index in job.completed:
            return
        job.completed.append(chunk_index)
        job.total_triples += accepted
        job.total_rejected += rejected
        job.updated_at = time.time()
        self._save(job)

    def mark_chunk_failed(self, job: JobState, chunk_index: int):
        """标记某块失败（Agent 明确放弃）"""
        if chunk_index not in job.failed:
            job.failed.append(chunk_index)
        job.updated_at = time.time()
        self._save(job)

    def _save(self, job: JobState):
        """原子写落盘"""
        path = self._job_path(job.job_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(job), ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    def delete_job(self, job_id: str) -> bool:
        """删除任务（含进度目录）"""
        d = self.data_dir / job_id
        if not d.exists():
            return False
        import shutil
        shutil.rmtree(d, ignore_errors=True)
        return True


# 全局单例
extraction_store = ExtractionStore()
