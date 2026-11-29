"""
Neo4j 连接管理与图操作

- 写入：参数化 MERGE（经 cypher.py 生成），事务批执行
- 查询：只读白名单校验（供 Agent 验证抽取结果）
"""

import logging
import re
import time
from typing import Dict, List, Optional, Tuple

from neo4j import GraphDatabase

from kg_mcp.cypher import CypherQuery, sanitize_identifier
from kg_mcp.settings import Neo4jTarget

logger = logging.getLogger(__name__)


class GraphStore:
    """Neo4j 连接管理器（按目标缓存 driver）"""

    def __init__(self):
        self._target: Optional[Neo4jTarget] = None
        self._driver = None

    # ---- 连接管理 ----

    def configure(self, target: Neo4jTarget) -> Tuple[bool, str]:
        """配置并测试连接"""
        try:
            driver = GraphDatabase.driver(
                target.uri,
                auth=(target.user, target.password),
                max_connection_pool_size=10,
                connection_acquisition_timeout=10,
            )
            driver.verify_connectivity()
        except Exception as e:
            # 测试失败：不保留半连接状态
            self._driver = None
            self._target = None
            return False, f"Neo4j 连接失败: {e}"

        # 替换旧连接
        self.close()
        self._driver = driver
        self._target = target
        logger.info("Neo4j 已连接: %s", target.uri)
        return True, f"连接成功 ({target.uri})"

    def is_configured(self) -> bool:
        return self._driver is not None

    def get_target(self) -> Optional[Neo4jTarget]:
        return self._target

    def _ensure_driver(self):
        if self._driver is None:
            raise RuntimeError(
                "Neo4j 未配置。请先调用 configure_neo4j，"
                "或在 MCP Server 环境变量中设置 NEO4J_URI/NEO4J_USER/NEO4J_PASSWORD"
            )

    def close(self):
        if self._driver:
            try:
                self._driver.close()
            except Exception:
                pass
        self._driver = None

    # ---- 写入 ----

    def write_triples(self, queries: List[CypherQuery]) -> Tuple[int, List[str]]:
        """
        在单个事务中执行一批参数化 MERGE 查询。

        Returns:
            (成功条数, 错误信息列表)
        """
        self._ensure_driver()
        errors: List[str] = []
        succeeded = 0

        try:
            with self._driver.session() as session:
                tx = session.begin_transaction()
                try:
                    for q in queries:
                        try:
                            tx.run(q.query, **q.parameters)
                            succeeded += 1
                        except Exception as e:
                            errors.append(f"{q.query[:80]}...: {e}")
                    if errors:
                        # 事务内任一失败 -> 回滚整批，保证一致性
                        tx.rollback()
                        return 0, errors
                    tx.commit()
                except Exception:
                    tx.rollback()
                    raise
        except Exception as e:
            return 0, [f"事务执行失败: {e}"]

        return succeeded, errors

    # ---- 只读查询（白名单） ----

    _FORBIDDEN_KEYWORDS = (
        "CREATE", "MERGE", "DELETE", "DETACH", "SET", "REMOVE",
        "CALL", "LOAD", "FOREACH", "DROP", "INDEX", "CONSTRAINT",
    )
    _ALLOWED_START = ("MATCH", "OPTIONAL", "WITH", "RETURN", "UNWIND")

    def query_readonly(self, cypher: str, limit: int = 100) -> Tuple[List[Dict], Optional[str]]:
        """
        执行只读 Cypher 查询。

        白名单策略：
        - 必须以 MATCH/OPTIONAL/WITH/RETURN/UNWIND 开头（剥离注释后）
        - 命中禁止关键字（词边界匹配）即拒绝

        Returns:
            (记录列表, 错误信息)
        """
        self._ensure_driver()

        # 剥离 // 行注释和 /* */ 块注释后再校验，避免注释里的单词误判
        stripped = re.sub(r'//[^\n]*', '', cypher)
        stripped = re.sub(r'/\*.*?\*/', '', stripped, flags=re.S)
        compact = stripped.strip()

        if not compact:
            return [], "查询语句为空"

        first_word = re.match(r'[A-Za-z]+', compact)
        if not first_word or first_word.group(0).upper() not in self._ALLOWED_START:
            return [], (
                f"只读查询必须以 {', '.join(self._ALLOWED_START)} 开头，"
                f"禁止使用 {'/'.join(self._FORBIDDEN_KEYWORDS)}"
            )

        upper = compact.upper()
        for kw in self._FORBIDDEN_KEYWORDS:
            if re.search(r'\b' + kw + r'\b', upper):
                return [], f"只读查询中禁止使用 {kw}"

        # 强制安全上限：查询本身没写 LIMIT 时自动追加
        effective = cypher
        if not re.search(r'\bLIMIT\b', upper):
            effective = f"{cypher} LIMIT {int(limit)}"

        try:
            with self._driver.session() as session:
                result = session.run(effective)
                records = [dict(record) for record in result]
                # 截断超大记录（节点/边对象转字符串摘要）
                return [_summarize_record(r) for r in records], None
        except Exception as e:
            return [], f"查询执行失败: {e}"

    # ---- 统计 ----

    def get_statistics(self) -> Dict:
        """图谱统计（节点/关系按类型计数）"""
        self._ensure_driver()
        try:
            with self._driver.session() as session:
                nodes = {
                    r["label"]: r["count"]
                    for r in session.run(
                        "MATCH (n) RETURN labels(n)[0] AS label, count(*) AS count "
                        "ORDER BY count DESC"
                    )
                }
                rels = {
                    r["type"]: r["count"]
                    for r in session.run(
                        "MATCH ()-[r]->() RETURN type(r) AS type, count(*) AS count "
                        "ORDER BY count DESC"
                    )
                }
                return {
                    "nodes": nodes,
                    "relationships": rels,
                    "total_nodes": sum(nodes.values()),
                    "total_relationships": sum(rels.values()),
                }
        except Exception as e:
            return {"error": str(e)}


def _summarize_record(record: Dict) -> Dict:
    """把 Neo4j 节点/边对象转为可读摘要，避免返回原始对象"""
    out = {}
    for k, v in record.items():
        if hasattr(v, "labels"):  # Node
            props = dict(v)
            out[k] = {"_node": sorted(v.labels), **{pk: props[pk] for pk in list(props)[:8]}}
        elif hasattr(v, "type"):  # Relationship
            props = dict(v)
            out[k] = {"_rel": v.type, **{pk: props[pk] for pk in list(props)[:8]}}
        else:
            out[k] = v
    return out


# 全局单例（MCP Server 生命周期内复用）
graph_store = GraphStore()
