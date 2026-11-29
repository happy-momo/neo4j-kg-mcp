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


def sanitize_value(value) -> str:
    """清理字符串值（移除控制字符；值本身参数化传递，无需转义引号）"""
    if value is None:
        return ""
    return re.sub(r'[\x00-\x08\x0b-\x0c\x0e-\x1f]', '', str(value))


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

    query = f"MERGE (h:{head_type} {{name: $head_name}})"

    head_props = _build_props_clause("h", "head", triple.get("head_properties") or {}, params)
    if head_props:
        query += f" SET {', '.join(head_props)}"

    query += f" MERGE (t:{tail_type} {{name: $tail_name}})"

    tail_props = _build_props_clause("t", "tail", triple.get("tail_properties") or {}, params)
    if tail_props:
        query += f" SET {', '.join(tail_props)}"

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
