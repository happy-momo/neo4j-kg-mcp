# 内置 Schema 模板（独立 YAML）

本目录是服务器内置 10 个本体模板的独立导出，方便不经 MCP 工具链直接查看或复用。
内容与 `get_schema_template` 返回完全一致（CI 守卫测试保证每个文件都通过本体校验）。

| 文件 | 适用场景 |
|------|----------|
| `人员组织关系.yaml` | 企业人事、组织架构分析 |
| `产品供应链.yaml` | 供应链上下游分析 |
| `学术论文引用.yaml` | 学术文献引用网络 |
| `医疗健康知识.yaml` | 疾病/症状/药物/治疗 |
| `电商零售.yaml` | 电商交易链路、用户行为 |
| `金融投资.yaml` | 股权穿透、投融资分析 |
| `网络安全威胁情报.yaml` | 攻击组织/恶意软件/漏洞/IOC |
| `生物分子通路.yaml` | 基因/蛋白/通路/药物靶点 |
| `软件系统架构.yaml` | 微服务治理、调用链 |
| `影视作品.yaml` | 影视文娱知识图谱 |

## 使用方式

**方式一（MCP 工具链，推荐）**：无需这些文件——直接在对话中调用
`list_schema_templates` / `get_schema_template`，或让 Agent 起草后用
`validate_schema` 迭代。

**方式二（直接引用文件内容）**：把 YAML 内容作为 `start_extraction` 的
`schema` 参数传入（客户端自行读文件）：

```python
schema_yaml = open("examples/schemas/电商零售.yaml", encoding="utf-8").read()
await session.call_tool("start_extraction", {
    "document": {"type": "path", "path": "ingest/orders.txt"},
    "schema": schema_yaml,
})
```

**自定义**：任何模板都可以作为起点——复制一份，增删实体/关系/属性后用
`validate_schema` 校验，错误清单会指出端点引用错漏。
