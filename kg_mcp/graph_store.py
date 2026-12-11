"""
Neo4j 连接管理与图操作

- 写入：参数化 MERGE（经 cypher.py 生成），事务批执行
- 查询：只读白名单校验（供 Agent 验证抽取结果）
"""

import logging
import re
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

        批内任一条失败时整批回滚，随后**降级为逐条重放**：失败被隔离到单条，
        其余合法条目照常入库并计数（避免 1 条坏三元组连坐整批 49 条）。

        Returns:
            (成功条数, 错误信息列表)
        """
        self._ensure_driver()
        errors: List[str] = []

        try:
            with self._driver.session() as session:
                tx = session.begin_transaction()
                try:
                    for q in queries:
                        try:
                            tx.run(q.query, **q.parameters)
                        except Exception as e:
                            errors.append(f"{q.query[:80]}...: {e}")
                    if errors:
                        # 事务内任一失败 -> 回滚整批，降级逐条重放隔离失败
                        tx.rollback()
                        return self._replay_individually(queries)
                    tx.commit()
                except Exception:
                    tx.rollback()
                    raise
        except Exception as e:
            # 连接/会话级失败：整批降级逐条（每条独立事务，可部分成功）
            return self._replay_individually(queries, prefix=f"批事务失败({e})，逐条重放: ")

        return len(queries), errors

    def _replay_individually(self, queries: List[CypherQuery],
                             prefix: str = "") -> Tuple[int, List[str]]:
        """逐条独立重放：失败隔离到单条，成功条目照常入库"""
        succeeded = 0
        errors: List[str] = []
        try:
            with self._driver.session() as session:
                for q in queries:
                    try:
                        session.run(q.query, **q.parameters)
                        succeeded += 1
                    except Exception as e:
                        errors.append(f"{prefix}{q.query[:80]}...: {e}")
        except Exception as e:
            errors.append(f"逐条重放失败: {e}")
        return succeeded, errors

    def write_triples_with_stats(self, queries: List[CypherQuery]) -> Tuple[Dict, List[str]]:
        """执行批量写入并返回 Neo4j 实际创建统计。

        批事务失败时降级为逐条重放（失败隔离到单条，stats 逐条累加）。
        """
        self._ensure_driver()
        errors: List[str] = []
        stats = {
            "nodes_created": 0,
            "relationships_created": 0,
            "properties_set": 0,
        }
        try:
            with self._driver.session() as session:
                tx = session.begin_transaction()
                try:
                    for q in queries:
                        result = tx.run(q.query, **q.parameters)
                        summary = result.consume()
                        counters = getattr(summary, "counters", None)
                        if counters:
                            stats["nodes_created"] += counters.nodes_created
                            stats["relationships_created"] += counters.relationships_created
                            stats["properties_set"] += counters.properties_set
                    tx.commit()
                except Exception as e:
                    tx.rollback()
                    return self._replay_individually_with_stats(queries)
        except Exception as e:
            return self._replay_individually_with_stats(queries)
        return stats, errors

    def _replay_individually_with_stats(self, queries: List[CypherQuery]) -> Tuple[Dict, List[str]]:
        """逐条独立重放并累计 counters 统计"""
        errors: List[str] = []
        stats = {
            "nodes_created": 0,
            "relationships_created": 0,
            "properties_set": 0,
        }
        try:
            with self._driver.session() as session:
                for q in queries:
                    try:
                        result = session.run(q.query, **q.parameters)
                        summary = result.consume()
                        counters = getattr(summary, "counters", None)
                        if counters:
                            stats["nodes_created"] += counters.nodes_created
                            stats["relationships_created"] += counters.relationships_created
                            stats["properties_set"] += counters.properties_set
                    except Exception as e:
                        errors.append(f"{q.query[:80]}...: {e}")
        except Exception as e:
            errors.append(f"逐条重放失败: {e}")
        return stats, errors

    # ---- 只读查询（白名单） ----

    _FORBIDDEN_KEYWORDS = (
        "CREATE", "MERGE", "DELETE", "DETACH", "SET", "REMOVE",
        "LOAD", "FOREACH", "DROP", "INDEX", "CONSTRAINT",
    )
    _ALLOWED_START = ("MATCH", "OPTIONAL", "WITH", "RETURN", "UNWIND", "SHOW")
    # 纯只读系统程序（允许 CALL 开头），其余 CALL / 匿名事务 / dbms 变更一律拒绝
    _ALLOWED_DB_CALLS = (
        "CALL DB.LABELS()",
        "CALL DB.LABELS",
        "CALL DB.RELATIONSHIPTYPES()",
        "CALL DB.RELATIONSHIPTYPES",
        "CALL DB.SCHEMA()",
        "CALL DB.SCHEMA",
        "CALL DB.INDEXES()",
        "CALL DB.INDEXES",
        "CALL DB.CONSTRAINTS()",
        "CALL DB.CONSTRAINTS",
    )
    # 查询中显式禁用 dbms 相关调用（如 dbms.kill / dbms.shutdown 等变更/危险操作）
    _FORBIDDEN_DBMS = ("DBMS.",)
    # 单次查询最大返回行数（即便调用方 limit 更高，也强制夹紧到此上限）
    _MAX_READ_LIMIT = 1000

    def query_readonly(self, cypher: str, limit: int = 100) -> Tuple[List[Dict], Optional[str]]:
        """
        执行只读 Cypher 查询。

        白名单策略：
        - 必须以 MATCH/OPTIONAL/WITH/RETURN/UNWIND/SHOW 开头，或为受允许的 CALL db.* 只读程序
          （Neo4j 5 已移除 db.schema/db.indexes/db.constraints，元数据查询走 SHOW *）
        - 命中禁止关键字（词边界匹配）即拒绝
        - 无论查询是否自带 LIMIT，都强制夹紧到单次查询上限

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

        upper = compact.upper()

        # 系统只读程序（CALL db.*）放行；其余含 CALL 的语句走通用白名单逻辑拒绝
        is_allowed_db_call = any(upper.startswith(pfx) for pfx in self._ALLOWED_DB_CALLS)
        if is_allowed_db_call:
            # dbms.* 变更/危险操作即使看似 db. 开头也拒绝
            if any(k in upper for k in self._FORBIDDEN_DBMS):
                return [], "CALL 中禁止使用 dbms 变更操作"
        elif upper.startswith("SHOW"):
            # SHOW INDEXES / SHOW CONSTRAINTS / SHOW PROCEDURES 等
            # （Neo4j 5 移除了 db.indexes/db.constraints/db.schema，改用 SHOW）
            pass  # SHOW 全部为目录/元数据查询，天然只读；走通用禁词检查
        else:
            first_word = re.match(r'[A-Za-z]+', upper)
            if not first_word or first_word.group(0) not in self._ALLOWED_START:
                return [], (
                    f"只读查询必须以 {', '.join(self._ALLOWED_START)} 开头，"
                    f"或使用受允许的只读系统调用（CALL db.labels() / CALL db.schema()）"
                )
            # 非 db.* 的普通查询，任何 CALL/写关键字都拒绝
            if re.search(r'\bCALL\b', upper):
                return [], "只读查询中禁止使用 CALL（仅允许调用内置只读系统程序）"

        for kw in self._FORBIDDEN_KEYWORDS:
            if re.search(r'\b' + kw + r'\b', upper):
                return [], f"只读查询中禁止使用 {kw}"

        # 强制安全上限：无论查询是否自带 LIMIT 都夹紧到单次上限
        effective = self._clamp_limit(compact, upper, limit)

        try:
            with self._driver.session() as session:
                result = session.run(effective)
                records = [dict(record) for record in result]
                # 截断超大记录（节点/边对象转字符串摘要）
                return [_summarize_record(r) for r in records], None
        except Exception as e:
            return [], f"查询执行失败: {e}"

    # standalone db.* 程序的 YIELD 列名（Neo4j 5 不接受 CALL 后 YIELD *，
    # 显式列名才合法；这些程序均只返回单列）
    _DB_CALL_YIELD_COLUMNS = {
        "DB.LABELS": "label",
        "DB.RELATIONSHIPTYPES": "relationshipType",
        "DB.INDEXES": "name",
        "DB.CONSTRAINTS": "name",
        "DB.SCHEMA": "statement",
    }

    def _clamp_limit(self, compact: str, upper: str, requested: int) -> str:
        """把查询中已有的 LIMIT 值夹紧到 min(请求值, _MAX_READ_LIMIT)；无 LIMIT 则追加。

        standalone CALL（如 CALL db.labels()）不能直接接 LIMIT，且 Neo4j 5
        不接受 CALL 后 YIELD *——按程序名包一层显式 YIELD <列> RETURN * 再夹紧。
        """
        cap = min(max(1, int(requested)), self._MAX_READ_LIMIT)
        m = re.search(r'\bLIMIT\s+(\d+)', compact, flags=re.IGNORECASE)
        if m:
            given = int(m.group(1))
            effective = min(given, cap)
            # 仅替换 LIMIT 后的数值（保留其余查询结构）
            pre, mid, post = compact[: m.start()], m.group(0), compact[m.end():]
            return pre + re.sub(r'\d+', str(effective), mid, count=1) + post
        if compact.upper().startswith("CALL") \
                and not re.search(r'\bYIELD\b', upper) \
                and not re.search(r'\bRETURN\b', upper):
            # standalone CALL：补显式 YIELD 列（程序名去括号匹配）
            proc = upper.split("(")[0].strip()  # e.g. "CALL DB.LABELS"
            proc_name = proc.replace("CALL", "").strip()
            column = None
            for key, col in self._DB_CALL_YIELD_COLUMNS.items():
                if proc_name.startswith(key):
                    column = col
                    break
            if column:
                return f"{compact} YIELD {column} RETURN * LIMIT {cap}"
            # 未知程序保守回退：不夹紧 LIMIT（白名单已保证只读程序）
            return compact
        if compact.upper().startswith("SHOW") \
                and not re.search(r'\bYIELD\b', upper) \
                and not re.search(r'\bRETURN\b', upper):
            # SHOW 命令不能直接接 LIMIT，但支持 YIELD *：包一层再夹紧
            return f"{compact} YIELD * RETURN * LIMIT {cap}"
        return f"{compact} LIMIT {cap}"

    # ---- 消歧合并 ----

    def merge_entity_nodes(self, source_id: str, target_id: str) -> Tuple[bool, str]:
        """
        把 source 实体节点合并进 target 实体节点（单事务，确定性）。

        - source 的全部关系（出入）按类型迁移到 target（MERGE 去重，属性继承）
        - source 的属性并入 target（target 已有键保留 target 值，非破坏）
        - 删除 source 节点

        Cypher 关系类型不能参数化，须先查出 source 参与的关系类型集，
        类型经 sanitize_identifier 清洗后内插；端点 id 一律 $param。

        Returns:
            (成功?, 统计或错误文本)
        """
        if self._driver is None:
            return False, "Neo4j 未配置。请先调用 configure_neo4j，" \
                          "或在 MCP Server 环境变量中设置 NEO4J_URI/NEO4J_USER/NEO4J_PASSWORD"
        if source_id == target_id:
            return False, "source 与 target 相同"

        try:
            with self._driver.session() as session:
                tx = session.begin_transaction()
                try:
                    # 0) 读两侧属性（非破坏合并用）与 source 参与的关系类型集
                    src_props: Dict = {}
                    tgt_props: Dict = {}
                    probe = tx.run(
                        "MATCH (n) WHERE n.entity_id IN [$sid, $tid] "
                        "RETURN n.entity_id AS eid, properties(n) AS p",
                        sid=source_id, tid=target_id,
                    )
                    for row in probe:
                        if row["eid"] == source_id:
                            src_props = dict(row["p"] or {})
                        elif row["eid"] == target_id:
                            tgt_props = dict(row["p"] or {})

                    rel_types = [
                        row["t"] for row in tx.run(
                            "MATCH (s {entity_id: $sid})-[r]-() "
                            "RETURN DISTINCT type(r) AS t",
                            sid=source_id,
                        )
                    ]

                    moved = 0
                    # 1) 按类型迁移关系（出边 + 入边；MERGE 保证 target 上
                    #    同类型同终点的边不重复；原边属性继承后删除）
                    for rel_type in rel_types:
                        safe = sanitize_identifier(rel_type)
                        if not safe:
                            continue
                        result = tx.run(
                            f"MATCH (s {{entity_id: $sid}})-[r:{safe}]->(o) "
                            f"MATCH (t {{entity_id: $tid}}) WHERE o <> t "
                            f"MERGE (t)-[r2:{safe}]->(o) SET r2 += properties(r) "
                            f"DELETE r",
                            sid=source_id, tid=target_id,
                        )
                        counters = result.consume().counters
                        moved += counters.relationships_created
                        result = tx.run(
                            f"MATCH (s {{entity_id: $sid}})<-[r:{safe}]-(o) "
                            f"MATCH (t {{entity_id: $tid}}) WHERE o <> t "
                            f"MERGE (o)-[r2:{safe}]->(t) SET r2 += properties(r) "
                            f"DELETE r",
                            sid=source_id, tid=target_id,
                        )
                        counters = result.consume().counters
                        moved += counters.relationships_created

                    # 2) 属性非破坏合并（target 缺失的键才写）+ 删 source
                    #    source.name 不进 missing（不覆盖 target 主名），收编进 aliases
                    missing = {k: v for k, v in src_props.items() if k not in tgt_props}
                    merge_aliases = []
                    src_name = src_props.get("name")
                    if src_name:
                        missing.pop("name", None)
                        existing = list(tgt_props.get("aliases") or [])
                        if src_name not in existing and src_name != tgt_props.get("name"):
                            merge_aliases = [src_name]
                    result = tx.run(
                        "MATCH (s {entity_id: $sid}), (t {entity_id: $tid}) "
                        "SET t += $missing "
                        "SET t.aliases = coalesce(t.aliases, []) + "
                        "[a IN $merge_aliases WHERE NOT a IN coalesce(t.aliases, [])] "
                        "DETACH DELETE s",
                        sid=source_id, tid=target_id,
                        missing=missing,
                        merge_aliases=merge_aliases,
                    )
                    summary = result.consume()
                    if summary.counters:
                        pass  # 删除统计不外显，moved 已含迁移计数
                    tx.commit()
                except Exception:
                    tx.rollback()
                    raise
        except Exception as e:
            return False, f"合并事务失败: {e}"
        return True, f"迁移关系 {moved} 条，合并属性 {len(missing)} 个"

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
