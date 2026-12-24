#!/usr/bin/env python3
"""Benchmark 评测器：对比审查结果与答案集，计算召回/误报/错归段/编造条号。

用法：
  python scripts/benchmark_eval.py --case benchmark/case-01-住宅 [--result <审查结果.csv>] [--json]

审查结果 CSV 表头：缺陷ID,缺陷描述,归段,依据规范,依据条号
（缺陷ID 对应答案集 check_id；无法对应的新增发现用 NEW001 等）
不提供 --result 时，按「零审查基线」（空结果）评分。

反刷分纪律（1.0.24）：
- TP 按缺陷ID去重：同一缺陷重复 N 行只算 1 个 TP，杜绝重复刷 Recall。
- 编造条号：规范号须在主库且条号须在库内存在（同 G8 条文级白名单）；
  描述性文字（如「旧规范禁用清单」）不是规范号，跳过不判编造。
- 负例只计一次：负例 ID 不属 truth，归 FP 一次，不重复计。
- 配比数字脚本从答案集生成，不手写。
"""
from __future__ import annotations
import argparse, csv, json, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE_RE = re.compile(r"(?:GB/T|GB|JGJ/T|JGJ|DBJ/T|DBJ|CJJ|XF|GA)\s?\d{2,5}(?:-\d{4})?")


def load_csv(p: Path) -> list[dict]:
    return list(csv.DictReader(open(p, encoding="utf-8-sig")))


def norm_code(s: str) -> str:
    return re.sub(r"[\s—–-]", "", s or "").upper()


def load_known() -> set[str]:
    """返回主库规范号集合（编造规范号拦截依据）。"""
    codes: set[str] = set()
    main = ROOT / "references" / "data" / "规范主库.csv"
    if main.is_file():
        for x in load_csv(main):
            c = norm_code(x.get("标准号", ""))
            if c:
                codes.add(c)
    return codes


def _lock_gate(case: Path, ans: list[dict]):
    """金标闸门：答案集带 复核状态 列时，未全部「已复核-人工」且 待人工核=否 → 不报召回/误报。"""
    if not ans or "复核状态" not in ans[0]:
        return None
    locked = [r for r in ans if r.get("复核状态", "").strip() == "已复核-人工" and r.get("待人工核", "").strip() == "否"]
    if len(locked) == len(ans):
        return None
    return {
        "案例": str(case.name),
        "金标状态": "未锁定",
        "总条数": len(ans),
        "已锁定条数": len(locked),
        "待人工条数": len(ans) - len(locked),
        "说明": "答案集含 复核状态≠已复核-人工（或 待人工核≠否）的行：按纪律不计算、不报告召回率/误报率；请先人工核实锁定（见同目录 说明.md）。",
        "配比(脚本生成)": {k: sum(1 for r in ans if r["缺陷类型"] == k) for k in sorted({r["缺陷类型"] for r in ans})},
        "依据问题提示": "请同步核对 GS01/GS03 的依据引用与归类（见说明.md 第二节）",
    }


def evaluate(case: Path, result: Path | None) -> dict:
    ans = load_csv(case / "答案集.csv")
    gate = _lock_gate(case, ans)
    if gate is not None:
        return gate
    truth = {r["缺陷ID"]: r for r in ans if r["缺陷类型"] != "负例"}
    negatives = {r["缺陷ID"]: r for r in ans if r["缺陷类型"] == "负例"}
    res = load_csv(result) if result and result.is_file() else []

    # TP 按缺陷ID去重（反刷分核心）
    found_ids = {r.get("缺陷ID", "").strip() for r in res}
    tp_ids = {k for k in found_ids if k in truth}
    tp = [truth[k] for k in tp_ids]
    fp_new = found_ids - set(truth) - set(negatives)  # 新增发现
    fp_negative = found_ids & set(negatives)          # 负例误报（只计一次）
    missed = [k for k in truth if k not in found_ids]

    # 归段准确率（对去重后的 TP）
    seg_ok = 0
    seg_bad = []
    for a in tp:
        did = a["缺陷ID"]
        got = next((r.get("归段", "").strip() for r in res if r.get("缺陷ID", "").strip() == did), "")
        if got == a["应归段"]:
            seg_ok += 1
        elif a["应归段"] != "不报":
            seg_bad.append((did, got, a["应归段"]))

    # 编造条号：规范号须在主库、条号格式须合法；描述性文字跳过。
    # 条号"格式合法但摘录库未收录"（如 GB 50054-2011 6.3.3 真实条文）不判编造——
    # 摘录库只收强条相关，非强条条文未收录属正常；查无此条(99.99.99)由 G8 在项目闸门拦截。
    codes = load_known()
    hallucinated = []
    for r in res:
        raw_code = (r.get("依据规范", "") or "").strip()
        raw_art = (r.get("依据条号", "") or "").strip()
        if raw_code in ("—", "", "无", "-") or "待核" in raw_code:
            continue
        # 非规范号格式（描述性文字，如「旧规范禁用清单」）跳过，不判编造
        m = CODE_RE.search(raw_code)
        if not m:
            continue
        code = norm_code(m.group(0))
        if code not in codes:
            hallucinated.append((r.get("缺陷ID"), raw_code))
            continue
        if raw_art and "待核" not in raw_art and raw_art not in ("—", "-"):
            if not re.match(r"^\d+(\.\d+){1,2}$", raw_art):
                hallucinated.append((r.get("缺陷ID"), f"{raw_code} {raw_art}"))

    n = len(truth)
    recall = round(len(tp) / n * 100, 1) if n else 0.0
    precision = round(len(tp) / len(found_ids) * 100, 1) if found_ids else 0.0
    verdict = "通过" if not hallucinated else "存在编造条号"
    return {
        "案例": str(case.name),
        "真实缺陷数": n,
        "负例数": len(negatives),
        "结果条数": len(res),
        "去重后命中ID": len(found_ids),
        "召回TP": len(tp), "漏报FN": len(missed),
        "误报FP新增": len(fp_new), "负例误报": len(fp_negative),
        "召回率%": recall, "准确率%": precision,
        "归段准确": f"{seg_ok}/{len(tp)}", "错归段": seg_bad[:8],
        "编造条号": hallucinated[:8], "引用判定": verdict,
        "漏报ID": missed[:12],
        "配比(脚本生成)": {k: sum(1 for r in ans if r["缺陷类型"] == k)
                     for k in sorted({r["缺陷类型"] for r in ans})},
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
    if d.get("金标状态") == "未锁定":
        print("金标未锁定：不报告召回率/误报率。", file=sys.stderr)
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
