"""
Schema（元数据/本体）管理与校验

职责：
1. 解析并校验 YAML Schema（结构、关系端点约束、属性规范）
2. 内置模板管理
3. 三元组校验：检查 Agent 产出的三元组是否符合 Schema，**返回拒绝原因**
   （拒绝原因回流给 Agent 是本模块与原 extractor._filter_triples 的关键差异）
"""

import json
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import yaml


@dataclass
class Schema:
    """解析后的本体定义"""
    entities: Dict[str, List[str]]       # 实体类型 -> 属性列表
    relationships: Dict[str, Dict]       # 关系名 -> {head, tail}
    raw_yaml: str = ""
    property_types: Dict[str, Dict[str, str]] = field(default_factory=dict)

    @property
    def entity_names(self) -> List[str]:
        return list(self.entities.keys())

    @property
    def relation_names(self) -> List[str]:
        return list(self.relationships.keys())

    def to_constraints_text(self) -> str:
        """生成给 Agent 看的约束说明文本"""
        lines = []
        lines.append("允许的实体类型及其属性:")
        for name, props in self.entities.items():
            typed = []
            for prop in props:
                prop_type = self.property_types.get(name, {}).get(prop)
                typed.append(f"{prop}: {prop_type}" if prop_type else prop)
            lines.append(f"  - {name}: 属性 {typed}")
        lines.append("允许的关系类型及端点约束:")
        for rel, info in self.relationships.items():
            lines.append(f"  - {rel}: {info['head']} -> {info['tail']}")
        return "\n".join(lines)


class SchemaValidationError(Exception):
    """Schema 校验失败（携带结构化错误清单）"""

    def __init__(self, errors: List[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


# ==================== Schema 解析与校验 ====================

def parse_and_validate_schema(schema_yaml: str) -> Schema:
    """
    解析 YAML 并做完整校验。

    Args:
        schema_yaml: YAML 格式的本体定义字符串

    Returns:
        Schema 对象

    Raises:
        SchemaValidationError: 校验失败，errors 为人类可读的错误清单
            （供调用方 Agent 迭代修正）
    """
    errors: List[str] = []

    try:
        data = yaml.safe_load(schema_yaml)
    except yaml.YAMLError as e:
        raise SchemaValidationError([f"YAML 解析失败: {e}"])

    if not isinstance(data, dict):
        raise SchemaValidationError(["Schema 顶层必须是映射（dict），包含 entities 和 relationships"])

    # ---- entities 校验 ----
    entities: Dict[str, List[str]] = {}
    property_types: Dict[str, Dict[str, str]] = {}
    raw_entities = data.get("entities")
    if not isinstance(raw_entities, list) or not raw_entities:
        errors.append("缺少有效的 entities 列表（至少定义一个实体类型）")
        raw_entities = []

    for i, ent in enumerate(raw_entities):
        if not isinstance(ent, dict) or not ent.get("name"):
            errors.append(f"entities[{i}]: 缺少 name 字段")
            continue
        name = str(ent["name"]).strip()
        if not name:
            errors.append(f"entities[{i}]: name 不能为空")
            continue
        if name in entities:
            errors.append(f"实体类型 '{name}' 重复定义")
            continue
        props = ent.get("properties", [])
        if not isinstance(props, list):
            errors.append(f"实体 '{name}' 的 properties 必须是列表")
            props = []
        clean_props = []
        prop_types = {}
        for p in props:
            prop_name = p
            prop_type = None
            if isinstance(p, dict):
                prop_name = str(p.get("name", "")).strip()
                prop_type = str(p.get("type", "")).strip().lower()
                if prop_type and prop_type not in {"string", "number", "integer", "float", "boolean", "list"}:
                    errors.append(
                        f"实体 '{name}' 的属性 '{prop_name}' 类型不支持: {prop_type}"
                    )
                    continue
            elif not isinstance(p, str) or not p.strip():
                errors.append(f"实体 '{name}' 存在空的或非字符串的属性名")
                continue
            else:
                prop_name = p.strip()

            if not prop_name:
                errors.append(f"实体 '{name}' 存在空的或非字符串的属性名")
                continue
            if not re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', prop_name):
                errors.append(
                    f"实体 '{name}' 的属性 '{prop_name}' 不是合法标识符"
                    "（仅允许字母/数字/下划线，且不以数字开头）"
                )
                continue
            clean_props.append(prop_name)
            if prop_type:
                prop_types[prop_name] = prop_type
        entities[name] = clean_props
        if prop_types:
            property_types[name] = prop_types

    # ---- relationships 校验 ----
    relationships: Dict[str, Dict] = {}
    raw_rels = data.get("relationships")
    if not isinstance(raw_rels, list) or not raw_rels:
        errors.append("缺少有效的 relationships 列表（至少定义一个关系）")
        raw_rels = []

    for i, rel in enumerate(raw_rels):
        if not isinstance(rel, dict):
            errors.append(f"relationships[{i}]: 必须是包含 head/relation/tail 的映射")
            continue
        head = str(rel.get("head", "")).strip()
        tail = str(rel.get("tail", "")).strip()
        relation = str(rel.get("relation", "")).strip()

        if not (head and tail and relation):
            errors.append(
                f"relationships[{i}]: head/relation/tail 三个字段均必填"
                f"（当前: head={head!r}, relation={relation!r}, tail={tail!r}）"
            )
            continue

        if relation in relationships:
            errors.append(f"关系 '{relation}' 重复定义")
            continue
        if not re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', relation):
            errors.append(
                f"关系名 '{relation}' 不是合法标识符"
                "（仅允许字母/数字/下划线，且不以数字开头）"
            )
            continue
        if head not in entities:
            errors.append(
                f"关系 '{relation}' 的 head 类型 '{head}' 未在 entities 中定义"
                f"（可用实体类型: {sorted(entities.keys())}）"
            )
            continue
        if tail not in entities:
            errors.append(
                f"关系 '{relation}' 的 tail 类型 '{tail}' 未在 entities 中定义"
                f"（可用实体类型: {sorted(entities.keys())}）"
            )
            continue

        relationships[relation] = {"head": head, "tail": tail}

    if errors:
        raise SchemaValidationError(errors)

    return Schema(
        entities=entities,
        relationships=relationships,
        raw_yaml=schema_yaml,
        property_types=property_types,
    )


# ==================== 三元组校验（拒绝原因回流） ====================

@dataclass
class RejectedTriple:
    """被拒绝的三元组及原因"""
    triple: Dict
    reason: str


@dataclass
class TripleValidationResult:
    """三元组校验结果"""
    accepted: List[Dict] = field(default_factory=list)
    rejected: List[RejectedTriple] = field(default_factory=list)
    duplicate_count: int = 0

    @property
    def accepted_count(self) -> int:
        return len(self.accepted)


def validate_triples(triples: List[Dict], schema: Schema) -> TripleValidationResult:
    """
    校验 Agent 提交的三元组列表。

    每条三元组独立校验，非法者带原因拒绝（原因回流给 Agent 以便修正重交）。

    三元组字段: head, head_type, head_properties, relation, tail, tail_type, tail_properties
    """
    result = TripleValidationResult()
    seen = set()

    for raw in triples:
        # 归一化：宽容键名（camelCase -> snake_case 由 Agent 常见习惯决定）
        t = _normalize_triple(raw)

        if not isinstance(t, dict):
            result.rejected.append(RejectedTriple(raw, "三元组必须是映射（dict）"))
            continue

        head = str(t.get("head", "")).strip()
        tail = str(t.get("tail", "")).strip()
        head_type = str(t.get("head_type", "")).strip()
        tail_type = str(t.get("tail_type", "")).strip()
        relation = str(t.get("relation", "")).strip()

        if not head:
            result.rejected.append(RejectedTriple(t, "缺少 head（头实体名称）"))
            continue
        if not tail:
            result.rejected.append(RejectedTriple(t, "缺少 tail（尾实体名称）"))
            continue

        if head_type not in schema.entities:
            result.rejected.append(RejectedTriple(
                t, f"头实体类型 '{head_type}' 不在 Schema 中（允许: {schema.entity_names}）"))
            continue
        if tail_type not in schema.entities:
            result.rejected.append(RejectedTriple(
                t, f"尾实体类型 '{tail_type}' 不在 Schema 中（允许: {schema.entity_names}）"))
            continue
        if relation not in schema.relationships:
            result.rejected.append(RejectedTriple(
                t, f"关系 '{relation}' 不在 Schema 中（允许: {schema.relation_names}）"))
            continue

        # 关系端点约束
        constraint = schema.relationships[relation]
        if head_type != constraint["head"] or tail_type != constraint["tail"]:
            result.rejected.append(RejectedTriple(
                t, f"关系 '{relation}' 要求端点 {constraint['head']} -> {constraint['tail']}，"
                   f"实际为 {head_type} -> {tail_type}"))
            continue

        # 属性键必须可清洗为合法标识符（Cypher 注入防护，非法键在生成时会被丢弃，提前告知）
        head_props = t.get("head_properties") or {}
        tail_props = t.get("tail_properties") or {}
        if not isinstance(head_props, dict) or not isinstance(tail_props, dict):
            result.rejected.append(RejectedTriple(
                t, "head_properties/tail_properties 必须是映射（dict）"))
            continue

        bad_key = _find_bad_prop_key(head_props) or _find_bad_prop_key(tail_props)
        if bad_key:
            result.rejected.append(RejectedTriple(
                t, f"属性名 '{bad_key}' 非法（仅允许字母/数字/下划线，且不以数字开头）"))
            continue

        type_error = _validate_property_types(
            head_props, schema.property_types.get(head_type, {})
        ) or _validate_property_types(
            tail_props, schema.property_types.get(tail_type, {})
        )
        if type_error:
            result.rejected.append(RejectedTriple(t, type_error))
            continue

        normalized = {
            "head": head,
            "head_type": head_type,
            "head_properties": {str(k): v for k, v in head_props.items() if v is not None},
            "relation": relation,
            "tail": tail,
            "tail_type": tail_type,
            "tail_properties": {str(k): v for k, v in tail_props.items() if v is not None},
        }
        for optional_key in (
            "head_canonical_id", "tail_canonical_id",
            "head_mention_embedding", "tail_mention_embedding",
            "evidence_quote", "evidence_start", "evidence_end",
            "confidence", "statement_type",
        ):
            if optional_key in t and t[optional_key] is not None:
                normalized[optional_key] = t[optional_key]
        try:
            key = json.dumps(normalized, ensure_ascii=False, sort_keys=True, default=str)
        except Exception:
            key = repr(normalized)
        if key in seen:
            result.duplicate_count += 1
            continue
        seen.add(key)

        result.accepted.append(normalized)

    return result


def _normalize_triple(raw) -> dict | None:
    """宽容归一化：支持 camelCase 键（headType/headProperties 等）"""
    if not isinstance(raw, dict):
        return None
    key_map = {
        "headType": "head_type",
        "headProperties": "head_properties",
        "headProps": "head_properties",
        "tailType": "tail_type",
        "tailProperties": "tail_properties",
        "tailProps": "tail_properties",
    }
    out = dict(raw)
    for old, new in key_map.items():
        if old in out and new not in out:
            out[new] = out.pop(old)
    return out


def _find_bad_prop_key(props: Dict) -> Optional[str]:
    """找到第一个无法清洗为合法 Cypher 标识符的属性键"""
    for k in props.keys():
        safe = re.sub(r'[^\w]', '', str(k))
        if not safe or safe[0].isdigit():
            return str(k)
    return None


def _validate_property_types(props: Dict, property_types: Dict[str, str]) -> Optional[str]:
    """按 Schema 声明校验属性值类型；未声明类型时保持宽松兼容。"""
    for key, value in props.items():
        expected = property_types.get(str(key))
        if not expected or value is None:
            continue
        valid = True
        if expected == "string":
            valid = isinstance(value, str)
        elif expected in {"number", "float"}:
            valid = isinstance(value, (int, float)) and not isinstance(value, bool)
        elif expected == "integer":
            valid = isinstance(value, int) and not isinstance(value, bool)
        elif expected == "boolean":
            valid = isinstance(value, bool)
        elif expected == "list":
            valid = isinstance(value, list)
        if not valid:
            return f"属性 '{key}' 要求类型 {expected}，实际类型为 {type(value).__name__}"
    return None


# ==================== 内置模板 ====================

SCHEMA_TEMPLATES: Dict[str, Dict] = {
    "人员组织关系": {
        "description": "人员、组织、部门等实体，适合企业人事管理、组织架构分析",
        "yaml": """entities:
  - name: Person
    properties: [name, age, gender, position, email]
  - name: Organization
    properties: [name, industry, location, founded]
  - name: Department
    properties: [name, function]
  - name: Location
    properties: [name, country, city]
  - name: Project
    properties: [name, status, start_date, end_date]

relationships:
  - {head: Person, relation: worksAt, tail: Organization}
  - {head: Person, relation: belongsTo, tail: Department}
  - {head: Person, relation: livesIn, tail: Location}
  - {head: Person, relation: manages, tail: Person}
  - {head: Person, relation: worksOn, tail: Project}
  - {head: Department, relation: partOf, tail: Organization}
  - {head: Organization, relation: locatedIn, tail: Location}
  - {head: Organization, relation: partnersWith, tail: Organization}
""",
    },
    "产品供应链": {
        "description": "产品、供应商、制造商等实体，适合供应链分析",
        "yaml": """entities:
  - name: Product
    properties: [name, category, price, sku]
  - name: Supplier
    properties: [name, country, rating]
  - name: Manufacturer
    properties: [name, location, capacity]
  - name: Customer
    properties: [name, type, region]
  - name: Warehouse
    properties: [name, location, capacity]

relationships:
  - {head: Product, relation: suppliedBy, tail: Supplier}
  - {head: Product, relation: manufacturedBy, tail: Manufacturer}
  - {head: Customer, relation: purchases, tail: Product}
  - {head: Supplier, relation: deliversTo, tail: Manufacturer}
  - {head: Manufacturer, relation: storesAt, tail: Warehouse}
  - {head: Warehouse, relation: serves, tail: Customer}
""",
    },
    "学术论文引用": {
        "description": "论文、作者、期刊等实体，适合学术文献分析",
        "yaml": """entities:
  - name: Paper
    properties: [title, year, venue, doi]
  - name: Author
    properties: [name, affiliation, research_area]
  - name: Journal
    properties: [name, publisher, field]
  - name: Conference
    properties: [name, year, location]
  - name: Institution
    properties: [name, country, type]

relationships:
  - {head: Paper, relation: writtenBy, tail: Author}
  - {head: Paper, relation: publishedIn, tail: Journal}
  - {head: Paper, relation: presentedAt, tail: Conference}
  - {head: Paper, relation: cites, tail: Paper}
  - {head: Author, relation: affiliatedWith, tail: Institution}
  - {head: Author, relation: collaboratesWith, tail: Author}
""",
    },
    "医疗健康知识": {
        "description": "疾病、症状、药物等实体，适合医疗健康领域",
        "yaml": """entities:
  - name: Disease
    properties: [name, icd_code, category, severity]
  - name: Symptom
    properties: [name, severity, duration]
  - name: Drug
    properties: [name, generic_name, dosage_form]
  - name: Treatment
    properties: [name, type, duration]
  - name: Organ
    properties: [name, system, function]

relationships:
  - {head: Disease, relation: hasSymptom, tail: Symptom}
  - {head: Disease, relation: treatedBy, tail: Treatment}
  - {head: Drug, relation: treats, tail: Disease}
  - {head: Disease, relation: affects, tail: Organ}
  - {head: Treatment, relation: usesDrug, tail: Drug}
""",
    },
    "电商零售": {
        "description": "商品、订单、买家、卖家等实体，适合电商交易与用户行为分析",
        "yaml": """entities:
  - name: Product
    properties: [name, category, brand, price, sku]
  - name: Customer
    properties: [name, level, region, registered_at]
  - name: Seller
    properties: [name, rating, category]
  - name: Order
    properties: [order_id, status, total_amount, created_at]
  - name: Category
    properties: [name, parent_category]
  - name: Review
    properties: [content, rating, created_at]
  - name: Address
    properties: [province, city, district, detail]

relationships:
  - {head: Customer, relation: purchased, tail: Order}
  - {head: Order, relation: contains, tail: Product}
  - {head: Order, relation: shippedTo, tail: Address}
  - {head: Seller, relation: sells, tail: Product}
  - {head: Product, relation: belongsTo, tail: Category}
  - {head: Customer, relation: reviewed, tail: Product}
  - {head: Seller, relation: competesWith, tail: Seller}
""",
    },
    "金融投资": {
        "description": "公司、股东、投资、金融产品等实体，适合股权穿透与投融资分析",
        "yaml": """entities:
  - name: Company
    properties: [name, industry, registered_capital, founded_date]
  - name: Person
    properties: [name, role, nationality]
  - name: Fund
    properties: [name, fund_type, scale]
  - name: FinancialProduct
    properties: [name, product_type, risk_level, currency]
  - name: StockEvent
    properties: [event_type, round, amount, date]
  - name: Location
    properties: [name, country, region]

relationships:
  - {head: Person, relation: holdsSharesIn, tail: Company}
  - {head: Company, relation: subsidiaryOf, tail: Company}
  - {head: Person, relation: boardMemberOf, tail: Company}
  - {head: Fund, relation: investsIn, tail: Company}
  - {head: Fund, relation: investsInFund, tail: Fund}
  - {head: Company, relation: capitalInjectionInto, tail: Fund}
  - {head: StockEvent, relation: involvesCompany, tail: Company}
  - {head: Company, relation: issues, tail: FinancialProduct}
  - {head: Company, relation: locatedIn, tail: Location}
""",
    },
    "网络安全威胁情报": {
        "description": "攻击组织、恶意软件、漏洞、指标(IOC)等实体，适合威胁情报与攻击链分析",
        "yaml": """entities:
  - name: ThreatActor
    properties: [name, aliases, origin_country, motivation]
  - name: Malware
    properties: [name, family, platform, first_seen]
  - name: Vulnerability
    properties: [cve_id, cvss_score, severity, description]
  - name: Indicator
    properties: [value, type, confidence, first_seen]
  - name: AttackTechnique
    properties: [technique_id, name, tactic, description]
  - name: TargetOrganization
    properties: [name, industry, region]
  - name: Campaign
    properties: [name, time_range, description]

relationships:
  - {head: ThreatActor, relation: uses, tail: Malware}
  - {head: ThreatActor, relation: exploits, tail: Vulnerability}
  - {head: ThreatActor, relation: targets, tail: TargetOrganization}
  - {head: ThreatActor, relation: conducts, tail: Campaign}
  - {head: Malware, relation: leveragesVuln, tail: Vulnerability}
  - {head: Malware, relation: communicatesWith, tail: Indicator}
  - {head: Malware, relation: employs, tail: AttackTechnique}
  - {head: Campaign, relation: focusesOn, tail: TargetOrganization}
  - {head: Campaign, relation: deploys, tail: Malware}
""",
    },
    "生物分子通路": {
        "description": "基因、蛋白质、疾病、药物、通路等实体，适合生物医药文献挖掘",
        "yaml": """entities:
  - name: Gene
    properties: [name, gene_id, chromosome, function]
  - name: Protein
    properties: [name, uniprot_id, family]
  - name: Disease
    properties: [name, omim_id, category]
  - name: Drug
    properties: [name, drugbank_id, approval_status]
  - name: Pathway
    properties: [name, pathway_id, organism]
  - name: BiologicalProcess
    properties: [name, go_id]

relationships:
  - {head: Gene, relation: encodes, tail: Protein}
  - {head: Gene, relation: associatedWith, tail: Disease}
  - {head: Protein, relation: interactsWith, tail: Protein}
  - {head: Protein, relation: involvedIn, tail: Pathway}
  - {head: Pathway, relation: participatesIn, tail: BiologicalProcess}
  - {head: Drug, relation: targets, tail: Protein}
  - {head: Drug, relation: treats, tail: Disease}
""",
    },
    "软件系统架构": {
        "description": "服务、组件、接口、依赖等实体，适合微服务架构治理与调用链分析",
        "yaml": """entities:
  - name: Service
    properties: [name, language, team, repo_url]
  - name: APIEndpoint
    properties: [path, method, version]
  - name: Middleware
    properties: [name, type, version]
  - name: DataStore
    properties: [name, engine, instance]
  - name: DeploymentEnvironment
    properties: [name, region, cluster]

relationships:
  - {head: Service, relation: calls, tail: Service}
  - {head: Service, relation: exposes, tail: APIEndpoint}
  - {head: Service, relation: uses, tail: Middleware}
  - {head: Service, relation: storesIn, tail: DataStore}
  - {head: Service, relation: deployedTo, tail: DeploymentEnvironment}
  - {head: Middleware, relation: hostedIn, tail: DeploymentEnvironment}
  - {head: DataStore, relation: persistedIn, tail: DeploymentEnvironment}
""",
    },
    "影视作品": {
        "description": "影视作品、人物、公司、奖项等实体，适合影视文娱领域知识图谱",
        "yaml": """entities:
  - name: Work
    properties: [name, release_year, genre, country]
  - name: Person
    properties: [name, gender, birth_year, nationality]
  - name: Company
    properties: [name, country, founded_year]
  - name: Award
    properties: [name, edition, year]
  - name: Character
    properties: [name, archetype]

relationships:
  - {head: Person, relation: directed, tail: Work}
  - {head: Person, relation: actedIn, tail: Work}
  - {head: Person, relation: wrote, tail: Work}
  - {head: Person, relation: produced, tail: Work}
  - {head: Company, relation: financed, tail: Work}
  - {head: Company, relation: distributed, tail: Work}
  - {head: Work, relation: wonAward, tail: Award}
  - {head: Person, relation: received, tail: Award}
  - {head: Character, relation: appearsIn, tail: Work}
  - {head: Person, relation: voiced, tail: Character}
""",
    },
}


def get_template_yaml(template_name: str) -> Optional[str]:
    """获取内置模板的 YAML；不存在返回 None"""
    tpl = SCHEMA_TEMPLATES.get(template_name)
    return tpl["yaml"] if tpl else None
