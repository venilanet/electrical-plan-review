#!/usr/bin/env python3
"""出单覆盖四数统计（确定性，从台账+漏斗对账读取，脚本生成不手写）。

四数（第二轮修复说明 2-4）：
  1. 适用规范本数（及排除本数）
  2. 适用条文数
  3. 已映射检查项数
  4. NOT_RUN / BLOCKED 数
NOT_RUN > 0 时出单说明固定出现「范围受限」字样。

用法：
  python scripts/build_coverage_summary.py --ledger <台账.csv> --funnel <工程目录> [--json <out.json>]
"""
from __future__ import annotations
import argparse
import csv
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load_csv(p: Path) -> list[dict]:
    return list(csv.DictReader(open(p, encoding="utf-8-sig")))


def load_evidence_map() -> dict:
    """1.0.32：检查项ID → 证据类型（强条条文库 G 号 + 26 项 L0 号），台账缺列时兜底回查。"""
    m: dict[str, str] = {}
    lp = ROOT / "references" / "data" / "强条条文库.csv"
    if lp.is_file():
        for r in csv.DictReader(open(lp, encoding="utf-8-sig")):
            rid, et = (r.get("编号", "") or "").strip(), (r.get("证据类型", "") or "").strip()
            if rid and et:
                m[rid] = et
    p0 = ROOT / "references" / "data" / "强条索引26项-证据类型.csv"
    if p0.is_file():
        for r in csv.DictReader(open(p0, encoding="utf-8-sig")):
            rid, et = (r.get("检查项ID", "") or "").strip(), (r.get("证据类型", "") or "").strip()
            if rid and et:
                m[rid] = et
    return m


def evidence_of(r: dict, ev_map: dict) -> str:
    et = (r.get("证据类型", "") or "").strip()
    if et and et != "—":
        return et
    return ev_map.get((r.get("检查项ID", "") or "").strip(), "")


def main() -> int:
    ap = argparse.ArgumentParser(description="出单覆盖四数统计")
    ap.add_argument("--ledger", type=Path, required=True, help="审查执行台账.csv")
    ap.add_argument("--funnel", type=Path, help="build_funnel.py 输出目录（含 检查项-规范映射.csv / 规范漏斗对账.md）")
    ap.add_argument("--out", type=Path, help="输出 Markdown 说明；缺省打印")
    ap.add_argument("--json", dest="json_out", type=Path, help="输出 JSON（供出单脚本读）")
    args = ap.parse_args()
    if not args.ledger.is_file():
        raise SystemExit(f"找不到台账：{args.ledger}")

    rows = load_csv(args.ledger)
    not_run = sum(1 for r in rows if (r.get("状态", "") or "").strip() == "NOT_RUN")
    blocked = sum(1 for r in rows if (r.get("状态", "") or "").strip() in ("BLOCKED", "UNREADABLE"))
    na_cnt = sum(1 for r in rows if (r.get("状态", "") or "").strip() == "N/A")
    reviewed = sum(1 for r in rows if (r.get("状态", "") or "").strip() in ("PASS", "FAIL"))
    # 1.0.28 逐条提审五数：强条项只按「来源含强条」识别（强条条文库/强条索引26项）。
    # 不得按 ID 前缀 G/L0 猜——管控要点(GKxxx)/广东消防答疑(Gxxx) 也以 G 开头，会被误计（1.0.27 实测 959 虚高）。
    def is_strong(r: dict) -> bool:
        src = (r.get("来源", "") or "")
        return "强条" in src
    def _st(r: dict) -> str:
        return (r.get("状态", "") or "").strip()
    strong_rows = [r for r in rows if is_strong(r)]
    strong_applicable = sum(1 for r in strong_rows if _st(r) != "N/A")
    strong_reviewed = sum(1 for r in strong_rows if _st(r) in ("PASS", "FAIL"))
    strong_not_run = sum(1 for r in strong_rows if _st(r) == "NOT_RUN")
    strong_blocked = sum(1 for r in strong_rows if _st(r) in ("BLOCKED", "UNREADABLE"))
    strong_na = sum(1 for r in strong_rows if _st(r) == "N/A")
    # 1.0.32 平面类五数单列：证据类型含「平面图元」的强条行（台账列优先，缺列回查库）
    ev_map = load_evidence_map()
    plan_rows = [r for r in strong_rows if "平面图元" in evidence_of(r, ev_map)]
    plan_applicable = sum(1 for r in plan_rows if _st(r) != "N/A")
    plan_reviewed = sum(1 for r in plan_rows if _st(r) in ("PASS", "FAIL"))
    plan_not_run = sum(1 for r in plan_rows if _st(r) == "NOT_RUN")
    plan_blocked = sum(1 for r in plan_rows if _st(r) in ("BLOCKED", "UNREADABLE"))
    plan_na = sum(1 for r in plan_rows if _st(r) == "N/A")
    plan_limited = plan_not_run > 0

    applicable_books = excluded_books = applicable_clauses = mapped_items = 0
    if args.funnel and args.funnel.is_dir():
        mp = args.funnel / "检查项-规范映射.csv"
        if mp.is_file():
            mrows = load_csv(mp)
            mapped_items = sum(1 for r in mrows if (r.get("映射状态", "") or "").strip() == "已映射")
            applicable_clauses = len({(r.get("规范号", ""), r.get("条文号", ""))
                                      for r in mrows if r.get("规范号", "") != "—"})
        rec = args.funnel / "规范漏斗对账.md"
        if rec.is_file():
            import re
            txt = rec.read_text(encoding="utf-8")
            m = re.search(r"适用书 (\d+) / 排除书 (\d+)", txt)
            if not m:
                m = re.search(r"\| 规范层 \| (\d+) \| (\d+) \| (\d+) \|", txt)
                if m:
                    excluded_books, applicable_books = int(m.group(3)), int(m.group(2))
            else:
                applicable_books, excluded_books = int(m.group(1)), int(m.group(2))

    limited = not_run > 0
    data = {
        "适用规范本数": applicable_books,
        "排除规范本数": excluded_books,
        "适用条文数": applicable_clauses,
        "已映射检查项数": mapped_items,
        "NOT_RUN数": not_run,
        "BLOCKED数": blocked,
        "N/A数": na_cnt,
        "逐条提审五数": {
            "强条适用条数": strong_applicable,
            "已审条数(PASS+FAIL)": strong_reviewed,
            "NOT_RUN": strong_not_run,
            "BLOCKED": strong_blocked,
            "N/A": strong_na,
        },
        "逐条提审五数_口径": "仅统计来源含「强条」的台账行（强条条文库+强条索引26项）；非强条检查项不进五数",
        "平面类五数": {
            "平面类强条适用数": plan_applicable,
            "已审数(PASS+FAIL)": plan_reviewed,
            "未覆盖(NOT_RUN)": plan_not_run,
            "BLOCKED": plan_blocked,
            "N/A": plan_na,
        },
        "平面类五数_口径": "强条行中证据类型含「平面图元」的条目（含 混合（…平面图元…））；缺证据类型列时按检查项ID回查库",
        "平面类未覆盖": plan_not_run,
        "平面范围受限": plan_limited,
        "范围受限": limited,
        "出单说明": (f"适用规范 {applicable_books} 本（排除 {excluded_books} 本）/ 适用条文 {applicable_clauses} 条 / "
                 f"已映射检查项 {mapped_items} 项 / NOT_RUN {not_run}、BLOCKED {blocked}、N/A {na_cnt}"
                 + "；逐条提审：强条适用 " + str(strong_applicable) + " 条 / 已审(PASS+FAIL) " + str(strong_reviewed)
                 + " 条 / NOT_RUN " + str(strong_not_run) + " / BLOCKED " + str(strong_blocked) + " / N/A " + str(strong_na)
                 + "；平面类强条：适用 " + str(plan_applicable) + " 条 / 已审(PASS+FAIL) " + str(plan_reviewed)
                 + " / 未覆盖 " + str(plan_not_run) + " / BLOCKED " + str(plan_blocked) + " / N/A " + str(plan_na)
                 + ("；平面范围受限（平面类未覆盖>0）" if plan_limited else "")
                 + ("；含 NOT_RUN，审查范围受限，不得标「完整审查完成」" if limited else "")),
    }
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    text = "# 出单覆盖说明（脚本生成，与台账对账）\n\n" + data["出单说明"] + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(f"OK -> {args.out}")
    print(data["出单说明"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
