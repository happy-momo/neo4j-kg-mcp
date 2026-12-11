"""
参数化 Cypher 查询生成（防注入）

移植自主项目 utils/cypher_generator.py：
- 标签/关系类型清洗为合法标识符后内插
- 属性值通过 $param 参数化传递，杜绝 Cypher 注入
- 写入统一使用 MERGE（幂等，重复提交/断点续传不产生重复节点）
"""

import re
from dataclasses import dataclass
from typing import Dict, List


@dataclass
class CypherQuery:
    """Cypher 查询对象"""
    query: str
    parameters: Dict


def sanitize_identifier(identifier: str) -> str:
    """清理标识符（节点标签、关系类型、属性名）"""
    if not identifier:
        return ""
    sanitized = re.sub(r'[^\w]', '', str(identifier))
    if sanitized and sanitized[0].isdigit():
        sanitized = '_' + sanitized
    return sanitized


def sanitize_value(value):
    """清理属性值，保留 Neo4j 可直接接收的原生类型。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return re.sub(r'[\x00-\x08\x0b-\x0c\x0e-\x1f]', '', value)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, list):
        return [sanitize_value(item) for item in value]
    return re.sub(r'[\x00-\x08\x0b-\x0c\x0e-\x1f]', '', str(value))


def _dedupe_strings(items) -> List[str]:
    """去重保序的非空字符串列表（aliases 写入节点属性用）"""
    out: List[str] = []
    for item in items or []:
        s = sanitize_value(item)
        if s and s not in out:
            out.append(s)
    return out


def generate_upsert_query(triple: dict) -> CypherQuery:
    """
    为一条三元组生成参数化 MERGE 查询。

    三元组字段: head, head_type, head_properties, relation, tail, tail_type, tail_properties
    （应先经过 schema_manager.validate_triples 校验）
    """
    head_type = sanitize_identifier(triple["head_type"])
    tail_type = sanitize_identifier(triple["tail_type"])
    relation = sanitize_identifier(triple["relation"])

    params: Dict = {
        "head_name": sanitize_value(triple["head"]),
        "tail_name": sanitize_value(triple["tail"]),
    }

    head_id = triple.get("head_canonical_id")
    tail_id = triple.get("tail_canonical_id")
    if head_id:
        params["head_entity_id"] = sanitize_value(head_id)
        # canonical 命中已有节点：主名先到先得（coalesce 只在 name 为空时写入），
        # 别名 mention 不覆盖首个 mention 建立的主名（last-write-wins 缺陷）
        query = f"MERGE (h:{head_type} {{entity_id: $head_entity_id}}) " \
                f"SET h.name = coalesce(h.name, $head_name)"
    else:
        query = f"MERGE (h:{head_type} {{name: $head_name}})"

    head_aliases = _dedupe_strings(triple.get("head_aliases") or [])
    if head_id and head_aliases:
        # registry 收编的别名同步进节点属性（与 resolve_entity 的 aliases 语义对齐）
        params["head_aliases"] = head_aliases
        query += (" SET h.aliases = coalesce(h.aliases, []) + "
                  "[a IN $head_aliases WHERE NOT a IN coalesce(h.aliases, [])]")

    head_props = _build_props_clause("h", "head", triple.get("head_properties") or {}, params)
    if head_props:
        query += f" SET {', '.join(head_props)}"

    if tail_id:
        params["tail_entity_id"] = sanitize_value(tail_id)
        query = query + f" MERGE (t:{tail_type} {{entity_id: $tail_entity_id}}) " \
                        f"SET t.name = coalesce(t.name, $tail_name)"
    else:
        query += f" MERGE (t:{tail_type} {{name: $tail_name}})"

    tail_aliases = _dedupe_strings(triple.get("tail_aliases") or [])
    if tail_id and tail_aliases:
        params["tail_aliases"] = tail_aliases
        query += (" SET t.aliases = coalesce(t.aliases, []) + "
                  "[a IN $tail_aliases WHERE NOT a IN coalesce(t.aliases, [])]")

    tail_props = _build_props_clause("t", "tail", triple.get("tail_properties") or {}, params)
    if tail_props:
        query += f" SET {', '.join(tail_props)}"

    relation_property_keys = (
        "job_id", "document_id", "chunk_index", "evidence_quote",
        "evidence_start", "evidence_end", "confidence", "statement_type",
    )
    has_evidence = any(
        triple.get(key) is not None
        for key in ("evidence_quote", "evidence_start", "evidence_end")
    )
    # statement_type/confidence 是置信度分层标记，无条件写入（unverified 也要落库可查询）；
    # evidence_* 三件与溯源属性仍随证据存在
    always_write = {"statement_type", "confidence", "job_id", "document_id", "chunk_index"}
    relation_properties = {
        key: sanitize_value(triple[key])
        for key in relation_property_keys
        if key in triple and triple[key] is not None
        and (has_evidence or key in always_write)
    }
    if relation_properties:
        params["relation_properties"] = relation_properties
        query += f" MERGE (h)-[r:{relation}]->(t) SET r += $relation_properties"
    else:
        query += f" MERGE (h)-[:{relation}]->(t)"

    return CypherQuery(query=query, parameters=params)


def _build_props_clause(var: str, prefix: str, props: Dict, params: Dict) -> List[str]:
    """生成 SET 子句片段；属性键清洗为标识符，键冲突时加序号后缀"""
    clauses = []
    used_keys = set()
    for k, v in props.items():
        safe_k = sanitize_identifier(k)
        if not safe_k or safe_k == "name" or v is None:
            continue
        param_key = f"{prefix}_{safe_k}"
        # 同名键冲突（如清洗后重名）：追加序号
        n = 1
        while param_key in params:
            n += 1
            param_key = f"{prefix}_{safe_k}_{n}"
        params[param_key] = sanitize_value(v)
        prop_name = safe_k if param_key == f"{prefix}_{safe_k}" else f"{safe_k}_{n}"
        if prop_name in used_keys:
            continue
        used_keys.add(prop_name)
        clauses.append(f"{var}.{prop_name} = ${param_key}")
    return clauses


def generate_batch_queries(triples: List[dict], batch_size: int = 50) -> List[List[CypherQuery]]:
    """
    将多条三元组打包为事务批次。

    每批封装为一个 UNWIND 查询不可行（属性键动态），因此按事务批分组的
    单条查询列表返回，由 graph_store 在同一事务内执行。
    """
    queries = [generate_upsert_query(t) for t in triples]
    batches = []
    for i in range(0, len(queries), batch_size):
        batches.append(queries[i:i + batch_size])
    return batches
