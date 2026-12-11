"""
实体名称相似度（确定性算法，零语义判断）

两个通道，均为纯数学计算、不依赖任何模型：
- 字符串通道：归一化后的编辑相似度（difflib + 真子串包含补偿）
- embedding 通道：宿主 Agent 产出的 mention 向量与 registry 存量向量的余弦相似度

服务器的职责边界：只回答"这两个名字在字面/向量空间层面像不像"，
是否同一实体由宿主 Agent 裁决（通过 canonical_id / merge_entities 通道回流）。
"""

import math
import re
from difflib import SequenceMatcher
from typing import Dict, List


def _normalize(name: str) -> str:
    """与 resolve_entity 同口径的归一化：去所有空白 + lower"""
    return re.sub(r"\s+", "", str(name)).lower()


def similar(a: str, b: str) -> float:
    """归一化后的字符串相似度 ∈ [0.0, 1.0]；空串对非空串为 0"""
    na, nb = _normalize(a), _normalize(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    # 真实子串包含（"智谱" ⊂ "智谱华章科技"）时 SequenceMatcher ratio 偏低，
    # 用包含度补偿：containment × 0.9 作为底分（仅限真包含，长度比不足以定性）
    ratio = SequenceMatcher(None, na, nb).ratio()
    if na in nb or nb in na:
        containment = min(len(na), len(nb)) / max(len(na), len(nb))
        return max(ratio, containment * 0.9)
    return ratio


def find_candidates(mention: str, registry: Dict[str, Dict], entity_type: str,
                    threshold: float = 0.72, top_k: int = 3) -> List[Dict]:
    """
    在 registry 中找与 mention 相似的同类型实体候选。

    归一化后与 name 或任一 alias 完全相等的条目被排除（那属于精确匹配，
    由 resolve_entity 直接命中，不该出现在候选里）。

    子串别名旁路：mention 与实体名/别名存在真子串包含关系（任一方向）时
    视为别名型疑似重复，无论包含度高低一律进候选（score=containment）。
    理由：编辑相似度对短别名 vs 长全称（腾讯 vs 腾讯控股有限公司，
    containment 0.25）系统性偏低，但这类对恰是最高频的真实别名；
    误回流可被 Agent confirm_entities 一次性裁决，漏报则静默产生重复节点。

    Returns:
        [{"entity_id": ..., "name": ..., "score": ...}] 按分数降序，最多 top_k 条
    """
    normalized = _normalize(mention)
    if not normalized:
        return []

    scored: List[Dict] = []
    for entity_id, entry in registry.items():
        if entry.get("type") != entity_type:
            continue
        names = [entry.get("name", "")] + list(entry.get("aliases", []))
        if any(_normalize(n) == normalized for n in names if n):
            continue  # 精确相等 → 不是候选
        best = max((similar(mention, n) for n in names if n), default=0.0)
        # 子串别名旁路：真包含（任一方向）且非精确相等 → 直接达标
        if best < threshold and any(
                n and _normalize(n) and (normalized in _normalize(n)
                                         or _normalize(n) in normalized)
                for n in names if n):
            best = threshold
        if best >= threshold:
            scored.append({
                "entity_id": entity_id,
                "name": entry.get("name", ""),
                "score": round(best, 3),
            })

    scored.sort(key=lambda c: c["score"], reverse=True)
    return scored[:top_k]


def cosine_similarity(a: List[float], b: List[float]) -> float:
    """向量余弦相似度 ∈ [0.0, 1.0]（负值截为 0）。

    维度不符/空向量/零向量 → 0.0（宁漏勿误——embedding 是字符串通道的补充，
    不可比时按"无信号"处理，绝不产生误合并）。
    """
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return max(0.0, dot / (na * nb))


def find_embedding_candidates(mention: str, mention_embedding: List[float],
                              registry: Dict[str, Dict],
                              entity_type: str, threshold: float = 0.80,
                              top_k: int = 3,
                              model_tag: str | None = None) -> List[Dict]:
    """
    embedding 通道候选：mention 向量 vs registry 中带 _embedding 的同类型实体。

    与 find_candidates 同构：name/alias 归一化后与 mention 精确相等的条目排除
    （精确命中属 resolve_entity 字符串通道职责，不该出现在候选里）；
    无 _embedding 的条目跳过；model_tag 空间隔离——存量实体带 tag 且与当前
    tag 不同则不可比（宁漏勿误），双方均无 tag 时保持可比（向后兼容）。

    Returns:
        [{"entity_id": ..., "name": ..., "score": ...}] 按分数降序，最多 top_k 条
    """
    if not mention_embedding:
        return []
    normalized = _normalize(mention)

    scored: List[Dict] = []
    for entity_id, entry in registry.items():
        if entry.get("type") != entity_type:
            continue
        vec = entry.get("_embedding")
        if not vec:
            continue
        entry_tag = entry.get("model_tag")
        if entry_tag and model_tag and entry_tag != model_tag:
            continue  # 不同向量空间，不可比
        names = [entry.get("name", "")] + list(entry.get("aliases", []))
        if any(_normalize(n) == normalized for n in names if n):
            continue  # 精确相等 → 不是候选
        score = cosine_similarity(mention_embedding, vec)
        if score >= threshold:
            scored.append({
                "entity_id": entity_id,
                "name": entry.get("name", ""),
                "score": round(score, 3),
            })

    scored.sort(key=lambda c: c["score"], reverse=True)
    return scored[:top_k]
