"""
抽取效果评估基准（零 LLM 依赖）。

两层用法：
1. 管线回归（CI 必跑，见 tests/test_eval_pipeline.py）：
   golden 标准三元组过真实 server 管线（分块→校验→写入→图查询），F1 必须为 1.0
   —— 验证服务器管线不丢失、不损坏任何标准三元组。
2. Agent 模式（社区基准，用户自跑）：
   把你的 Agent 对 golden 文档产出的三元组 JSON 存成文件，然后：
       python tests/eval_harness.py --golden tests/golden/golden_triples.json --pred pred.json
   输出 precision / recall / F1 与逐条差异，用于比较不同平台/模型的抽取质量。

匹配键：规范化 (head, head_type, relation, tail, tail_type)——实体名去空白/小写，
类型与关系名精确匹配。
"""
import argparse
import json
import re
import sys
from pathlib import Path


def _norm(name) -> str:
    return re.sub(r"\s+", "", str(name or "")).lower()


def _key(t: dict) -> tuple:
    return (_norm(t.get("head")), t.get("head_type"),
            t.get("relation"), _norm(t.get("tail")), t.get("tail_type"))


def evaluate(predicted: list, golden: list) -> dict:
    """三元组集合级 P/R/F1。键：归一化 (head, head_type, relation, tail, tail_type)"""
    pred_keys = {_key(t) for t in predicted}
    gold_keys = {_key(t) for t in golden}

    tp = pred_keys & gold_keys
    fp = pred_keys - gold_keys
    fn = gold_keys - pred_keys

    precision = len(tp) / len(pred_keys) if pred_keys else 0.0
    recall = len(tp) / len(gold_keys) if gold_keys else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0

    def _render(keys):
        return [{"head": k[0], "head_type": k[1], "relation": k[2], "tail": k[3], "tail_type": k[4]}
                for k in sorted(keys)]

    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "tp": len(tp), "fp": len(fp), "fn": len(fn),
        "golden_size": len(gold_keys),
        "predicted_size": len(pred_keys),
        "missing": _render(fn),       # 漏抽（recall 损失）
        "unexpected": _render(fp),    # 多抽/误抽（precision 损失）
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="三元组抽取效果评估")
    parser.add_argument("--golden", required=True, help="标准答案 JSON 文件")
    parser.add_argument("--pred", required=True, help="Agent 产出的三元组 JSON 文件")
    args = parser.parse_args()

    golden = json.loads(Path(args.golden).read_text(encoding="utf-8"))
    pred = json.loads(Path(args.pred).read_text(encoding="utf-8"))
    report = evaluate(pred, golden)
    print(json.dumps(report, ensure_ascii=False, indent=2))

    if report["f1"] == 1.0:
        print("PERFECT: F1 = 1.0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
