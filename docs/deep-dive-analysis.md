# neo4j-kg-mcp 深入分析（探针验证版）

> 日期：2026-12-06  ·  针对此前报告中的 P0/P1 改进点，逐条用可复现探针验证
> 结论已据此收敛：**部分问题比初判更严重（任意文件读取），部分验证不成立（卫生学不严重），大部分成立。**

---

## 一、已验证的高危问题（按严重度排序）

### 1. 【已验证·比初判更严重】HTTP 未认证 → 任意文件读取 + 连接劫持

**触发面**：`python -m kg_mcp.server --http --host 0.0.0.0 --port 8765`（README 主打 WorkBuddy/Dify/n8n 就是这样暴露的）。

**证据**：
- `configure_neo4j(uri,user,password)` **无任何来源校验/令牌**（探针 D1），MCP 调用的参数直接来自远端客户端。攻击者可把连接重指到自己的 Neo4j。
- `_validate_path` 只校验"扩展名是否支持 + 文件是否存在"，**不限制路径位置**（探针 E3）：
  ```
  E3 found: C:\Users\96299\requirements.txt | validate: 通过（任意路径可读）
     load_and_chunk err: None
  ```
  → 攻击者向 HTTP 端口提交 `{"type":"path","path":"C:/Users/xxx/.ssh/id_rsa.pdf"}` 之类，可诱使服务端读取**用户机器上任何受支持格式（.txt/.pdf/.docx/.xlsx）的文件**，抽取内容回传进攻击者的图。

**严重度**：未认证的数据泄露。即使只读（`,` 都在服务端执行），也足以让攻击者悄悄探知主机文件内容。

**修复方向**（至少两项）：
1. HTTP 传输加鉴权：MCP HTTP 请求头要求 `Authorization: Bearer <token>`（FastMCP / StreamableHTTP 支持注入）。
2. `start_extraction` 的 path 输入做**路径白名单/沙箱**：只允许读取作业目录或用户明确指定的资料根目录，绝对路径解析后必须落入白名单；或者干脆剥离"服务端读任意本地路径"能力，仅允许"内联文本 + 预先上传"。

---

### 2. 【已验证】LIMIT 护栏可被绕过 —— 超大扫描无上限

**证据**（探针 A1）：
```python
gs.query_readonly('MATCH (n) RETURN n LIMIT 999999999')
print('A1 自带大LIMIT原样放行:', 'LIMIT 999999999' in captured['query'])
# True
```
当前只在"查询里**没有** LIMIT 关键字"时追加安全上限（`graph_store.py:153`）。写上 `LIMIT 999999999` 就绕过，可对全图做无界扫描（内存/CPU 耗尽或把整个库拖出来）。

**修复方向**：无论查询是否自带 LIMIT，都解析/夹紧到 `min(limit, MAX_READ_LIMIT)`；或用正则把现有 `LIMIT <int>` 覆盖为上限值。

---

### 3. 【已验证】只读系统查询被一刀切误杀

**证据**（探针 A2）：
```
A2 CALL db.labels() 只读却被拒: 只读查询必须以 MATCH, OPTIONAL, WITH, RETURN, UNWIND 开头...
```
`CALL db.labels()` / `CALL db.schema()` 等是**纯只读系统函数**，但白名单把 `CALL` 整个禁掉。Agent 想了解图结构/标签分布时无路可走，只能自己拼 MATCH。

**修复方向**：对 `CALL db.*`（db.labels / db.labels() / db.schema / db.indexes / db.constraints）单独放行（同样限只读），其余 `CALL` 仍禁。

---

### 4. 【已验证】块内重复三元组被重复计数（total_triples 虚高）

**证据**（探针 B1）：
```
B1 两条相同三元组 accepted: 2 (MERGE写入只会建1条边，计数虚高)
```
`validate_triples` 不做块内/跨块去重。两条相同 `(head,rel,tail)` 在同一块提交会被计数两次，但 Neo4j MERGE 只落 1 条边 → **get_job_status 的 total_triples 与真实入库数不符**。

**修复方向**：
- 校验阶段对块内三元组做（规范化后）去重，返回"块内去重被合并"的提示。
- 或统计写入时按"实际新建边数"统计（Neo4j `stats.contains_updates` / `counters.relationships_created`），而非按提交条数。

---

### 5. 【已验证】属性值被强制字符串化（`str()`），数字属性全成文本

**证据**（探针 C1）：
```
C1 age=30 参数化后: '30' (数字入Neo4j变成字符串)
```
`cypher.sanitize_value` 把所有值 `str()` 化后才 `$param` 传递。导致 Neo4j 里 `age`、`price`、`founded` 全是字符串，`SUM/sort/numeric range` 全部失效。图谱只能做文本标签堆，无法支撑数值分析。

**修复方向**：
- Schema 属性声明增加 `type: string | number | boolean | list`。
- 写库时按类型转换；或保持原值的 Python 类型，仅对字符串做 sanitize（但需防注入——值本身参数化传递，不做 `str()` 其实天然安全）。

---

### 6. 【已验证】每块全量重发 instructions + 每块重解析 schema（token 线性浪费）

**证据**（探针 F1）：
```
F1 单块 instructions 长度(字符): 463 -> 5000块任务重复发送约 2,315,000 字符
```
每个 chunk 都通过 `_next_chunk_payload → _build_extraction_instructions` 重发整套指令（含全部 schema 约束）；`submit_triples` 每次重新 `parse_and_validate_schema(job.schema_yaml)`。块数一多，token 浪费随块数线性增长。

**修复方向**：
- instructions 只在 schema 变更是才重发（块返回只带"变更提示"）；或把解析后的 Schema 对象随 job 缓存。
- `parse_and_validate_schema` 对同一 job 的 schema_yaml 做进程内缓存（LRU）。

---

## 二、初判待修正 / 验证后维度变化

| 原报告点 | 探针结果 | 修正 |
|---|---|---|
| 无实体消歧/合并 | 成立但无法用纯本地探针量化 | 保持大问题：MERGE 凭 {name} 精确匹配，跨块共指、"智谱AI/智谱AI公司"会重复建节点 |
| 校验只查结构不查语义 | 成立（B1 是证据） | 叠加在 #4 上 |
| 工具 I/O 是 str + 宽松 dict | 成立（MCP 契约层面） | FastMCP 支持 pydantic/TypedDict，可给 Agent 真正的 JSON Schema 约束 |
| 属性无类型声明 | 成立（C1 是证据） | 叠加在 #5 上 |
| 无 source 溯源/回溯 | 成立 | 线上可实测：写入不带 job/chunk 元数据，误抽难回滚 |
| 无任务列表工具 | 成立 | `list_jobs()` 已实现但未暴露成工具 |
| job.json 全量反序列化 | 成立 | 大文档每次 submit 全量 load chunk_texts |
| 无 chunk overlap | 成立 | 相邻块边界句子被硬切，无共享上下文 |
| 实体消歧 P0 | — | 对图谱**质量**最致命，但工程投入最大 |

---

## 三、仍成立但需要工程量评估的（按 ROI 排序）

1. **实体消歧/共指**（质量核心，短期做"已见实体回传"低成本版）
2. **属性类型 + 非字符串入库**（让图谱可算，中成本）
3. **结构化工具 I/O**（Agent 出错率与解析可靠性，中成本）
4. **source 溯源 + 按 job 回滚**（可解释性与可修复，中成本）
5. **UNWIND 向量化写入**（大文档吞吐，中高成本，先量测）

---

## 四、下一步建议

**短期（半日可做）**：
- HTTP 鉴权 token + `start_extraction` 路径白名单（阻断任意文件读取）
- LIMIT 夹紧 + `db.*` 只读系统调用放行

**中期（1-2 天）**：
- 属性类型声明 + 类型化写入
- 块内去重计数
- 结构化工具 I/O
- instructions 缓存 / schema 解析缓存

**长期（质量核心）**：
- 实体消歧/共指（已见实体回传 + merge 工具）
- source 溯源 + 按 job 回滚
- UNWIND 向量化写入