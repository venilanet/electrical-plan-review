# -*- coding: utf-8 -*-
"""Benchmark 评测器：对比审查结果与答案集，计算召回/误报/错归段/编造条号。
用法：
  python scripts/benchmark_eval.py --case benchmark/case-01-住宅 [--result <审查结果.csv>] [--json]

审查结果 CSV 表头：缺陷ID,缺陷描述,归段,依据规范,依据条号
（缺陷ID 对应答案集；无法对应描述的用 NEW001 等表示新增发现）
不提供 --result 时，按"零审查基线"（空结果）评分，输出基线数字。
答案集与合成图纸分开存放，评测时不参与审查流程。
"""
from __future__ import annotations
import argparse, csv, json, os, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def load_csv(p: Path) -> list[dict]:
    return list(csv.DictReader(open(p, encoding="utf-8-sig")))

def norm_code(s: str) -> str:
    return re.sub(r"[\s—–-]", "", s or "").upper()

def evaluate(case: Path, result: Path | None) -> dict:
    ans = load_csv(case / "答案集.csv")
    truth = {r["缺陷ID"]: r for r in ans if r["缺陷类型"] != "负例"}
    negatives = {r["缺陷ID"]: r for r in ans if r["缺陷类型"] == "负例"}
    res = load_csv(result) if result and result.is_file() else []

    found_ids = {r.get("缺陷ID", "").strip() for r in res}
    tp = [r for r in res if r.get("缺陷ID", "").strip() in truth]
    fp_new = [r for r in res if r.get("缺陷ID", "").strip() not in truth]
    # 负例误报：结果命中了不该报的缺陷ID，或用描述近似命中负例
    fp_negative = [r for r in res if r.get("缺陷ID", "").strip() in negatives]
    missed = [k for k in truth if k not in found_ids]

    # 归段准确率（对 TP）
    seg_ok = 0
    seg_bad = []
    for r in tp:
        a = truth[r["缺陷ID"]]
        if r.get("归段", "").strip() == a["应归段"]:
            seg_ok += 1
        elif a["应归段"] != "不报":
            seg_bad.append((r["缺陷ID"], r.get("归段"), a["应归段"]))
    # 编造条号：结果里出现答案集未列的规范号/条号（粗判：规范号不在主库或条号格式异常）
    main = ROOT / "references" / "data" / "规范主库.csv"
    codes = set()
    if main.is_file():
        codes = {norm_code(x.get("标准号", "")) for x in load_csv(main)}
    hallucinated = []
    for r in res:
        code = norm_code(r.get("依据规范", ""))
        art = (r.get("依据条号", "") or "").strip()
        if r.get("依据规范", "").strip() in ("—", "", "无"):
            continue
        if code and code not in codes and "待核" not in code:
            hallucinated.append((r.get("缺陷ID"), r.get("依据规范")))
        elif art and not re.match(r"^\d+(\.\d+)+$", art) and "待核" not in art:
            hallucinated.append((r.get("缺陷ID"), art))

    n = len(truth)
    recall = round(len(tp) / n * 100, 1) if n else 0.0
    precision = round(len(tp) / len(res) * 100, 1) if res else 0.0
    return {
        "案例": str(case.name),
        "真实缺陷数": n,
        "负例数": len(negatives),
        "结果条数": len(res),
        "召回TP": len(tp), "漏报FN": len(missed), "误报FP新增": len(fp_new) + len(fp_negative),
        "召回率%": recall, "准确率%": precision,
        "归段准确": f"{seg_ok}/{len(tp)}", "错归段": seg_bad[:8],
        "编造条号": hallucinated[:8],
        "漏报ID": missed[:12],
    }

def main() -> int:
    ap = argparse.ArgumentParser(description="Benchmark 评测器（Recall/Precision/错归段/编造条号）")
    ap.add_argument("--case", type=Path, default=ROOT / "benchmark" / "case-01-住宅")
    ap.add_argument("--result", type=Path, help="审查结果CSV；缺省跑零审查基线")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if not (args.case / "答案集.csv").is_file():
        print("答案集不存在：", args.case, file=sys.stderr)
        return 2
    d = evaluate(args.case, args.result)
    if args.json:
        print(json.dumps(d, ensure_ascii=False, indent=2))
    else:
        print("=== Benchmark 评测 ===")
        for k, v in d.items():
            print(f"  {k}: {v}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
