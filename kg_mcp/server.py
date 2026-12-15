"""
Neo4j-Graph-MCP Server 入口

16 个 tools，全部为 Agent 显式调用的显式接口：
- configure_neo4j       连接配置（env 已配置时可选；HTTP 暴露模式下禁用）
- list_schema_templates 内置 Schema 模板摘要（全文用 get_schema_template）
- get_schema_template   按名获取内置模板完整 YAML
- validate_schema       Schema 校验（错误清单回流供 Agent 迭代）
- start_extraction      开始抽取：解析分块，返回第一块 + 抽取指令
- submit_triples        提交三元组：校验（拒绝原因回流）→ 写入 → 返回下一块
- submit_triples_batch  批量提交多块：一次往返处理最多 10 块，单条失败隔离
- resubmit_triples      重提被拒/修正后的三元组：重新校验写入，不移动块进度
- get_job_status        任务进度（含未裁决消歧数）
- list_jobs             全部任务摘要（找回 job_id）
- delete_job            删除任务进度（HTTP 暴露模式下禁用；不删图数据）
- resume_extraction     断点续传
- confirm_entities      消歧裁决：确认 suspect_duplicate 实体"确是不同实体"
- merge_entities        消歧裁决：把 source 实体确定性合并进 target 实体
- query_graph           只读 Cypher 查询（白名单，CALL db.* 只读系统调用放行）
- get_graph_stats       图谱统计（节点/关系按类型计数）

启动方式：
    python -m kg_mcp.server              # stdio（Claude Code / Cursor）
    python -m kg_mcp.server --http       # Streamable HTTP（WorkBuddy / Dify 等平台）
"""

import argparse
import hashlib
import logging
import re
import sys
import time
from functools import lru_cache
from pathlib import Path
from typing import Optional

# 保证以 `python -m kg_mcp.server` 或脚本方式运行时包可导入
sys.path.insert(0, str(Path(__file__).parent.parent))

from mcp.server.auth.provider import AccessToken
from mcp.server.fastmcp import FastMCP

from kg_mcp.cypher import generate_batch_queries
from kg_mcp.doc_loader import load_and_chunk
from kg_mcp.entity_similarity import similar
from kg_mcp.extraction_store import extraction_store
from kg_mcp.graph_store import graph_store
from kg_mcp.schema_manager import (
    SCHEMA_TEMPLATES,
    SchemaValidationError,
    get_template_yaml,
    parse_and_validate_schema,
    validate_triples,
)
from kg_mcp.settings import Neo4jTarget, get_auth_token, get_env_neo4j_target

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
logger = logging.getLogger("kg_mcp")


class StaticTokenVerifier:
    """极简 Bearer 令牌验证器：比对恒定令牌，用于 HTTP 模式的访问控制。

    默认并行 secured by MCP_AUTH_TOKEN。只通过 FastMCP 的 token_verifier 挂载到
    HTTP transport；stdio transport 不经过鉴权（本地父子进程管道天然可信）。
    """

    def __init__(self, token: str):
        self._token = token

    async def verify_token(self, token: str):
        if token == self._token:
            return AccessToken(token=token, client_id="static", scopes=["*"])
        return None


def _make_server() -> FastMCP:
    """构造 MCP Server 实例。

    设置 MCP_AUTH_TOKEN 时，HTTP transport 强制 Bearer 鉴权（否则 401）；
    未设置则 HTTP 与 stdio 都不鉴权（向后兼容）。stdio 本地使用不受影响。
    """
    token = get_auth_token()
    kwargs = {}
    if token:
        from mcp.server.auth.settings import AuthSettings

        kwargs.update(
            token_verifier=StaticTokenVerifier(token),
            auth=AuthSettings(
                issuer_url="http://localhost",          # 占位；静态令牌不发起真实 OAuth
                resource_server_url="http://localhost/mcp",
                required_scopes=["*"],
            ),
        )
        logger.info("HTTP 鉴权已启用（MCP_AUTH_TOKEN 已设置）")
    return FastMCP(
        "neo4j-kg-mcp",
        instructions=(
            "知识图谱抽取服务器（不含 LLM）。典型流程：\n"
            "1. 若尚未配置 Neo4j（configure_neo4j 或环境变量），先配置连接；\n"
            "2. list_schema_templates 查看模板 / 起草 YAML，用 validate_schema 校验迭代；\n"
            "3. start_extraction 开始任务，按返回的 chunk_text 抽取三元组；\n"
            "4. submit_triples 提交三元组，根据 rejected 原因修正后可用 resubmit_triples 重发，循环至完成；\n"
            "5. get_job_status 汇总，query_graph 验证入库结果。\n"
            "中断后用 resume_extraction 续传，不会重复录入。"
        ),
        **kwargs,
    )


mcp = _make_server()


# ==================== 辅助 ====================

def _ensure_graph_configured() -> Optional[str]:
    """确保 Neo4j 已配置；env 有配置但 store 未连接时自动连接"""
    if graph_store.is_configured():
        return None
    env_target = get_env_neo4j_target()
    if env_target:
        ok, msg = graph_store.configure(env_target)
        if ok:
            return None
        return f"环境变量中的 Neo4j 配置连接失败: {msg}"
    return (
        "Neo4j 未配置。请调用 configure_neo4j，"
        "或在 MCP Server 环境变量中设置 NEO4J_URI / NEO4J_USER / NEO4J_PASSWORD"
    )


def _resolve_schema(schema) -> tuple:
    """解析 schema 参数（YAML 字符串或模板名）。返回 (Schema, 错误信息)"""
    if isinstance(schema, dict):
        template = schema.get("template")
        if not template:
            return None, "schema 对象只支持 {\"template\": \"模板名\"}，YAML 请直接传字符串"
        yaml_text = get_template_yaml(template)
        if yaml_text is None:
            return None, (
                f"未知模板: {template!r}。可用模板: {list(SCHEMA_TEMPLATES.keys())}"
            )
        schema_yaml = yaml_text
    elif isinstance(schema, str):
        schema_yaml = schema
    else:
        return None, "schema 必须是 YAML 字符串或 {\"template\": ...}"

    try:
        return _parse_schema_cached(schema_yaml), None
    except SchemaValidationError as e:
        return None, "Schema 校验失败:\n" + "\n".join(f"- {err}" for err in e.errors)


@lru_cache(maxsize=64)
def _parse_schema_cached(schema_yaml: str):
    """schema 解析缓存：job 生命周期内 schema_yaml 不可变，同一 yaml 反复解析是纯浪费。

    key 为 yaml 全文；Schema 对象按约定视为只读（调用方不得修改）。
    缓存失败结果不保留——SchemaValidationError 直接抛出，lru_cache 不缓存异常。
    """
    return parse_and_validate_schema(schema_yaml)


def _build_extraction_instructions(schema) -> str:
    """给 Agent 的抽取指令模板"""
    return (
        "请从下面的文本块中抽取符合 Schema 的知识三元组。\n"
        "要求：\n"
        "1. 只使用 Schema 中定义的实体类型、关系类型和属性名；\n"
        "2. 严格遵守关系端点约束（head/tail 类型必须匹配）；\n"
        "3. 禁止推测和创造文本中不存在的信息；\n"
        "4. 实体名称使用文本中的原始表述；\n"
        "5. 本块没有符合条件的内容时，返回空数组 []。\n\n"
        "输出 JSON 数组，每条格式：\n"
        '{"head": "实体名", "head_type": "类型", "head_properties": {"属性": "值"},\n'
        '  "relation": "关系", "tail": "实体名", "tail_type": "类型", "tail_properties": {}}\n\n'
        "Schema 约束:\n" + schema.to_constraints_text()
    )


def _prune_known_entities(chunk_text: str, registry: dict,
                          max_entities: int = 40) -> list:
    """
    实体表 Top-K 相关性裁剪（确定性，零语义）。

    解决已知问题：全量回传 entity_registry 在长任务里线性膨胀，稀释 LLM 注意力
    （lost in the middle）。裁剪优先级：子串命中 > 相似 > 创建序兜底；
    保证实体表永不完全为空。
    """
    if not registry:
        return []

    # 1) 子串命中：name/alias 出现在当前块文本里（双向任一）——最可能涉及的实体
    #    注意空串包含恒真（"" in s == True），两侧都须非空
    substring_ids: list = []
    for entity_id, entry in registry.items():
        names = [entry.get("name", "")] + list(entry.get("aliases", []))
        if chunk_text and any(n and (n in chunk_text or chunk_text in n) for n in names):
            substring_ids.append(entity_id)

    # 2) 相似补齐：从块文本粗提词元（≥2 字），与实体名做字符串相似度
    similar_ids: list = []
    tokens = [t for t in re.split(r'[^\w一-鿿]+', chunk_text) if len(t) >= 2]
    if len(substring_ids) < max_entities and tokens:
        for entity_id, entry in registry.items():
            if entity_id in substring_ids:
                continue
            names = [entry.get("name", "")] + list(entry.get("aliases", []))
            best = max((similar(t, n) for t in tokens for n in names if n), default=0.0)
            if best >= 0.6:
                similar_ids.append(entity_id)

    relevant = substring_ids + [i for i in similar_ids if i not in substring_ids]

    # 3) 兜底：按创建序补齐到 max(10, 总数//4)
    floor = max(10, len(registry) // 4)
    for entity_id in registry:
        if len(relevant) >= floor:
            break
        if entity_id not in relevant:
            relevant.append(entity_id)

    relevant = relevant[:max_entities]

    substring_set = set(substring_ids)
    similar_set = set(similar_ids)
    out = []
    for entity_id in relevant:
        entry = registry[entity_id]
        item = {
            "entity_id": entity_id,
            "name": entry.get("name", ""),
            "type": entry.get("type", ""),
            "aliases": entry.get("aliases", []),
            "relevance": ("substring" if entity_id in substring_set
                          else "similar" if entity_id in similar_set
                          else "recent"),
        }
        # embedding 通道：带出存量向量供 Agent 在同一向量空间比对后续 mention
        if entry.get("_embedding"):
            item["embedding"] = entry["_embedding"]
        out.append(item)
    return out


def _next_chunk_payload(job, chunk_index: Optional[int]) -> dict:
    """组装返回给 Agent 的下一块信息；已完成返回 None。

    instructions 差异化：块 0 携带完整指令（含 Schema 约束全文）；后续块只带
    reminder——约束全文随块数线性重复是纯 token 浪费，Agent 在同一会话内
    已持有首块指令。
    """
    if chunk_index is None or chunk_index >= job.total_chunks:
        return None
    chunk_context = ""
    if chunk_index > 0:
        previous = job.chunk_texts[chunk_index - 1]
        chunk_context = previous[-300:] if len(previous) > 300 else previous
    chunk_text = job.chunk_texts[chunk_index]
    payload = {
        "chunk_index": chunk_index,
        "chunk_text": chunk_text,
        "chunk_context": chunk_context,
        "known_entities": _prune_known_entities(chunk_text, job.entity_registry),
    }
    if chunk_index == 0:
        payload["instructions"] = _build_extraction_instructions_from_schema_yaml(
            job.schema_yaml)
    else:
        payload["instructions_unchanged"] = True
        payload["instructions_reminder"] = (
            "Schema 约束与首块 instructions 相同：只使用 Schema 定义的实体类型/关系/"
            "属性名，遵守关系端点约束，禁止推测；本块无内容返回 []。"
        )
    return payload


def _build_extraction_instructions_from_schema_yaml(schema_yaml: str) -> str:
    try:
        schema = _parse_schema_cached(schema_yaml)
        return _build_extraction_instructions(schema)
    except SchemaValidationError:
        return "（Schema 已变更，请重新调用 validate_schema 确认）"


# ==================== 1. 配置 ====================

@mcp.tool()
def configure_neo4j(uri: str, user: str, password: str) -> str:
    """配置并测试 Neo4j 连接。环境变量已配置时可不调用。

    注意：HTTP 暴露模式（已设置 MCP_AUTH_TOKEN）下本工具被禁用——防止任意到达端口的
    客户端把图写库目标重指到其控制的 Neo4j（连接接管）。此模式下请改用环境变量
    NEO4J_URI / NEO4J_USER / NEO4J_PASSWORD 提供连接。stdio 本地模式不受影响。

    Args:
        uri: Neo4j Bolt URI，如 bolt://localhost:7687
        user: 用户名
        password: 密码
    """
    if get_auth_token():
        return (
            "HTTP 暴露模式下已禁用 configure_neo4j（防止连接被任意客户端接管）。"
            "请通过环境变量 NEO4J_URI/NEO4J_USER/NEO4J_PASSWORD 配置连接后重启服务。"
        )
    ok, msg = graph_store.configure(Neo4jTarget(uri=uri, user=user, password=password))
    return msg if ok else f"失败: {msg}"


# ==================== 2. Schema ====================

@mcp.tool()
def list_schema_templates() -> str:
    """列出内置 Schema 模板摘要（名称/适用场景/实体与关系数量）。

    完整 YAML 用 get_schema_template(name) 按需获取。
    """
    import json

    import yaml as _yaml

    out = []
    for name, tpl in SCHEMA_TEMPLATES.items():
        data = _yaml.safe_load(tpl["yaml"]) or {}
        out.append({
            "name": name,
            "description": tpl["description"],
            "entity_types": len(data.get("entities", [])),
            "relationships": len(data.get("relationships", [])),
        })
    return json.dumps({
        "templates": out,
        "hint": "调用 get_schema_template(name) 获取完整 YAML",
    }, ensure_ascii=False)


@mcp.tool()
def get_schema_template(name: str) -> str:
    """获取指定内置 Schema 模板的完整 YAML（先经 validate_schema 校验后用于 start_extraction）。

    Args:
        name: list_schema_templates 返回的模板名
    """
    yaml_text = get_template_yaml(name)
    if yaml_text is None:
        return f"未知模板: {name!r}。可用模板: {list(SCHEMA_TEMPLATES.keys())}"
    return yaml_text


@mcp.tool()
def validate_schema(schema: str = "", schema_yaml: str = "") -> str:
    """校验 Schema YAML。返回通过摘要或结构化错误清单（按清单修正后重新提交）。

    Schema 格式: entities（name + properties 列表）+ relationships（head/relation/tail）。

    Args:
        schema: Schema YAML 字符串（推荐参数名，与 start_extraction 的 schema 一致）
        schema_yaml: 兼容别名（旧版参数名，与 schema 同时传入时报错）
    """
    # 兼容别名处理：schema 与 schema_yaml 歧义同传时报错，不静默取一
    if schema and schema_yaml:
        return "参数歧义: schema 与 schema_yaml 同时传入，请只传 schema"
    payload = schema or schema_yaml
    if not payload:
        return "缺少参数: 请传入 schema（Schema YAML 字符串）"
    schema_yaml_str = payload
    try:
        parsed = parse_and_validate_schema(schema_yaml_str)
    except SchemaValidationError as e:
        return "校验失败，请修正以下问题:\n" + "\n".join(f"- {err}" for err in e.errors)

    rel_lines = [f"  - {rel}: {info['head']} -> {info['tail']}"
                 for rel, info in parsed.relationships.items()]
    return (
        f"校验通过。\n实体类型 ({len(parsed.entities)}): {parsed.entity_names}\n"
        f"关系 ({len(parsed.relationships)}):\n" + "\n".join(rel_lines)
    )


# ==================== 3. 抽取主循环 ====================

@mcp.tool()
def start_extraction(document: dict, schema, chunk_size: int = 2000, chunk_overlap: int = 200) -> str:
    """开始知识抽取任务：解析文档、按 Schema 分块，返回第一个文本块。

    抽取本身由你（Agent/LLM）完成：读取返回的 chunk_text，产出三元组，
    调用 submit_triples 提交；返回值会自动带出下一块，循环直到 chunks_remaining 为 0。

    Args:
        document: {"type": "path", "path": "..."} 本地文件；{"type": "folder", "path": "..."}
                  批量；或 {"type": "text", "content": "...", "name": "..."} 内联文本
        schema: YAML 字符串，或 {"template": "模板名"}（先经 validate_schema 校验）
        chunk_size: 单块最大字符数，默认 2000
        chunk_overlap: 相邻块重叠字符数（0 关闭），默认 200。重叠区为前块尾部原文的
                  连续拼接，跨块边界的事实与指代在相邻两块中都完整可定位
    """
    err = _ensure_graph_configured()
    if err:
        return err

    schema_obj, err = _resolve_schema(schema)
    if err:
        return err

    if not (200 <= chunk_size <= 8000):
        return "chunk_size 必须在 200-8000 之间"
    if not (0 <= chunk_overlap < chunk_size):
        return f"chunk_overlap 必须满足 0 <= chunk_overlap < chunk_size（got {chunk_overlap}, chunk_size={chunk_size}）"

    chunks, err = load_and_chunk(document, max_chunk_size=chunk_size,
                                 min_chunk_size=min(500, chunk_size), overlap=chunk_overlap)
    if err:
        return f"文档加载失败: {err}"
    document_text = "\n".join(chunks)
    document_sha256 = hashlib.sha256(document_text.encode("utf-8")).hexdigest()
    document_id = f"doc:{document_sha256[:16]}"

    job = extraction_store.create_job(
        document_name=document.get("name") or document.get("path", "document"),
        schema=schema_obj,
        chunk_texts=chunks,
        chunk_size=chunk_size,
        document_id=document_id,
        document_sha256=document_sha256,
    )

    import json
    payload = _next_chunk_payload(job, 0)
    return json.dumps({
        "job_id": job.job_id,
        "total_chunks": job.total_chunks,
        "document": job.document_name,
        **payload,
        "next_step": "抽取 chunk_text 中的三元组，调用 submit_triples(job_id, 0, triples) 提交",
    }, ensure_ascii=False)


@mcp.tool()
def submit_triples(job_id: str, chunk_index: int, triples: list) -> str:
    """提交某块抽取的三元组：校验（非法者拒绝并说明原因）→ 写入 Neo4j → 返回下一块。

    Args:
        job_id: start_extraction 返回的任务 ID
        chunk_index: 当前处理的块索引
        triples: 三元组数组，每条含 head/head_type/head_properties/relation/tail/tail_type/tail_properties；
                 本块无内容时传 []
    """
    import json

    err = _ensure_graph_configured()
    if err:
        return err

    if not isinstance(triples, list):
        return "triples 必须是数组（本块无内容时传 []）"

    # 任务级文件锁：HTTP 模式下多客户端并发提交同一 job 时互斥，
    # 防止分片文件读-改-写互相覆盖；入锁后重新加载最新状态
    with extraction_store.job_lock(job_id):
        job = extraction_store.load_job(job_id)
        if job is None:
            return f"任务不存在: {job_id}"

        result = _submit_one(job, chunk_index, triples)
        return json.dumps(result, ensure_ascii=False)


def _submit_one(job, chunk_index: int, triples) -> dict:
    """单块提交的核心处理（调用方须已持有 job_lock 并传入最新 job 状态）。

    返回结构化 dict（不是 JSON 字符串）——submit_triples 与 submit_triples_batch
    共用本函数；批工具在外层对每条 submission 隔离异常。
    """
    if chunk_index in job.completed:
        # 幂等：重复提交直接推进
        nxt = job.pending_chunks()
        payload = _next_chunk_payload(job, nxt[0]) if nxt else None
        return {
            "chunk_index": chunk_index,
            "note": f"块 {chunk_index} 已提交过（MERGE 幂等，未重复录入）",
            "chunks_remaining": len(nxt),
            **({"next_chunk": payload} if payload else {"state": "finished"}),
        }

    if not (0 <= chunk_index < job.total_chunks):
        return {"chunk_index": chunk_index, "error": f"chunk_index 越界: 0 <= {chunk_index} < {job.total_chunks}"}

    if not isinstance(triples, list):
        return {"chunk_index": chunk_index, "error": "triples 必须是数组（本块无内容时传 []）"}

    # 校验三元组
    schema_obj = _parse_schema_cached(job.schema_yaml)
    validation = validate_triples(triples, schema_obj)

    chunk_text = job.chunk_texts[chunk_index]
    evidence_items = []
    unverified_count = 0
    semantic_rejected = []
    resolved_triples = []

    for triple in validation.accepted:
        embedding_model = triple.pop("embedding_model", None)
        head = extraction_store.resolve_entity(
            job,
            triple["head_type"],
            triple["head"],
            triple.get("head_canonical_id"),
            mention_embedding=triple.pop("head_mention_embedding", None),
            model_tag=embedding_model,
        )
        tail = extraction_store.resolve_entity(
            job,
            triple["tail_type"],
            triple["tail"],
            triple.get("tail_canonical_id"),
            mention_embedding=triple.pop("tail_mention_embedding", None),
            model_tag=embedding_model,
        )
        triple["head_canonical_id"] = head["entity_id"]
        triple["tail_canonical_id"] = tail["entity_id"]
        # registry 累积的别名随写入进节点属性（alias mention 不再只活在 job.json）
        # 仅同步主名之外的别名；无别名历史则不带子句（避免每个三元组冗余 SET）
        head_name = head.get("name", "")
        tail_name = tail.get("name", "")
        triple["head_aliases"] = [a for a in head.get("aliases", []) if a != head_name]
        triple["tail_aliases"] = [a for a in tail.get("aliases", []) if a != tail_name]
        triple["job_id"] = job.job_id
        triple["document_id"] = job.document_id
        triple["chunk_index"] = chunk_index

        evidence_quote = triple.pop("evidence_quote", None)
        evidence_start = triple.pop("evidence_start", None)
        evidence_end = triple.pop("evidence_end", None)
        confidence = triple.pop("confidence", None)
        statement_type = triple.pop("statement_type", None)

        if evidence_quote:
            quote_position = chunk_text.find(str(evidence_quote))
            if quote_position < 0:
                semantic_rejected.append({
                    "triple": triple,
                    "reason": "证据原文不属于当前 chunk",
                })
                continue
            if evidence_start is None:
                evidence_start = quote_position
            if evidence_end is None:
                evidence_end = evidence_start + len(str(evidence_quote))
        else:
            # 无证据三元组照样入库，但打置信度分层标记（unverified 落库可查询）
            unverified_count += 1

        if evidence_quote:
            triple["evidence_quote"] = evidence_quote
            triple["evidence_start"] = evidence_start
            triple["evidence_end"] = evidence_end
            triple["confidence"] = confidence if confidence is not None else 1.0
            triple["statement_type"] = statement_type or "explicit"
            evidence_id = hashlib.sha256(
                f"{job.document_id}:{chunk_index}:{evidence_quote}".encode("utf-8")
            ).hexdigest()[:16]
            evidence_items.append({
                "evidence_id": evidence_id,
                "job_id": job.job_id,
                "document_id": job.document_id,
                "chunk_index": chunk_index,
                "quote": evidence_quote,
                "start": evidence_start,
                "end": evidence_end,
                "confidence": triple["confidence"],
                "statement_type": triple["statement_type"],
            })
        else:
            triple["confidence"] = confidence if confidence is not None else 0.0
            triple["statement_type"] = "unverified"

        resolved_triples.append(triple)

    # 跨块规范化去重：同一规范实体、关系、属性只写入一次。
    new_triples = []
    for triple in resolved_triples:
        key = extraction_store.triple_key(triple)
        if key not in job.triple_registry:
            new_triples.append(triple)

    recorded_duplicate_count = sum(
        1 for triple in resolved_triples
        if extraction_store.triple_key(triple) in job.triple_registry
    )
    # 写入 Neo4j（单块事务批）
    write_errors = []
    if new_triples:
        for batch in generate_batch_queries(new_triples, batch_size=50):
            ok_count, errs = graph_store.write_triples(batch)
            write_errors.extend(errs)

    new_count = 0
    if not write_errors:
        new_count = extraction_store.record_submission(
            job,
            chunk_index,
            resolved_triples,
            validation.duplicate_count,
            len(validation.rejected) + len(semantic_rejected),
            evidence_items,
        )

    # 记录进度
    extraction_store.mark_chunk_done(
        job, chunk_index, new_count, len(validation.rejected) + len(semantic_rejected)
    )

    # 组装响应
    response = {
        "chunk_index": chunk_index,
        "accepted": len(resolved_triples),
        "duplicate_count": validation.duplicate_count + recorded_duplicate_count,
        "new_triples": new_count,
        "unverified_count": unverified_count,
        "semantic_rejected": semantic_rejected,
        "rejected": [
            {"triple": r.triple, "reason": r.reason} for r in validation.rejected
        ] + [
            item for item in semantic_rejected
        ],
        "write_errors": write_errors,
        "disambiguation_candidates": extraction_store.collect_disambiguation_candidates(job),
    }
    nxt = job.pending_chunks()
    response["chunks_remaining"] = len(nxt)
    if nxt:
        response["next_chunk"] = _next_chunk_payload(job, nxt[0])
        response["next_step"] = (
            "根据 rejected 中的 reason 修正三元组可随下一块重新提交；"
            f"抽取 next_chunk 后调用 submit_triples(job_id, {nxt[0]}, triples)"
            "；多块可一次调用 submit_triples_batch 减少往返"
        )
        if unverified_count:
            response["next_step"] += (
                f"；本块 {unverified_count} 条未带证据，已按 statement_type=unverified 入库，"
                "可后续用 resubmit_triples 补 evidence_quote 提升为 explicit"
            )
    else:
        response["state"] = "finished"
        response["summary"] = job.summary()

    return response


@mcp.tool()
def submit_triples_batch(job_id: str, submissions: list) -> str:
    """批量提交多个块的三元组：一次往返处理多块，减少大文档的对话轮次。

    每条 submission 复用 submit_triples 的单块语义（校验→实体解析→去重→写入→推进），
    顺序处理（前块的实体注册结果对后块的 known_entities/消歧可见）；
    单条失败被隔离（error 记入该条 result，不影响后续条目）。
    整个批次在同一个任务锁内完成。

    Args:
        job_id: start_extraction 返回的任务 ID
        submissions: 提交数组，每条 {"chunk_index": int, "triples": [...]}，
                     一次最多 10 条；triples 字段同 submit_triples
    """
    import json

    err = _ensure_graph_configured()
    if err:
        return err

    if not isinstance(submissions, list) or not submissions:
        return "submissions 必须是非空数组，每条 {\"chunk_index\": int, \"triples\": [...]}"

    MAX_BATCH = 10
    if len(submissions) > MAX_BATCH:
        return f"一次最多提交 {MAX_BATCH} 条 submission（当前 {len(submissions)}）；请分批调用"

    for i, sub in enumerate(submissions):
        if not isinstance(sub, dict) or "chunk_index" not in sub or "triples" not in sub:
            return f"submissions[{i}] 必须是 {{\"chunk_index\": int, \"triples\": [...]}}"

    results = []
    with extraction_store.job_lock(job_id):
        job = extraction_store.load_job(job_id)
        if job is None:
            return f"任务不存在: {job_id}"

        for sub in submissions:
            chunk_index = sub["chunk_index"]
            triples = sub["triples"]
            try:
                results.append(_submit_one(job, chunk_index, triples))
            except Exception as e:
                # 单条失败隔离：记录后继续处理后续 submission
                results.append({
                    "chunk_index": chunk_index,
                    "error": f"处理异常: {e}",
                })

    # 批后统一给出推进位置
    nxt = job.pending_chunks()
    response = {
        "results": results,
        "chunks_remaining": len(nxt),
    }
    if nxt:
        response["next_chunk"] = _next_chunk_payload(job, nxt[0])
        response["next_step"] = (
            f"继续抽取后调用 submit_triples(job_id, {nxt[0]}, triples)"
            "，或继续用 submit_triples_batch 批量提交"
        )
    else:
        response["state"] = "finished"
        response["summary"] = job.summary()

    return json.dumps(response, ensure_ascii=False)


@mcp.tool()
def resubmit_triples(job_id: str, triples: list) -> str:
    """重新提交被拒/修正后的三元组：重新校验并写入，不推进块进度、不落 completed。

    与 submit_triples 的区别：本工具不移动抽取游标，也不影响任务的 completed /
    total_triples 计数。适合修正 submit_triples 响应里 rejected 的三元组（原因已回流）
    后原样或修改后重发；重复提交同一三元组由 Neo4j MERGE 保持幂等。

    Args:
        job_id: start_extraction 返回的任务 ID
        triples: 三元组数组，字段同 submit_triples
                 （head/head_type/head_properties/relation/tail/tail_type/tail_properties）
    """
    import json

    err = _ensure_graph_configured()
    if err:
        return err

    if not isinstance(triples, list):
        return "triples 必须是数组（无待重提内容时传 []）"

    # 任务级文件锁（同 submit_triples）
    with extraction_store.job_lock(job_id):
        job = extraction_store.load_job(job_id)
        if job is None:
            return f"任务不存在: {job_id}"

        # 重新校验三元组（同样支持 rejected 原因回流）
        schema_obj = _parse_schema_cached(job.schema_yaml)
        validation = validate_triples(triples, schema_obj)

        resolved_triples = []
        for triple in validation.accepted:
            embedding_model = triple.pop("embedding_model", None)
            head = extraction_store.resolve_entity(
                job, triple["head_type"], triple["head"], triple.get("head_canonical_id"),
                mention_embedding=triple.pop("head_mention_embedding", None),
                model_tag=embedding_model,
            )
            tail = extraction_store.resolve_entity(
                job, triple["tail_type"], triple["tail"], triple.get("tail_canonical_id"),
                mention_embedding=triple.pop("tail_mention_embedding", None),
                model_tag=embedding_model,
            )
            triple["head_canonical_id"] = head["entity_id"]
            triple["tail_canonical_id"] = tail["entity_id"]
            # 仅同步主名之外的别名；无别名历史则不带子句（避免每个三元组冗余 SET）
            head_name = head.get("name", "")
            tail_name = tail.get("name", "")
            triple["head_aliases"] = [a for a in head.get("aliases", []) if a != head_name]
            triple["tail_aliases"] = [a for a in tail.get("aliases", []) if a != tail_name]
            triple["job_id"] = job.job_id
            triple["document_id"] = job.document_id
            resolved_triples.append(triple)

        new_triples = [
            triple for triple in resolved_triples
            if extraction_store.triple_key(triple) not in job.triple_registry
        ]
        for triple in new_triples:
            key = extraction_store.triple_key(triple)
            job.triple_registry[key] = {"triple": triple, "sources": ["resubmit"]}
        extraction_store._save(job, section="triples")

        # 写入 Neo4j（单块事务批）——注意：不 mark_chunk_done，不改变块进度
        write_errors = []
        if new_triples:
            for batch in generate_batch_queries(new_triples, batch_size=50):
                ok_count, errs = graph_store.write_triples(batch)
                write_errors.extend(errs)

        response = {
            "accepted": validation.accepted_count,
            "duplicate_count": validation.duplicate_count,
            "rejected": [
                {"triple": r.triple, "reason": r.reason} for r in validation.rejected
            ],
            "write_errors": write_errors,
            "disambiguation_candidates": extraction_store.collect_disambiguation_candidates(job),
            "note": (
                "本次重写不计入块进度；已接受的写入库（MERGE 幂等），"
                "仍有拒绝的按 reason 修正后可再次 resubmit_triples"
            ),
        }
        return json.dumps(response, ensure_ascii=False)


# ==================== 4. 任务管理 ====================

@mcp.tool()
def get_job_status(job_id: str) -> str:
    """查询抽取任务进度（已完成块数、三元组数、状态、未裁决消歧数）。"""
    import json

    job = extraction_store.load_job(job_id)
    if job is None:
        return f"任务不存在: {job_id}"
    return json.dumps(job.summary(), ensure_ascii=False)


@mcp.tool()
def list_jobs() -> str:
    """列出全部抽取任务摘要（按更新时间降序），用于找回 job_id 或查看历史任务。"""
    import json

    jobs = extraction_store.list_jobs()
    return json.dumps({
        "count": len(jobs),
        "jobs": jobs,
        "hint": "用 get_job_status(job_id) 查看详情，resume_extraction(job_id) 续传",
    }, ensure_ascii=False)


@mcp.tool()
def delete_job(job_id: str) -> str:
    """删除抽取任务（含进度目录）。注意：不会删除已写入 Neo4j 的图数据。

    HTTP 暴露模式（已设置 MCP_AUTH_TOKEN）下禁用——防止任意客户端删除任务进度。

    Args:
        job_id: 任务 ID（用 list_jobs 查找）
    """
    if get_auth_token():
        return "HTTP 暴露模式下已禁用 delete_job（防止任务进度被任意客户端删除）。"
    ok = extraction_store.delete_job(job_id)
    return f"已删除: {job_id}" if ok else f"任务不存在: {job_id}"


@mcp.tool()
def get_graph_stats() -> str:
    """图谱统计（节点/关系按类型计数，总节点数/总关系数），无需写 Cypher。"""
    import json

    err = _ensure_graph_configured()
    if err:
        return err
    return json.dumps(graph_store.get_statistics(), ensure_ascii=False, default=str)


@mcp.tool()
def resume_extraction(job_id: str) -> str:
    """断点续传：返回第一个未完成的文本块，继续抽取循环。

    Server 重启后进度仍在，可恢复。已完成的块不会重复录入（MERGE 幂等）。
    """
    import json

    err = _ensure_graph_configured()
    if err:
        return err

    job = extraction_store.load_job(job_id)
    if job is None:
        return f"任务不存在: {job_id}"

    pending = job.pending_chunks()
    if not pending:
        return json.dumps({
            "state": "finished",
            "summary": job.summary(),
        }, ensure_ascii=False)

    payload = _next_chunk_payload(job, pending[0])
    return json.dumps({
        "job_id": job.job_id,
        "chunks_remaining": len(pending),
        **payload,
        "next_step": f"抽取后调用 submit_triples(job_id, {pending[0]}, triples)",
    }, ensure_ascii=False)


# ==================== 4.5 消歧裁决 ====================

@mcp.tool()
def confirm_entities(job_id: str, entity_ids: list) -> str:
    """裁决 suspect_duplicate 实体"确是不同实体"：状态置为 confirmed，不再回流。

    Args:
        job_id: 任务 ID
        entity_ids: 要确认为独立实体的 entity_id 列表（来自 submit_triples
                    响应中 disambiguation_candidates 的 new_entity_id）
    """
    import json

    # 任务级文件锁（同 submit_triples）；任务存在性优先于参数校验（保持既有报错优先级）
    with extraction_store.job_lock(job_id):
        job = extraction_store.load_job(job_id)
        if job is None:
            return f"任务不存在: {job_id}"
        if not isinstance(entity_ids, list) or not entity_ids:
            return "entity_ids 必须是非空数组"

        confirmed = 0
        for eid in entity_ids:
            if extraction_store.confirm_distinct(job, str(eid)):
                confirmed += 1
        remaining = extraction_store.collect_disambiguation_candidates(job)
        return json.dumps({
            "confirmed": confirmed,
            "pending_disambiguation": len(remaining),
            "disambiguation_candidates": remaining,
        }, ensure_ascii=False)


@mcp.tool()
def merge_entities(job_id: str, source_entity_id: str, target_entity_id: str) -> str:
    """把 source 实体合并进 target 实体（消歧裁决"是同一实体"后调用）。

    服务器做确定性合并：Neo4j 中 source 的全部关系与属性迁到 target 后删除
    source 节点；registry 中 source 的 name/aliases 并入 target，删除 source。
    source 与 target 必须同 type；图合并失败则 registry 不变更。

    Args:
        job_id: 任务 ID
        source_entity_id: 被合并（随后删除）的实体
        target_entity_id: 保留的实体
    """
    import json

    err = _ensure_graph_configured()
    if err:
        return err

    # 任务级文件锁（同 submit_triples）
    with extraction_store.job_lock(job_id):
        job = extraction_store.load_job(job_id)
        if job is None:
            return f"任务不存在: {job_id}"

        source = job.entity_registry.get(source_entity_id)
        target = job.entity_registry.get(target_entity_id)
        if not source or not target:
            return json.dumps({"error": "实体不存在", "merged": False}, ensure_ascii=False)
        if source_entity_id == target_entity_id:
            return json.dumps({"error": "source 与 target 相同", "merged": False}, ensure_ascii=False)
        if source.get("type") != target.get("type"):
            return json.dumps({
                "error": f"类型不同: {source.get('type')} vs {target.get('type')}",
                "merged": False,
            }, ensure_ascii=False)

        # 1) 图层合并（失败则中止，registry 保持不变）
        ok, msg = graph_store.merge_entity_nodes(source_entity_id, target_entity_id)
        if not ok:
            return json.dumps({"error": f"图合并失败: {msg}", "merged": False}, ensure_ascii=False)

        # 2) registry 合并：name/aliases 收编，删除 source
        target.setdefault("aliases", [])
        if source.get("name") and source["name"] not in target["aliases"] \
                and source["name"] != target["name"]:
            target["aliases"].append(source["name"])
        for alias in source.get("aliases", []):
            if alias not in target["aliases"] and alias != target["name"]:
                target["aliases"].append(alias)
        target["status"] = "confirmed"
        del job.entity_registry[source_entity_id]
        job.updated_at = time.time()
        extraction_store._save(job, section="entities")

        remaining = extraction_store.collect_disambiguation_candidates(job)
        return json.dumps({
            "merged": True,
            "target_entity_id": target_entity_id,
            "target_aliases": target["aliases"],
            "pending_disambiguation": len(remaining),
            "disambiguation_candidates": remaining,
        }, ensure_ascii=False)


# ==================== 5. 图查询 ====================

@mcp.tool()
def query_graph(cypher: str, limit: int = 100) -> str:
    """执行只读 Cypher 查询（验证抽取结果）。

    白名单：仅允许 MATCH/OPTIONAL/WITH/RETURN/UNWIND/SHOW 开头的只读查询，
    以及 CALL db.labels()/db.schema()/db.relationshipTypes()/db.indexes()/db.constraints()
    等只读系统调用；写关键字（CREATE/MERGE/DELETE/SET 等）一律拒绝。
    无论查询是否自带 LIMIT，都强制夹紧到单次上限（默认 100，最大 1000）。
    """
    import json

    err = _ensure_graph_configured()
    if err:
        return err

    if not (1 <= limit <= 1000):
        return "limit 必须在 1-1000 之间"

    records, err = graph_store.query_readonly(cypher, limit=limit)
    if err:
        return f"查询失败: {err}"

    return json.dumps({"count": len(records), "records": records}, ensure_ascii=False, default=str)


# ==================== 6. MCP Resources ====================

@mcp.resource("kg://jobs", mime_type="application/json")
def jobs_resource() -> str:
    """全部抽取任务的摘要列表（JSON）"""
    import json
    return json.dumps(extraction_store.list_jobs(), ensure_ascii=False)


@mcp.resource("kg://jobs/{job_id}", mime_type="application/json")
def job_resource(job_id: str) -> str:
    """单个抽取任务的进度摘要（JSON）"""
    import json
    job = extraction_store.load_job(job_id)
    if job is None:
        return json.dumps({"error": f"任务不存在: {job_id}"}, ensure_ascii=False)
    return json.dumps(job.summary(), ensure_ascii=False)


@mcp.resource("kg://schema-templates", mime_type="application/json")
def schema_templates_resource() -> str:
    """内置 Schema 模板摘要列表（JSON），全文见 kg://schema-templates/{name}"""
    import json

    import yaml as _yaml

    out = []
    for name, tpl in SCHEMA_TEMPLATES.items():
        data = _yaml.safe_load(tpl["yaml"]) or {}
        out.append({
            "name": name,
            "description": tpl["description"],
            "entity_types": len(data.get("entities", [])),
            "relationships": len(data.get("relationships", [])),
            "uri": f"kg://schema-templates/{name}",
        })
    return json.dumps(out, ensure_ascii=False)


@mcp.resource("kg://schema-templates/{name}", mime_type="text/yaml")
def schema_template_resource(name: str) -> str:
    """指定内置 Schema 模板的完整 YAML"""
    yaml_text = get_template_yaml(name)
    if yaml_text is None:
        return f"未知模板: {name!r}。可用: {list(SCHEMA_TEMPLATES.keys())}"
    return yaml_text


# ==================== 7. MCP Prompts ====================

@mcp.prompt(title="KG 抽取指令")
def kg_extraction_prompt(schema_yaml: str, focus: str = "") -> str:
    """生成知识三元组抽取指令（内嵌 Schema 约束），可用 focus 附加聚焦要求。"""
    schema, err = _resolve_schema(schema_yaml)
    if err:
        return f"Schema 无效，请先修正：\n{err}"
    instructions = _build_extraction_instructions(schema)
    if focus:
        instructions += f"\n\n聚焦要求：{focus}"
    return instructions


# ==================== 启动 ====================

def main():
    parser = argparse.ArgumentParser(description="Neo4j-Graph-MCP Server")
    parser.add_argument("--http", action="store_true", help="以 Streamable HTTP 模式运行（默认 stdio）")
    parser.add_argument("--host", default="127.0.0.1", help="HTTP 监听地址")
    parser.add_argument("--port", type=int, default=8765, help="HTTP 监听端口")
    args = parser.parse_args()

    if args.http:
        logger.info("启动 HTTP transport: %s:%d", args.host, args.port)
        mcp.settings.host = args.host
        mcp.settings.port = args.port
        mcp.run(transport="streamable-http")
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
