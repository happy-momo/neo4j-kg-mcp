"""
抽取任务进度持久化

按 job_id 落盘于 .data/jobs/<job_id>/job.json，支持：
- 断点续传（resume 返回第一个未完成块）
- Server 重启后状态仍在
- 原子写（临时文件 + os.replace）

写入幂等性由 Cypher MERGE 保证，重复提交同一块不会产生重复节点。
"""

import hashlib
import json
import os
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from filelock import FileLock

from kg_mcp.entity_similarity import cosine_similarity, find_candidates, find_embedding_candidates
from kg_mcp.schema_manager import Schema
from kg_mcp.settings import get_data_dir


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
    document_id: str = ""
    document_sha256: str = ""
    entity_registry: Dict[str, Dict] = field(default_factory=dict)
    triple_registry: Dict[str, Dict] = field(default_factory=dict)
    chunk_submissions: Dict[str, Dict] = field(default_factory=dict)
    evidence: Dict[str, List[Dict]] = field(default_factory=dict)
    write_stats: Dict[str, int] = field(default_factory=dict)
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
            "new_triples": self.write_stats.get("new_triples", self.total_triples),
            "duplicate_triples": self.write_stats.get("duplicate_triples", 0),
            "total_rejected": self.total_rejected,
            "entity_count": len(self.entity_registry),
            "document_id": self.document_id,
            "document_sha256": self.document_sha256,
            "evidence_count": sum(len(items) for items in self.evidence.values()),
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
        self._locks: Dict[str, FileLock] = {}

    def _job_path(self, job_id: str) -> Path:
        return self.data_dir / job_id / "job.json"

    def _lock_path(self, job_id: str) -> Path:
        return self.data_dir / f"{job_id}.lock"

    def job_lock(self, job_id: str) -> FileLock:
        """任务级文件锁：同一 job 的读-改-写序列互斥（跨进程/线程，30s 超时）。

        同一 job 复用同一 FileLock 实例——filelock 的重入计数挂在实例上，
        每次新建实例会导致同线程重入死锁。
        """
        if job_id not in self._locks:
            self._locks[job_id] = FileLock(str(self._lock_path(job_id)), timeout=30)
        return self._locks[job_id]

    def create_job(self, document_name: str, schema: Schema,
                   chunk_texts: List[str], chunk_size: int,
                   document_id: str = "", document_sha256: str = "") -> JobState:
        """创建新任务并落盘"""
        job_id = f"j-{uuid.uuid4().hex[:8]}"
        job = JobState(
            job_id=job_id,
            document_name=document_name,
            schema_yaml=schema.raw_yaml,
            chunk_size=chunk_size,
            total_chunks=len(chunk_texts),
            chunk_texts=chunk_texts,
            document_id=document_id,
            document_sha256=document_sha256,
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
                document_id=data.get("document_id", ""),
                document_sha256=data.get("document_sha256", ""),
                entity_registry=data.get("entity_registry", {}),
                triple_registry=data.get("triple_registry", {}),
                chunk_submissions=data.get("chunk_submissions", {}),
                evidence=data.get("evidence", {}),
                write_stats=data.get("write_stats", {}),
            )
        except (json.JSONDecodeError, KeyError):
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

    def record_submission(self, job: JobState, chunk_index: int,
                          accepted_triples: List[Dict],
                          duplicate_count: int, rejected_count: int,
                          evidence_items: Optional[List[Dict]] = None) -> int:
        """跨块去重、实体注册与证据持久化；返回本次新增三元组数。"""
        evidence_items = evidence_items or []
        new_count = 0
        cross_duplicates = 0

        for triple in accepted_triples:
            key = self.triple_key(triple)
            if key in job.triple_registry:
                cross_duplicates += 1
                job.triple_registry[key]["sources"].append(chunk_index)
                job.triple_registry[key]["sources"] = sorted(set(job.triple_registry[key]["sources"]))
                continue

            job.triple_registry[key] = {
                "triple": triple,
                "sources": [chunk_index],
            }
            new_count += 1

        job.chunk_submissions[str(chunk_index)] = {
            "triple_keys": [
                self.triple_key(triple) for triple in accepted_triples
            ],
            "duplicate_count": duplicate_count + cross_duplicates,
            "rejected_count": rejected_count,
        }

        for item in evidence_items:
            evidence_id = item.get("evidence_id", "")
            if evidence_id:
                job.evidence.setdefault(evidence_id, []).append(item)

        job.write_stats["duplicate_triples"] = (
            job.write_stats.get("duplicate_triples", 0)
            + duplicate_count
            + cross_duplicates
        )
        job.write_stats["new_triples"] = (
            job.write_stats.get("new_triples", 0) + new_count
        )
        job.updated_at = time.time()
        self._save(job)
        return new_count

    @staticmethod
    def triple_key(triple: Dict) -> str:
        """生成跨块规范化三元组 key。"""
        normalized = {
            "head": triple.get("head_canonical_id")
                    or f"{triple.get('head_type')}:{triple.get('head')}",
            "tail": triple.get("tail_canonical_id")
                    or f"{triple.get('tail_type')}:{triple.get('tail')}",
            "relation": triple.get("relation"),
            "head_properties": triple.get("head_properties") or {},
            "tail_properties": triple.get("tail_properties") or {},
        }
        return json.dumps(normalized, ensure_ascii=False, sort_keys=True, default=str)

    # 相似度候选阈值与 top_k（类级常量，便于调参）
    SUSPECT_THRESHOLD = 0.72
    SUSPECT_TOP_K = 3
    # embedding 通道阈值：向量由宿主 Agent 自产，语义可信度高于字符串启发式，
    # 故复用阈值（0.92）远高于 suspect 阈值（0.80）
    EMBED_REUSE_THRESHOLD = 0.92
    EMBED_CANDIDATE_THRESHOLD = 0.80

    def resolve_entity(self, job: JobState, entity_type: str,
                       mention: str, explicit_id: Optional[str] = None,
                       mention_embedding: Optional[List[float]] = None) -> Dict:
        """按作业内别名或规范 ID 消歧实体。

        优先级：explicit_id > 字符串精确命中 > embedding 复用（cos ≥ 0.92，
        语义级判断由宿主模型的向量自证）> 相似度预判（字符串 + embedding 候选
        合并回流，status=suspect_duplicate，由 Agent 裁决）> 新建 candidate。

        mention_embedding 为可选字段（宿主 Agent 产出的向量）；不传时行为与
        纯字符串通道完全一致。
        """
        mention = str(mention).strip()
        normalized = re.sub(r"\s+", "", mention).lower()

        if explicit_id:
            entry = job.entity_registry.get(explicit_id)
            if entry:
                entry.setdefault("aliases", [])
                if mention not in entry["aliases"]:
                    entry["aliases"].append(mention)
                return entry

        for entity_id, entry in job.entity_registry.items():
            if entry.get("type") != entity_type:
                continue
            aliases = [entry.get("name", "")] + entry.get("aliases", [])
            if normalized in {
                re.sub(r"\s+", "", str(alias)).lower()
                for alias in aliases
            }:
                if mention not in entry["aliases"]:
                    entry.setdefault("aliases", []).append(mention)
                return entry

        # embedding 复用：宿主模型的语义级相似（cos ≥ 0.92）直接归一，不建 suspect
        if mention_embedding:
            reuse_entry = self._find_embedding_reuse(
                job, entity_type, normalized, mention_embedding)
            if reuse_entry is not None:
                reuse_entry.setdefault("aliases", [])
                if mention not in reuse_entry["aliases"]:
                    reuse_entry["aliases"].append(mention)
                if not reuse_entry.get("_embedding"):
                    reuse_entry["_embedding"] = list(mention_embedding)
                return reuse_entry

        # 相似度预判：字符串候选 + embedding 候选合并，有候选 → 建 suspect_duplicate
        #（不直接定论，候选回流给 Agent）
        candidates = find_candidates(
            mention, job.entity_registry, entity_type,
            threshold=self.SUSPECT_THRESHOLD, top_k=self.SUSPECT_TOP_K,
        )
        if mention_embedding:
            emb_cands = find_embedding_candidates(
                mention, mention_embedding, job.entity_registry, entity_type,
                threshold=self.EMBED_CANDIDATE_THRESHOLD, top_k=self.SUSPECT_TOP_K,
            )
            candidates = self._merge_candidates(candidates, emb_cands)

        seed = f"{entity_type}:{normalized}".encode("utf-8")
        entity_id = f"{entity_type.lower()}:{hashlib.sha1(seed).hexdigest()[:12]}"
        if candidates:
            entry = {
                "entity_id": entity_id,
                "type": entity_type,
                "name": mention,
                "aliases": [mention],
                "status": "suspect_duplicate",
                "disambiguation": candidates,
            }
        else:
            entry = {
                "entity_id": entity_id,
                "type": entity_type,
                "name": mention,
                "aliases": [mention],
                "status": "candidate",
            }
        if mention_embedding:
            entry["_embedding"] = list(mention_embedding)
        job.entity_registry[entity_id] = entry
        return entry

    def _find_embedding_reuse(self, job: JobState, entity_type: str,
                              normalized: str,
                              mention_embedding: List[float]) -> Optional[Dict]:
        """cos ≥ EMBED_REUSE_THRESHOLD 且字符串非精确相等的已有实体（取最高分）"""
        best_id: Optional[str] = None
        best_score = self.EMBED_REUSE_THRESHOLD
        for entity_id, entry in job.entity_registry.items():
            if entry.get("type") != entity_type:
                continue
            names = [entry.get("name", "")] + list(entry.get("aliases", []))
            if normalized in {re.sub(r"\s+", "", str(n)).lower() for n in names if n}:
                continue  # 字符串精确相等本应已在前面的分支命中，防御跳过
            vec = entry.get("_embedding")
            if not vec:
                continue
            score = cosine_similarity(mention_embedding, vec)
            if score >= best_score:
                best_id, best_score = entity_id, score
        return job.entity_registry.get(best_id) if best_id else None

    @staticmethod
    def _merge_candidates(string_cands: List[Dict],
                          emb_cands: List[Dict]) -> List[Dict]:
        """按 entity_id 合并字符串/embedding 两个候选列表，各取最高分，降序截断 top_k"""
        merged: Dict[str, Dict] = {}
        for c in list(string_cands) + list(emb_cands):
            eid = c["entity_id"]
            if eid not in merged or c["score"] > merged[eid]["score"]:
                merged[eid] = c
        return sorted(merged.values(), key=lambda c: c["score"], reverse=True)[:3]

    def confirm_distinct(self, job: JobState, entity_id: str) -> bool:
        """Agent 裁决"确是不同实体"：suspect_duplicate → confirmed；不存在返回 False"""
        entry = job.entity_registry.get(entity_id)
        if not entry:
            return False
        if entry.get("status") == "suspect_duplicate":
            entry["status"] = "confirmed"
            job.updated_at = time.time()
            self._save(job)
        return True

    def collect_disambiguation_candidates(self, job: JobState) -> List[Dict]:
        """收集 job 内全部未裁决的 suspect_duplicate 实体及其候选快照"""
        out = []
        for entity_id, entry in job.entity_registry.items():
            if entry.get("status") == "suspect_duplicate":
                out.append({
                    "new_mention": entry.get("name", ""),
                    "new_type": entry.get("type", ""),
                    "new_entity_id": entity_id,
                    "candidates": entry.get("disambiguation", []),
                })
        return out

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
