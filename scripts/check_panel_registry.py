#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""电箱名称三源对照（系统图 ↔ 平面图 ↔ 竖向干线图）：名称冲突 / 漏箱 确定性判定。

输入：`电箱名称来源清单.csv`（extract_panel_registry.py 输出；长表：来源,电箱名称原文,归一化键,图号,图框,出现次数,坐标,需核实）
输出（默认输出到输入同目录）：
  - 电箱名称对照表.csv / 电箱名称对照表.xlsx（汇总 / 对照明细 / 冲突与漏箱 / 口径说明）
  - 电箱名称对照汇总.json（G10 闸门读取）
  - 电箱名称对照核查.md

判定六态（与台账一致）：PASS / FAIL / BLOCKED / UNREADABLE / N/A / NOT_RUN
- PASS    = 有来源的几侧名称一致（写法一致或仅格式归一后一致）
- FAIL    = 名称写法冲突（系统图↔平面图↔干线图 原文不一致，须统一）或干线图未列该箱（漏箱）
- BLOCKED = 单侧有、另一侧未见（疑似漏箱/漏注，须人工核平面符号或系统图）
- 未提供竖向干线图时：不触发干线侧判定，并在结论里写明「干线图未提供」

纪律：名称比较按 归一化键（去空格/连字符/大小写差异）与 去「原有/原/利旧/新建/新增」前缀 的宽松键两级匹配；
      平面图候选中混有设备/风口等编号，单侧命中的一律 BLOCKED 待核，不得直接当结论。
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter, OrderedDict
from datetime import datetime
from pathlib import Path

SRC_COLS = ["来源", "电箱名称原文", "归一化键", "图号", "图框", "出现次数", "坐标", "需核实"]
OUT_COLS = ["归一化键", "系统图名称", "平面图名称", "干线图名称", "系统图图号/图框", "平面图图号/图框",
            "干线图图号/图框", "判定", "对照结论", "需核实"]
SIX_STATES = ("PASS", "FAIL", "BLOCKED", "UNREADABLE", "N/A", "NOT_RUN")
STRIP_PREFIX = ("原有", "原", "利旧", "新建", "新增")


def norm(s: str) -> str:
    s = (s or "").strip().upper()
    s = s.replace("（", "(").replace("）", ")")
    return re.sub(r"[^0-9A-Z\u4e00-\u9fa5()]", "", s)


def loose_key(s: str) -> str:
    k = norm(s)
    changed = True
    while changed:
        changed = False
        for w in STRIP_PREFIX:
            if k.startswith(w) and len(k) > len(w):
                k = k[len(w):]
                changed = True
                break
    return k


def join_names(items) -> str:
    names = []
    for it in items:
        if it["电箱名称原文"] not in names:
            names.append(it["电箱名称原文"])
    return " / ".join(names)


def join_figs(items) -> str:
    fs = []
    for it in items:
        v = f"{it.get('图号','') or '?'}（框{it.get('图框','')}）"
        if v not in fs:
            fs.append(v)
    return "；".join(fs)


def build_groups(srows: list[dict]) -> "OrderedDict[str, dict]":
    groups: "OrderedDict[str, dict]" = OrderedDict()
    for r in srows:
        src = (r.get("来源", "") or "").strip()
        name = (r.get("电箱名称原文", "") or "").strip()
        if not src or not name:
            continue
        k = loose_key(name)
        groups.setdefault(k, {"系统图": [], "平面图": [], "干线图": []})[src].append(r)
    return groups


def eval_group(g: dict, riser_available: bool) -> tuple[str, str]:
    sysn, pln, rsn = g["系统图"], g["平面图"], g["干线图"]
    has = {"系统图": bool(sysn), "平面图": bool(pln), "干线图": bool(rsn)}
    s_names = set(x["电箱名称原文"] for x in sysn)
    p_names = set(x["电箱名称原文"] for x in pln)
    r_names = set(x["电箱名称原文"] for x in rsn)

    if has["系统图"] and has["平面图"]:
        if s_names != p_names:
            return "FAIL", f"FAIL 名称写法冲突：系统图「{join_names(sysn)}」↔ 平面图「{join_names(pln)}」，须统一标注"
        if riser_available:
            if not has["干线图"]:
                return "FAIL", f"FAIL 竖向干线图未列该箱「{join_names(sysn)}」（疑似漏箱）"
            if r_names != s_names:
                return "FAIL", f"FAIL 名称写法冲突：系统图「{join_names(sysn)}」↔ 干线图「{join_names(rsn)}」，须统一标注"
        tail = "" if riser_available else "；竖向干线图未提供（按系统图口径）"
        return "PASS", f"PASS 系统图↔平面图名称一致（{join_names(sysn)}）{tail}"
    if has["系统图"] and not has["平面图"]:
        return "BLOCKED", f"BLOCKED 系统图有「{join_names(sysn)}」，平面图未见同名标注（疑似漏注/漏箱，须核平面图符号）"
    if has["平面图"] and not has["系统图"]:
        return "BLOCKED", f"BLOCKED 平面图有「{join_names(pln)}」，系统图未见（疑似系统图漏箱，或为设备/风口编号，须核）"
    if has["干线图"] and not (has["系统图"] or has["平面图"]):
        return "BLOCKED", f"BLOCKED 仅干线图有「{join_names(rsn)}」，系统图与平面图均未见（须核）"
    if has["系统图"] and has["干线图"] and not has["平面图"]:
        if r_names != s_names:
            return "FAIL", f"FAIL 名称写法冲突：系统图「{join_names(sysn)}」↔ 干线图「{join_names(rsn)}」"
        return "BLOCKED", f"BLOCKED 平面图未见「{join_names(sysn)}」（疑似漏注/漏箱）"
    return "BLOCKED", "BLOCKED 来源不足，无法对照"


def write_xlsx(path: Path, out_rows: list[dict], summary: dict) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    fill = PatternFill("solid", fgColor="1F3864")
    font = Font(color="FFFFFF", bold=True)
    sf = {"FAIL": "FFD6D6", "BLOCKED": "FFF2CC", "PASS": "D9EAD3"}
    ws = wb.active
    ws.title = "汇总"
    ws.append(["项目", "数值"])
    for c in (1, 2):
        ws.cell(row=1, column=c).fill, ws.cell(row=1, column=c).font = fill, font
    dist = summary["判定分布"]
    for k, v in [("电箱组数（对照结果行数）", summary["电箱组数"]),
                 ("来源行数：系统图", summary["来源计数"].get("系统图", 0)),
                 ("来源行数：平面图", summary["来源计数"].get("平面图", 0)),
                 ("来源行数：干线图", summary["来源计数"].get("干线图", 0)),
                 ("竖向干线图", "已提供" if summary["干线图已提供"] else "未提供（按系统图口径）")] + \
                [(f"判定：{k}", dist.get(k, 0)) for k in SIX_STATES]:
        ws.append([k, v])
    ws.column_dimensions["A"].width = 32
    ws.column_dimensions["B"].width = 22

    ws2 = wb.create_sheet("对照明细")
    ws2.append(OUT_COLS)
    for c in range(1, len(OUT_COLS) + 1):
        ws2.cell(row=1, column=c).fill, ws2.cell(row=1, column=c).font = fill, font
        ws2.cell(row=1, column=c).alignment = Alignment(wrap_text=True, horizontal="center")
    for r in out_rows:
        ws2.append([r.get(c, "") for c in OUT_COLS])
        st = r["判定"]
        if st in sf:
            ws2.cell(row=ws2.max_row, column=8).fill = PatternFill("solid", fgColor=sf[st])
    for i, w in enumerate([16, 18, 18, 16, 16, 22, 22, 10, 56, 8], 1):
        ws2.column_dimensions[get_column_letter(i)].width = w
    ws2.freeze_panes = "A2"

    ws3 = wb.create_sheet("冲突与漏箱")
    ws3.append(["归一化键", "系统图名称", "平面图名称", "干线图名称", "判定", "对照结论"])
    for c in range(1, 7):
        ws3.cell(row=1, column=c).fill, ws3.cell(row=1, column=c).font = fill, font
    for r in out_rows:
        if r["判定"] in ("FAIL", "BLOCKED", "UNREADABLE"):
            ws3.append([r.get(c, "") for c in ["归一化键", "系统图名称", "平面图名称", "干线图名称", "判定", "对照结论"]])
            st = r["判定"]
            if st in sf:
                ws3.cell(row=ws3.max_row, column=5).fill = PatternFill("solid", fgColor=sf[st])
    for i, w in enumerate([16, 18, 18, 16, 10, 60], 1):
        ws3.column_dimensions[get_column_letter(i)].width = w

    ws4 = wb.create_sheet("口径说明")
    for i, line in enumerate([
        "电箱名称三源对照口径（check_panel_registry.py 确定性生成，禁止手改统计）",
        "来源：系统图（配电箱系统图电箱表头）、平面图（平面图框内文字中的电箱编号候选）、竖向干线（干线/竖向图框，未提供则按系统图口径）",
        "匹配：两级键——归一化键（去空格/连字符/大小写）→ 宽松键（再去「原有/原/利旧/新建/新增」前缀）",
        "PASS=有来源各侧名称一致；FAIL=写法冲突或干线图漏列；BLOCKED=单侧有另一侧未见（疑似漏箱/漏注，须人工核）",
        "平面图候选混有设备/风口/风管编号，BLOCKED 不得直接当结论；来源清单需核实=是 未消项时 G10 拦截",
    ], 1):
        ws4.cell(row=i, column=1, value=line)
    ws4.column_dimensions["A"].width = 120
    wb.save(path)


def self_test() -> int:
    print("=== check_panel_registry 自测 ===")

    def run(rows_in, riser_available=True):
        groups = build_groups(rows_in)
        out = []
        for k, g in groups.items():
            st, why = eval_group(g, riser_available)
            out.append((k, st, why))
        return out

    def R(src, name, fig="DQ-X-01", fno="14"):
        return {"来源": src, "电箱名称原文": name, "归一化键": norm(name), "图号": fig, "图框": fno,
                "出现次数": 1, "坐标": "", "需核实": "是"}

    cases = [
        ("正例·系统图↔平面图一致(无干线)", [R("系统图", "DP1"), R("平面图", "DP1", "DQ-01", "5")], False, "PASS"),
        ("正例·三源一致", [R("系统图", "DP1"), R("平面图", "DP1", "DQ-01", "5"), R("干线图", "DP1")], True, "PASS"),
        ("负例·名称写法冲突", [R("系统图", "PF-11"), R("平面图", "PF11", "DQ-01", "5")], False, "FAIL"),
        ("负例·原有前缀不一致→宽松键对齐后按写法冲突", [R("系统图", "原有250A开关箱D"), R("平面图", "250A开关箱D", "DQ-01", "5")], False, "FAIL"),
        ("负例·系统图有平面图未见→疑似漏箱", [R("系统图", "DP1")], False, "BLOCKED"),
        ("负例·平面图有系统图未见→疑似漏箱/噪音", [R("平面图", "PF13", "DQ-01", "5")], False, "BLOCKED"),
        ("负例·干线图未列→漏箱", [R("系统图", "DP1"), R("平面图", "DP1", "DQ-01", "5"), R("干线图", "SD1")], True, "FAIL"),
        ("负例·干线图写法冲突", [R("系统图", "DP1"), R("平面图", "DP1", "DQ-01", "5"), R("干线图", "DP-1")], True, "FAIL"),
    ]
    ok_n = 0
    for name, rows_in, rav, want in cases:
        out = run(rows_in, rav)
        # 期望状态出现在结果中（可能同时有其他组）
        got = [st for _, st, _ in out]
        ok = want in got
        ok_n += ok
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: 期望含 {want} 实得 {out}")
    print(f"自测 {ok_n}/{len(cases)} PASS")
    return 0 if ok_n == len(cases) else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="电箱名称三源对照（名称冲突/漏箱）")
    ap.add_argument("--in", dest="inp", default="", help="电箱名称来源清单.csv")
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    src = Path(args.inp)
    if not src.is_file():
        print(f"错误：找不到 {src}", file=sys.stderr)
        return 2
    rows = list(csv.DictReader(src.open(encoding="utf-8-sig")))
    if not rows:
        print("错误：来源清单为空", file=sys.stderr)
        return 2
    miss = [c for c in ("来源", "电箱名称原文", "需核实") if c not in rows[0]]
    if miss:
        print(f"错误：来源清单缺列 {miss}", file=sys.stderr)
        return 2

    src_count = Counter((r.get("来源", "") or "").strip() for r in rows)
    riser_available = src_count.get("干线图", 0) > 0
    groups = build_groups(rows)
    out_rows, hits = [], Counter()
    for k, g in groups.items():
        st, why = eval_group(g, riser_available)
        pending = any((x.get("需核实", "") or "").strip().startswith("是") for it in g.values() for x in it)
        out_rows.append({
            "归一化键": k,
            "系统图名称": join_names(g["系统图"]), "平面图名称": join_names(g["平面图"]),
            "干线图名称": join_names(g["干线图"]),
            "系统图图号/图框": join_figs(g["系统图"]), "平面图图号/图框": join_figs(g["平面图"]),
            "干线图图号/图框": join_figs(g["干线图"]),
            "判定": st, "对照结论": why, "需核实": "是" if pending else "否",
        })
        hits[st] += 1
    dist = {s: hits.get(s, 0) for s in SIX_STATES}
    conflicts = [r for r in out_rows if r["判定"] == "FAIL"]
    suspects = [r for r in out_rows if r["判定"] == "BLOCKED"]

    out_dir = Path(args.out_dir) if args.out_dir else src.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    summary = {"来源清单": src.name, "生成时间": stamp, "电箱组数": len(out_rows),
               "来源计数": dict(src_count), "干线图已提供": riser_available,
               "判定分布": dist,
               "名称冲突": len(conflicts), "疑似漏箱或待核": len(suspects),
               "需核实未消项": sum(1 for r in out_rows if r["需核实"] == "是"),
               "说明": "名称比较用归一化键+去前缀宽松键；单侧命中判BLOCKED（疑似漏箱/噪音）；G10校验"}

    (out_dir / "电箱名称对照汇总.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out_dir / "电箱名称对照表.csv").open("w", encoding="utf-8-sig", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=OUT_COLS)
        w.writeheader()
        w.writerows(out_rows)

    md = ["# 电箱名称三源对照（系统图 ↔ 平面图 ↔ 竖向干线图）", "",
          f"> 来源：`{src.name}`；{stamp}；`scripts/check_panel_registry.py` 生成，禁止手改统计。", "",
          "| 电箱组数 | PASS | FAIL（名称冲突/漏箱） | BLOCKED（疑似漏箱/待核） | 干线图 |",
          "| --- | --- | --- | --- | --- |",
          f"| {len(out_rows)} | {dist['PASS']} | {dist['FAIL']} | {dist['BLOCKED']} | "
          f"{'已提供' if riser_available else '未提供（按系统图口径）'} |", ""]
    if conflicts:
        md += ["## 名称冲突 / 漏箱（FAIL）", "", "| 电箱键 | 系统图 | 平面图 | 干线图 | 结论 |", "| --- | --- | --- | --- | --- |"]
        for r in conflicts:
            md.append(f"| {r['归一化键']} | {r['系统图名称']} | {r['平面图名称']} | {r['干线图名称']} | {r['对照结论']} |")
        md.append("")
    if suspects:
        md += ["## 单侧命中待核（BLOCKED）", "", "| 电箱键 | 系统图 | 平面图 | 干线图 | 结论 |", "| --- | --- | --- | --- | --- |"]
        for r in suspects:
            md.append(f"| {r['归一化键']} | {r['系统图名称']} | {r['平面图名称']} | {r['干线图名称']} | {r['对照结论']} |")
        md.append("")
    md += ["## 产物", "", "- `电箱名称对照表.csv` / `电箱名称对照表.xlsx`",
           "- `电箱名称对照汇总.json`（G10 读取）", ""]
    (out_dir / "电箱名称对照核查.md").write_text("\n".join(md), encoding="utf-8")
    try:
        write_xlsx(out_dir / "电箱名称对照表.xlsx", out_rows, summary)
    except ImportError:
        print("警告：未安装 openpyxl，仅写 CSV/JSON/MD", file=sys.stderr)

    print(f"电箱对照：组 {len(out_rows)} / 判定 {dist}")
    print(f"名称冲突+漏箱 {len(conflicts)}；单侧待核 {len(suspects)}；输出 {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
