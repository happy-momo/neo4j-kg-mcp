"""
实体名称相似度（确定性字符串算法，零语义判断）

服务器的职责边界：只回答"这两个名字在字符串层面像不像"，
是否同一实体由宿主 Agent 裁决（通过 canonical_id / merge_entities 通道回流）。
"""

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
        if best >= threshold:
            scored.append({
                "entity_id": entity_id,
                "name": entry.get("name", ""),
                "score": round(best, 3),
            })

    scored.sort(key=lambda c: c["score"], reverse=True)
    return scored[:top_k]
