"""最小 MCP stdio 客户端示例：以宿主 Agent 的身份走完一次抽取循环。

演示完整链路：initialize → list_tools → configure_neo4j → start_extraction
→ （读块 → 产三元组 → submit_triples）循环 → 消歧裁决 → query_graph 验证。

本示例的"抽取"是硬编码规则（关键词匹配），仅用于演示协议流程；
真实使用中这一步由你的 Agent LLM 完成——服务器本身零 LLM 依赖。

运行前置：
  1. 本地 Neo4j 5.x（docker run -d -p 7687:7687 -e NEO4J_AUTH=neo4j/test-password neo4j:5）
  2. 在仓库根目录安装依赖：pip install -r requirements.txt
  3. export NEO4J_PASSWORD=test-password
  4. python examples/mcp_client.py [文档路径]

文档路径缺省使用 examples/sample_document.txt（内置三国演义开篇选段）。
"""
import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DOC = Path(__file__).resolve().parent / "sample_document.txt"

SCHEMA = """
entities:
  - name: Person
    properties: [name, title]
  - name: Organization
    properties: [name, industry]
  - name: Location
    properties: [name]
  - name: Product
    properties: [name]

relationships:
  - {head: Person, relation: worksAt, tail: Organization}
  - {head: Person, relation: bornIn, tail: Location}
  - {head: Person, relation: swearsBrotherhoodWith, tail: Person}
  - {head: Organization, relation: owns, tail: Product}
"""


async def extract_chunk(chunk_text: str) -> list:
    """宿主 Agent 的抽取逻辑占位：这里用关键词规则模拟 LLM 抽取。

    真实场景替换为：把 chunk_text + schema 约束发给你的 LLM，
    解析其输出的三元组列表后返回。
    """
    triples = []
    if "刘备" in chunk_text and "卢植" in chunk_text:
        triples.append({"head": "刘备", "head_type": "Person",
                        "head_properties": {"name": "刘备"},
                        "relation": "bornIn", "tail": "涿县",
                        "tail_type": "Location", "tail_properties": {"name": "涿县"}})
    if "刘备" in chunk_text and "张飞" in chunk_text:
        triples.append({"head": "刘备", "head_type": "Person",
                        "head_properties": {"name": "刘备"},
                        "relation": "swearsBrotherhoodWith", "tail": "张飞",
                        "tail_type": "Person", "tail_properties": {"name": "张飞"}})
    if "腾讯" in chunk_text:
        triples.append({"head": "腾讯控股有限公司", "head_type": "Organization",
                        "head_properties": {"name": "腾讯控股有限公司", "industry": "互联网"},
                        "relation": "owns", "tail": "微信",
                        "tail_type": "Product", "tail_properties": {"name": "微信"}})
    return triples


async def main() -> None:
    doc_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DOC
    password = os.environ.get("NEO4J_PASSWORD")
    if not password:
        sys.exit("请先 export NEO4J_PASSWORD=<你的 Neo4j 密码>")

    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "kg_mcp.server"],
        cwd=str(REPO_ROOT),
    )
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            print(f"已连接: {init.serverInfo.name} (MCP {init.protocolVersion})")

            async def call(tool: str, **args):
                resp = await session.call_tool(tool, args)
                text = resp.content[0].text
                try:
                    return json.loads(text)
                except json.JSONDecodeError:
                    return text   # configure_neo4j 等工具返回纯文本

            # 1. 配置 Neo4j 连接（也可用环境变量 NEO4J_URI/USER/PASSWORD 免去此步）
            print(await call("configure_neo4j",
                             uri=os.environ.get("NEO4J_URI", "bolt://localhost:7687"),
                       user="neo4j", password=password))

            # 2. 启动抽取：返回 job_id 与第 0 块
            r0 = await call("start_extraction", document={
                "type": "path", "path": str(doc_path), "name": doc_path.name,
            }, schema=SCHEMA, chunk_size=1200, chunk_overlap=150)
            job_id = r0["job_id"]
            print(f"任务 {job_id} 共 {r0['total_chunks']} 块")

            # 3. 主循环：读块 → 抽取 → 提交，直到没有下一块
            suspects = []   # 块响应回流的可疑重复实体（消歧候选）
            cursor = {"chunk_index": 0, "chunk_text": r0["chunk_text"]}
            while cursor is not None:
                ci = cursor["chunk_index"]
                triples = await extract_chunk(cursor["chunk_text"])
                r = await call("submit_triples", job_id=job_id, chunk_index=ci,
                         triples=triples)
                suspects.extend(r.get("disambiguation_candidates", []))
                print(f"块 {ci}: 接受 {r['accepted']}, "
                      f"拒绝 {len(r['rejected'])}"
                      + (f", 拒因: {[x['reason'] for x in r['rejected']]}" if r["rejected"] else ""))
                cursor = r.get("next_chunk")

            # 4. 处理消歧候选（如有）：真实场景由 LLM/用户裁决是否同一实体；
            #    这里演示"取最高分候选直接 merge"的裁决路径
            for cand in suspects:
                if not cand.get("candidates"):
                    continue
                target = cand["candidates"][0]["entity_id"]
                print(await call("merge_entities", job_id=job_id,
                           source_entity_id=cand["new_entity_id"],
                           target_entity_id=target))

            # 5. 在 Neo4j 中验证结果
            result = await call("query_graph",
                                cypher="MATCH (n) RETURN labels(n)[0] AS label, n.name AS name")
            rows = result.get("records", []) if isinstance(result, dict) else []
            print(f"\n图中共 {result.get('count', len(rows))} 个节点:")
            for row in rows:
                print(f"  {row.get('label')}: {row.get('name')}")


if __name__ == "__main__":
    asyncio.run(main())
