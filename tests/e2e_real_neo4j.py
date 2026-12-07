"""
真实 Neo4j 端到端验证：完整走 MCP 工具层（server.py 的工具函数），不 mock 任何组件。

模拟一个"Agent"（正常情况下是 LLM）做抽取循环，覆盖：
  1. configure_neo4j 连接
  2. validate_schema
  3. start_extraction（真实分块）
  4. submit_triples 循环（含 evidence、含相似名触发 suspect 回流）
  5. merge_entities / confirm_entities 裁决
  6. query_graph 验证图终态（节点数、边数、别名、合并后关系迁移）
  7. get_job_status
  8. 性能：每阶段计时 + 大文档（200 块）写入吞吐
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
os.environ.setdefault("MCP_DATA_DIR", "")  # 未用；数据目录走默认包目录

from kg_mcp import server

# ---- 真实 Neo4j 目标（仅从环境变量读取，不硬编码任何凭据）----
URI = os.environ.get("NEO4J_TEST_URI", "bolt://localhost:7687")
USER = os.environ.get("NEO4J_TEST_USER", "neo4j")
PASSWORD = os.environ.get("NEO4J_TEST_PASSWORD", "")

if not PASSWORD:
    print("SKIP: 未设置 NEO4J_TEST_URI/NEO4J_TEST_USER/NEO4J_TEST_PASSWORD，跳过真实 Neo4j e2e")
    sys.exit(0)

PASS = 0
FAIL = 0
FAILURES = []


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        FAILURES.append((name, detail))
        print(f"  [FAIL] {name}  {detail}")


def j(s):
    return json.loads(s)


timings = {}


def stage(label):
    class _T:
        def __enter__(self):
            self.t0 = time.perf_counter()
            return self

        def __exit__(self, *a):
            timings[label] = time.perf_counter() - self.t0
            print(f"  [TIME] {label}: {timings[label]*1000:.1f} ms")
    return _T()


print("=" * 64)
print("STEP 1: configure_neo4j (真实连接)")
print("=" * 64)
with stage("configure"):
    out = server.configure_neo4j(URI, USER, PASSWORD)
check("连接成功", "连接成功" in out, out)
print()

print("=" * 64)
print("STEP 2: validate_schema")
print("=" * 64)
SCHEMA = """
entities:
  - name: Person
    properties: [name, age]
  - name: Organization
    properties: [name, industry]
relationships:
  - {head: Person, relation: worksAt, tail: Organization}
  - {head: Person, relation: manages, tail: Person}
"""
out = server.validate_schema(SCHEMA)
check("schema 校验通过", "校验通过" in out, out)
print()

print("=" * 64)
print("STEP 3: 清库（确保可重复运行）+ start_extraction")
print("=" * 64)
# 直连清库（query_graph 白名单不允许 DELETE，属预期）
from neo4j import GraphDatabase  # noqa: E402 — 脚本式布局，连接配置就绪后再导入

wipe = GraphDatabase.driver(URI, auth=(USER, PASSWORD))
with wipe.session() as s:
    s.run("MATCH (n) DETACH DELETE n")
wipe.close()

_pad = ("本段为填充性背景说明，用于确保分段独立成立，不含可抽取的实体关系信息。"
        "补充细节：该事项在年度报告中亦有记载，与主营业务无直接关联，仅供上下文参考，"
        "相关风险提示与合规要求已另行披露，此处不再赘述，供审阅者参考。" * 3)
doc_chunks = [
    "张三于2020年加入智谱AI，担任首席技术官，年龄35岁。" + _pad,
    "李四是智谱AI公司的资深工程师，负责知识图谱项目。" + _pad,
    "王五管理着张三和李四，同时他也是智谱AI的联合创始人。" + _pad,
    "智谱AI公司发布了GLM-5模型，总部位于北京。" + _pad,
    "赵六在阿里巴巴集团担任产品经理。" + _pad,
    "阿里巴巴集团的总部位于杭州。" + _pad,
]
with stage("start_extraction"):
    out = server.start_extraction(
        document={"type": "text", "content": "\n".join(doc_chunks), "name": "org-report.txt"},
        schema=SCHEMA,
        chunk_size=500,
        chunk_overlap=0,  # 本段固定块数/去重计数断言依赖无重叠分块；overlap 语义由单元测试覆盖
    )
r = j(out)
check("返回 job_id", "job_id" in r, out[:200])
check("6 块", r.get("total_chunks") == 6, f"total_chunks={r.get('total_chunks')}")
check("第 0 块内容正确", "智谱AI" in r.get("chunk_text", ""), "")
check("known_entities 带 relevance", "relevance" in r["known_entities"][0] if r.get("known_entities") else True, "")
job_id = r["job_id"]
print()

print("=" * 64)
print("STEP 4: 抽取循环（模拟 Agent 产出三元组，提交全部 6 块）")
print("=" * 64)
# 模拟 LLM 的抽取输出——固定脚本，每块的三元组
AGENT_TRIPLES = {
    0: [{"head": "张三", "head_type": "Person", "head_properties": {"age": 35},
         "relation": "worksAt", "tail": "智谱AI", "tail_type": "Organization",
         "tail_properties": {"industry": "AI"},
         "evidence_quote": "张三于2020年加入智谱AI", "confidence": 0.98,
         "statement_type": "explicit"}],
    1: [{"head": "李四", "head_type": "Person", "relation": "worksAt",
         "tail": "智谱AI公司", "tail_type": "Organization",
         "evidence_quote": "李四是智谱AI公司的资深工程师", "confidence": 0.97,
         "statement_type": "explicit"}],
    2: [{"head": "王五", "head_type": "Person", "relation": "manages",
         "tail": "张三", "tail_type": "Person",
         "evidence_quote": "王五管理着张三", "confidence": 0.95,
         "statement_type": "explicit"},
        {"head": "王五", "head_type": "Person", "relation": "worksAt",
         "tail": "智谱AI", "tail_type": "Organization",
         "evidence_quote": "他也是智谱AI的联合创始人", "confidence": 0.9,
         "statement_type": "explicit"}],
    3: [],  # 空块（"智谱AI公司发布了GLM-5..." 无 Schema 内关系——测试空提交路径）
    4: [{"head": "赵六", "head_type": "Person", "relation": "worksAt",
         "tail": "阿里巴巴集团", "tail_type": "Organization",
         "evidence_quote": "赵六在阿里巴巴集团担任产品经理", "confidence": 0.96,
         "stateMENT_type": "explicit"}],
    5: [{"head": "赵六", "head_type": "Person", "relation": "worksAt",
         "tail": "阿里巴巴集团", "tail_type": "Organization",
         "evidence_quote": "这句话绝不出现在任何块里", "confidence": 0.5,
         "statement_type": "explicit"},  # 证据不属于当前块 → semantic_rejected
        {"head": "赵六", "head_type": "Person", "relation": "worksAt",
         "tail": "阿里巴巴集团", "tail_type": "Organization"}],  # 无证据跨块重复 → duplicate
}
suspect_seen = None
all_responses = {}
for idx in range(6):
    resp = j(server.submit_triples(job_id, idx, AGENT_TRIPLES.get(idx, [])))
    all_responses[idx] = resp
    cands = resp.get("disambiguation_candidates", [])
    if cands and suspect_seen is None:
        suspect_seen = cands[0]

r1 = all_responses[1]
check("块 1 触发 suspect 回流（智谱AI公司 vs 智谱AI）",
      len(r1.get("disambiguation_candidates", [])) == 1,
      str(r1.get("disambiguation_candidates")))
check("候选分数 >= 0.72",
      suspect_seen and suspect_seen["candidates"][0]["score"] >= 0.72,
      str(suspect_seen))
r3 = all_responses[3]
check("空块提交被接受", r3.get("accepted") == 0 and "chunks_remaining" in r3, str(r3)[:150])
r5 = all_responses[5]
check("跨块重复三元组被去重（duplicate_count >= 1）",
      r5.get("duplicate_count", 0) >= 1, str(r5.get("duplicate_count")))
check("证据不属当前块 → semantic_rejected",
      len(r5.get("semantic_rejected", [])) == 1,
      str(r5.get("semantic_rejected"))[:200])
print()

print("=" * 64)
print("STEP 5: 消歧裁决（merge + confirm）")
print("=" * 64)
suspect_id = suspect_seen["new_entity_id"]
target_id = suspect_seen["candidates"][0]["entity_id"]
with stage("merge_entities"):
    out = server.merge_entities(job_id, suspect_id, target_id)
rm = j(out)
check("merge 成功", rm.get("merged") is True, out[:300])
check("pending 清零", rm.get("pending_disambiguation") == 0, str(rm.get("pending_disambiguation")))
print()

print("=" * 64)
print("STEP 6: query_graph 验证图终态（真实 Neo4j）")
print("=" * 64)
with stage("query_graph 终态验证"):
    out = server.query_graph(
        "MATCH (p:Person)-[w:worksAt]->(o:Organization) "
        "RETURN p.name AS person, o.name AS org, w.evidence_quote AS ev, "
        "       w.confidence AS conf, w.job_id AS jid "
        "ORDER BY person", limit=50)
rr = j(out)
check("worksAt 边 = 4（张三/王五→智谱AI, 李四→合并后智谱AI, 赵六→阿里）",
      rr["count"] == 4, f"count={rr['count']} records={rr['records']}")
by_person = {rec["person"]: rec for rec in rr["records"]}
check("李四的边指向合并后的智谱AI", by_person.get("李四", {}).get("org") == "智谱AI",
      str(by_person.get("李四")))
check("边上带 evidence_quote", bool(by_person.get("张三", {}).get("ev")), str(by_person.get("张三")))
check("边上带 job_id 溯源", by_person.get("张三", {}).get("jid") == job_id, str(by_person.get("张三", {}).get("jid")))

out = server.query_graph("MATCH (p:Person) RETURN count(p) AS c")
check("Person 节点 = 4（张三/李四/王五/赵六）", j(out)["records"][0]["c"] == 4, out)

out = server.query_graph("MATCH (o:Organization) RETURN o.name AS n, o.industry AS ind, keys(o) AS ks ORDER BY n")
orgs = j(out)["records"]
check("Organization 节点 = 2（合并后只剩 智谱AI + 阿里巴巴集团）",
      len(orgs) == 2 and {o["n"] for o in orgs} == {"智谱AI", "阿里巴巴集团"}, str(orgs))
check("无残留 entity_id 属性冲突（每 org 有 entity_id）",
      all("entity_id" in o["ks"] for o in orgs), str(orgs))

out = server.query_graph("MATCH (a:Person)-[:manages]->(b:Person) RETURN a.name AS a, b.name AS b")
check("manages 边 = 1（王五→张三）", j(out)["count"] == 1, out)
print()

print("=" * 64)
print("STEP 7: get_job_status")
print("=" * 64)
out = server.get_job_status(job_id)
st = j(out)
check("任务 finished", st["state"] == "finished", out[:200])
check("new_triples = 5（赵六重复边 MERGE 幂等）", st["new_triples"] == 5, f"new_triples={st['new_triples']}")
check("entity_count = 6（4人+2组织，合并后）", st["entity_count"] == 6, f"entity_count={st['entity_count']}")
check("evidence_count = 5", st["evidence_count"] == 5, f"evidence_count={st['evidence_count']}")
print()

print("=" * 64)
print("STEP 8: 性能压测 —— 200 块 × 2 三元组/块（400 三元组，含 50% 跨块重复）")
print("=" * 64)
_perf_pad = ("该员工还参与了跨部门协作与内部培训，相关事项已在季度评审中备案记录，"
             "同时承担新人导师职责。" * 2)
perf_chunks = [
    f"员工{i}在公司{i%20}任职，负责项目{i}，年度绩效考核为良好，获得团队认可。" + _perf_pad
    for i in range(200)
]
with stage("start_extraction 200块"):
    out = server.start_extraction(
        document={"type": "text", "content": "\n".join(perf_chunks), "name": "perf.txt"},
        schema=SCHEMA, chunk_size=200, chunk_overlap=0)
pr = j(out)
perf_job = pr["job_id"]
check("200 块", pr["total_chunks"] == 200, str(pr.get("total_chunks")))

t0 = time.perf_counter()
per_submit = []
new_total = 0
for idx in range(200):
    ts = [
        {"head": f"员工{idx}", "head_type": "Person", "relation": "worksAt",
         "tail": f"公司{idx % 20}", "tail_type": "Organization"},
        {"head": f"员工{idx}", "head_type": "Person", "relation": "worksAt",
         "tail": f"公司{idx % 20}", "tail_type": "Organization"},  # 块内重复 → duplicate
    ]
    t1 = time.perf_counter()
    resp = j(server.submit_triples(perf_job, idx, ts))
    per_submit.append(time.perf_counter() - t1)
    new_total += resp.get("new_triples", 0)
loop_s = time.perf_counter() - t0
check("200 块循环完成", "chunks_remaining" in resp, str(resp)[:120])
check("新增三元组 = 200（跨块 MERGE 幂等：公司仅 20 个）",
      new_total == 200, f"new_total={new_total}")

per_submit_sorted = sorted(per_submit)
print(f"  [PERF] 200 次 submit_triples 总耗时: {loop_s:.2f}s (含 400 条校验+去重+200次落盘+真实 bolt 写)")
print(f"  [PERF] 单次 submit p50={per_submit_sorted[100]*1000:.1f}ms  "
      f"p95={per_submit_sorted[190]*1000:.1f}ms  max={per_submit_sorted[-1]*1000:.1f}ms")
print(f"  [PERF] 吞吐: {200/loop_s:.1f} chunks/s, {new_total/loop_s:.1f} new-triples/s")

out = server.query_graph("MATCH (n) RETURN count(n) AS nodes")
nodes = j(out)["records"][0]["nodes"]
out = server.query_graph("MATCH ()-[r]->() RETURN count(r) AS rels")
rels = j(out)["records"][0]["rels"]
print(f"  [PERF] 压测后图规模: {nodes} 节点 / {rels} 边")
check("压测图规模正确（业务图 6+压测 220 = 226 节点 / 5+200 = 205 边）",
      nodes == 226 and rels == 205, f"{nodes}/{rels}")

# 合并压测：合并两个有大量边的组织
with stage("merge_entity_nodes 压测"):
    out = server.merge_entities(perf_job, "organization:perf-x", "organization:perf-y")

# 用真实存在的两个公司实体测 merge（找出两个公司 entity_id）
out0 = j(server.query_graph("MATCH (o:Organization {name: '公司0'}) RETURN o.entity_id AS eid"))
out1 = j(server.query_graph("MATCH (o:Organization {name: '公司1'}) RETURN o.entity_id AS eid"))
two = [{"eid": out0["records"][0]["eid"], "n": "公司0"},
       {"eid": out1["records"][0]["eid"], "n": "公司1"}] if out0["records"] and out1["records"] else []
if len(two) == 2:
    with stage("merge_entity_nodes(公司0 → 公司1)"):
        out = server.merge_entities(perf_job, two[0]["eid"], two[1]["eid"])
    rm2 = j(out)
    check("压测 merge 成功", rm2.get("merged") is True, out[:200])
    out = server.query_graph("MATCH (o:Organization) RETURN count(o) AS c")
    check("merge 后组织数 19（业务 2 + 压测 20 - 1）", j(out)["records"][0]["c"] == 21, out)
    # 员工0 的边迁移到了 公司1
    out = server.query_graph(
        "MATCH (p:Person {name: '员工0'})-[:worksAt]->(o) RETURN o.name AS n")
    check("员工0 的边迁移到 公司1", j(out)["records"][0]["n"] == "公司1", out)
else:
    check("找到两个公司实体", False, str(two))
print()

print("=" * 64)
print("STEP 9: query_graph 白名单回归（真实服务器路径）")
print("=" * 64)
for bad in ("MATCH (n) DETACH DELETE n", "MATCH (n) SET n.x=1 RETURN n", "CALL dbms.listConfig()"):
    out = server.query_graph(bad)
    check(f"拒绝: {bad[:30]}", "失败" in out or "禁止" in out, out[:100])
out = server.query_graph("CALL db.labels()")
check("放行: CALL db.labels()", "失败" not in out, out[:150])
out = server.query_graph("SHOW INDEXES")
check("放行: SHOW INDEXES (Neo4j 5 元数据查询)", "失败" not in out, out[:150])
print()

print("=" * 64)
summary = f"""
{'='*64}
结果汇总
{'='*64}
  PASS: {PASS}   FAIL: {FAIL}
  失败明细: {FAILURES if FAILURES else '无'}

  各阶段耗时 (ms):
""" + "\n".join(f"    {k}: {v*1000:.1f}" for k, v in timings.items())
print(summary)
sys.exit(1 if FAIL else 0)
