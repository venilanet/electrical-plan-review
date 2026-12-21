#!/usr/bin/env python3
"""强条逐条核查表（多 sheet）——与审查执行台账同源生成，禁止手写两份。

从 审查执行台账.csv 生成 xlsx：
  - 按 9 组专业分 sheet（每组列出该组检查项 + 六态结论 + 证据）
  - 汇总 sheet（六态分布 + 逐条提审五数）
  - 重点问题 sheet（FAIL / BLOCKED 项）

用法：
  python scripts/build_checklist_sheets.py --ledger <台账.csv> --out <核查表.xlsx>
"""
from __future__ import annotations
import argparse, csv
from collections import Counter, defaultdict
from pathlib import Path

SPECIALS = ["供配电", "照明", "消防配电", "火灾自动报警", "弱电智能化",
            "防雷接地", "人防", "节能绿建", "机电抗震"]
FIELDS = ["检查项ID", "来源", "专业", "规范依据", "证据类型", "识别等级", "结论来源", "状态", "判定说明",
          "图号", "页码", "图面位置", "坐标", "识别到的实际内容",
          "缺资料或无法识别原因", "不适用理由", "关联意见编号"]


def load(p: Path) -> list[dict]:
    return list(csv.DictReader(open(p, encoding="utf-8-sig")))


def _load_evidence_map() -> dict:
    ROOT = Path(__file__).resolve().parents[1]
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


def prof_of(r: dict) -> str:
    p = (r.get("专业", "") or "").strip()
    for s in SPECIALS:
        if s in p:
            return s
    return "其他"


def main() -> int:
    ap = argparse.ArgumentParser(description="强条逐条核查表（台账同源）")
    ap.add_argument("--ledger", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    if not args.ledger.is_file():
        raise SystemExit(f"找不到台账：{args.ledger}")
    if args.out.exists() and not args.force:
        raise SystemExit(f"输出已存在（加 --force 覆盖）：{args.out}")
    try:
        import openpyxl
    except ImportError:
        raise SystemExit("需要 openpyxl：pip install openpyxl")

    rows = load(args.ledger)
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    by_prof = defaultdict(list)
    for r in rows:
        by_prof[prof_of(r)].append(r)

    # 9 组专业 sheet + 其他
    for prof in SPECIALS + ["其他"]:
        items = by_prof.get(prof, [])
        if not items:
            continue
        ws = wb.create_sheet(prof)
        ws.append(FIELDS)
        for r in items:
            ws.append([(r.get(f, "") or "") for f in FIELDS])
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{openpyxl.utils.get_column_letter(len(FIELDS))}{len(items)+1}"
        for col, width in {"A": 14, "B": 18, "C": 12, "D": 26, "E": 16, "F": 14,
                           "G": 10, "H": 40, "I": 10, "J": 8, "K": 18, "L": 18,
                           "M": 36, "N": 30, "O": 24, "P": 14}.items():
            ws.column_dimensions[col].width = width

    # 汇总 sheet
    ws = wb.create_sheet("汇总", 0)
    states = Counter((r.get("状态", "") or "").strip() for r in rows)
    ws.append(["逐条提审汇总（与台账同源）", ""])
    ws.append(["台账总行数", len(rows)])
    ws.append(["", ""])
    ws.append(["六态", "条数"])
    for st in ["PASS", "FAIL", "BLOCKED", "UNREADABLE", "N/A", "NOT_RUN"]:
        ws.append([st, states.get(st, 0)])
    ws.append(["", ""])
    ws.append(["逐条提审五数", ""])
    strong = [r for r in rows if "强条" in (r.get("来源", "") or "")
              or (r.get("检查项ID", "") or "").startswith(("G", "L0-"))]
    strong_applicable = sum(1 for r in strong if (r.get("状态", "") or "").strip() != "N/A")
    ws.append(["强条适用条数", strong_applicable])
    ws.append(["已审条数(PASS+FAIL)", states.get("PASS", 0) + states.get("FAIL", 0)])
    ws.append(["NOT_RUN", states.get("NOT_RUN", 0)])
    ws.append(["BLOCKED", states.get("BLOCKED", 0) + states.get("UNREADABLE", 0)])
    ws.append(["N/A", states.get("N/A", 0)])
    # 1.0.32 平面类五数单列（证据类型含平面图元；缺列回查库）
    ev_map = _load_evidence_map()
    def _et(r):
        et = (r.get("证据类型", "") or "").strip()
        return et if et and et != "—" else ev_map.get((r.get("检查项ID", "") or "").strip(), "")
    plan = [r for r in rows if "强条" in (r.get("来源", "") or "") and "平面图元" in _et(r)]
    def _st(r):
        return (r.get("状态", "") or "").strip()
    ws.append(["", ""])
    ws.append(["平面类五数（强条中证据类型含平面图元）", ""])
    ws.append(["平面类强条适用数", sum(1 for r in plan if _st(r) != "N/A")])
    ws.append(["已审数(PASS+FAIL)", sum(1 for r in plan if _st(r) in ("PASS", "FAIL"))])
    ws.append(["未覆盖(NOT_RUN)", sum(1 for r in plan if _st(r) == "NOT_RUN")])
    ws.append(["BLOCKED", sum(1 for r in plan if _st(r) in ("BLOCKED", "UNREADABLE"))])
    ws.append(["N/A", sum(1 for r in plan if _st(r) == "N/A")])
    if any(_st(r) == "NOT_RUN" for r in plan):
        ws.append(["平面范围受限", "是（平面类未覆盖>0）"])
    ws.column_dimensions["A"].width = 30
    ws.column_dimensions["B"].width = 12

    # 重点问题 sheet（FAIL + BLOCKED）
    key = [r for r in rows if (r.get("状态", "") or "").strip() in ("FAIL", "BLOCKED", "UNREADABLE")]
    if key:
        ws = wb.create_sheet("重点问题")
        ws.append(FIELDS)
        for r in key:
            ws.append([(r.get(f, "") or "") for f in FIELDS])
        ws.freeze_panes = "A2"

    args.out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(args.out)
    print(f"OK -> {args.out}")
    print(f"专业sheet {len(by_prof)} 个 / 台账 {len(rows)} 行 / 重点问题 {len(key)} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
