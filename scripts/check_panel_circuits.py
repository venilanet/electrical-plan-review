#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""配电系统图逐电箱逐回路确定性校核。

输入：`配电系统图-电箱回路清单.csv`（列与 assets/配电系统图-电箱回路清单-模板.csv 一致；
      可由 scripts/extract_panel_circuits.py 出候选后逐行核实，或直接人工填写）。
输出（默认写到输入同目录）：
      - 逐电箱逐回路核查表.xlsx（汇总 / 回路明细 / 问题清单 / 规则说明）
      - 回路级核查汇总.json（给 project_audit.py G9 闸门用）
      - 逐电箱逐回路核查.md（人读报告）

判定六态（与审查执行台账一致）：PASS / FAIL / BLOCKED / UNREADABLE / N/A / NOT_RUN
- FAIL   = 已坐实的确定性矛盾（如 Ib>In、上级≤本级无级差、出线>电表最大电流）
- BLOCKED= 依据不足/数据缺失，不能判符合也不能判违反（缺 Iz 原表、缺整定、未标 RCD）
- N/A    = 备用回路 / 进线候选等不参与出线回路校核的行（必须写理由）
- PASS   = 该行已给字段全部满足校核项且无未核项（极少见，缺 Iz 时一律 BLOCKED）

纪律：本脚本只做确定性算术/格式校验，不替设计人推断缺失数据；
      未给 Iz 不给 PASS；示例表不作为依据。
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

COLUMNS = [
    "图号", "图框", "电箱编号", "电箱名称", "回路编号", "回路用途", "相别",
    "开关", "整定In_A", "极数", "线缆规格", "线缆截面_mm2", "敷设方式",
    "负荷Pe_kW", "计算电流Ib_A", "修正后载流量Iz_A", "上级开关In_A",
    "电能表额定最大电流_A", "是否消防回路", "过负荷保护动作", "RCD_mA",
    "判定", "判定说明", "关联意见", "证据说明", "需核实",
]

SIX_STATES = ("PASS", "FAIL", "BLOCKED", "UNREADABLE", "N/A", "NOT_RUN")
RCD_REQUIRED_KW = ("插座", "开水器", "室外照明", "电热水器", "淋浴", "浴霸", "电取暖")

RULES = [
    ("R01", "备用回路/进线候选", "N/A", "回路用途含「备用」或为进线候选（未配回路号）：不参与出线回路校核，仍保留在清单中"),
    ("R02", "必填完整性", "BLOCKED", "电箱编号/回路编号/整定In_A/线缆规格 任一缺失 → 无法校核"),
    ("R03", "相别-极数匹配", "FAIL", "单相回路（L1/L2/L3）配 3P/4P 开关，或三相回路（L1L2L3）配 1P/2P 开关"),
    ("R04", "Ib≤In", "FAIL", "计算电流 Ib 大于保护整定 In（须核对）"),
    ("R05", "上下级选择性级差", "FAIL", "上级开关 In ≤ 本级开关 In → 无选择性级差（同级或倒挂）"),
    ("R06", "出线≤电能表最大电流", "FAIL", "出线开关整定 In 大于电能表额定最大电流"),
    ("R07", "消防回路过负荷保护", "FAIL/BLOCKED", "消防回路过负荷保护标「跳闸」→ FAIL；未标注 → BLOCKED（仅报警/单磁脱扣待核）"),
    ("R08", "RCD  标注", "BLOCKED", "插座/电开水器/室外照明等回路未标 RCD → 须核是否需设 30mA"),
    ("R09", "In≤Iz", "FAIL/BLOCKED", "给了修正后载流量 Iz：In>Iz → FAIL；未给 Iz → BLOCKED（须核原表并乘修正系数）"),
    ("R10", "敷设方式多代号并列", "BLOCKED", "敷设方式并列 ≥2 个代号（CT/SCE/FC/WC/WS…）→ 无法确定修正系数，In≤Iz 不可验算"),
    ("R11", "进线开关≥出线最大", "FAIL", "电箱进线开关 In 小于任一 出线回路 开关 In（仅认已核实、回路用途=「进线」的行；候选行不参与）"),
]


def num(s: str) -> float | None:
    s = (s or "").strip().replace("A", "").replace("a", "")
    if not s:
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    return float(m.group(0)) if m else None


def has_any(text: str, words) -> bool:
    return any(w in (text or "") for w in words)


def eval_row(r: dict) -> tuple[str, str, list[str]]:
    """返回 (判定, 判定说明, 命中规则号列表)。"""
    hits: list[str] = []
    yn = (r.get("回路用途", "") or "").strip()

    # R01 备用 / 进线候选（候选行未核实前不参与出线回路校核）
    if "备用" in yn or "进线候选" in yn:
        return "N/A", "N/A 备用回路/进线候选：不参与出线回路校核（仍保留在清单中）", ["R01"]

    fails: list[str] = []
    blocks: list[str] = []

    # R02 必填
    need = [("电箱编号", "电箱编号"), ("回路编号", "回路编号"),
            ("整定In_A", "开关整定 In"), ("线缆规格", "线缆规格")]
    miss = [label for col, label in need if not (r.get(col, "") or "").strip()]
    if miss:
        blocks.append("缺 " + "、".join(miss))
        hits.append("R02")

    inn = num(r.get("整定In_A", ""))
    ib = num(r.get("计算电流Ib_A", ""))
    iz = num(r.get("修正后载流量Iz_A", ""))
    up = num(r.get("上级开关In_A", ""))
    meter = num(r.get("电能表额定最大电流_A", ""))
    phase = (r.get("相别", "") or "").strip().upper()
    pole = (r.get("极数", "") or "").strip().upper()

    # R03 相别-极数
    if phase and pole:
        m = re.match(r"(\d)P", pole)
        pnum = int(m.group(1)) if m else None
        if pnum is not None:
            if phase in ("L1", "L2", "L3") and pnum >= 3:
                fails.append(f"单相回路（{phase}）配 {pnum}P 开关，极数不匹配")
                hits.append("R03")
            elif phase == "L1L2L3" and pnum <= 2:
                fails.append(f"三相回路（L1L2L3）配 {pnum}P 开关，极数不匹配")
                hits.append("R03")

    # R04 Ib ≤ In
    if inn is not None and ib is not None and ib > inn:
        fails.append(f"Ib={ib:g}A > In={inn:g}A")
        hits.append("R04")

    # R05 上下级级差
    if inn is not None and up is not None and up <= inn:
        fails.append(f"上级开关 In={up:g}A ≤ 本级 In={inn:g}A，无选择性级差")
        hits.append("R05")

    # R06 电表
    if inn is not None and meter is not None and inn > meter:
        fails.append(f"出线开关 In={inn:g}A > 电能表额定最大电流 {meter:g}A")
        hits.append("R06")

    # R07 消防回路
    fire = (r.get("是否消防回路", "") or "").strip()
    trip = (r.get("过负荷保护动作", "") or "").strip()
    if fire == "是":
        if "跳闸" in trip:
            fails.append("消防回路过负荷保护标「跳闸」（应为仅报警不跳闸/单磁脱扣）")
            hits.append("R07")
        elif not trip:
            blocks.append("消防回路过负荷保护动作未标注（应仅报警/单磁脱扣）")
            hits.append("R07")

    # R08 RCD 标注
    rcd = (r.get("RCD_mA", "") or "").strip()
    if has_any(yn, RCD_REQUIRED_KW) and not rcd:
        blocks.append("插座/电开水器/室外照明类回路未标 RCD，须核是否需设 30mA")
        hits.append("R08")

    # R09 In ≤ Iz
    if inn is not None:
        if iz is not None:
            if inn > iz:
                fails.append(f"In={inn:g}A > 修正后载流量 Iz={iz:g}A")
                hits.append("R09")
        else:
            blocks.append("未提供修正后载流量 Iz（须核原表并乘成组/环境/穿管修正），In≤Iz 未验算")
            hits.append("R09")

    # R10 敷设方式多代号并列（仅当 Iz 未给时作为原因补充）
    lay = (r.get("敷设方式", "") or "").upper()
    codes = [c for c in ("CT", "SCE", "FC", "WC", "WS", "CE", "CC") if re.search(rf"(?:^|[.·]){c}(?:$|[.·])", lay)]
    if len(codes) >= 2 and iz is None:
        blocks.append(f"敷设方式并列（{'/'.join(codes)}），无法确定修正系数")
        hits.append("R10")

    if fails:
        return "FAIL", "FAIL " + "；".join(fails + blocks), hits
    if blocks:
        return "BLOCKED", "BLOCKED " + "；".join(dict.fromkeys(blocks)), hits
    return "PASS", "PASS 已给字段校核通过（Ib≤In、In≤Iz、极数、RCD、选择性均满足）", hits


def check_boxes(rows: list[dict]) -> tuple[list[str], list[str]]:
    """R11：同电箱内 进线开关 In ≥ 各出线回路 In。返回 (问题列表, 命中规则)。"""
    issues: list[str] = []
    hits: list[str] = []
    boxes: dict[str, list[dict]] = {}
    for r in rows:
        boxes.setdefault((r.get("图框", ""), r.get("电箱编号", "")), []).append(r)
    for (fno, box), rs in boxes.items():
        inlets = [num(r.get("整定In_A", "")) for r in rs
                  if (r.get("回路用途", "") or "").strip() == "进线"]
        inlets = [x for x in inlets if x is not None]
        outs = [(r.get("回路编号", ""), num(r.get("整定In_A", ""))) for r in rs
                if (r.get("回路用途", "") or "").strip() != "进线" and "备用" not in (r.get("回路用途", "") or "")]
        outs = [(c, x) for c, x in outs if x is not None]
        if inlets and outs:
            inlet = max(inlets)
            over = [(c, x) for c, x in outs if x > inlet]
            if over:
                issues.append(f"图框{fno} 电箱{box}：进线 In={inlet:g}A < 出线 {', '.join(f'{c}({x:g}A)' for c, x in over)}")
                hits.append("R11")
    return issues, hits


def write_xlsx(path: Path, results: list[dict], summary: dict) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    head_fill = PatternFill("solid", fgColor="1F3864")
    head_font = Font(color="FFFFFF", bold=True)
    state_fill = {"FAIL": "FFD6D6", "BLOCKED": "FFF2CC", "PASS": "D9EAD3", "N/A": "EDEDED",
                  "UNREADABLE": "FCE4D6", "NOT_RUN": "E2E2E2"}

    def sheet(ws, header, data, widths, states=None):
        ws.append(header)
        for c in range(1, len(header) + 1):
            cell = ws.cell(row=1, column=c)
            cell.fill, cell.font = head_fill, head_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for row in data:
            ws.append(row)
            if states is not None:
                st = row[states[0]]
                if st in state_fill:
                    ws.cell(row=ws.max_row, column=states[1]).fill = PatternFill("solid", fgColor=state_fill[st])
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.freeze_panes = "A2"

    # 汇总
    ws = wb.active
    ws.title = "汇总"
    boxes: dict[tuple, Counter] = {}
    for r in results:
        k = (r.get("图框", ""), r.get("电箱编号", ""))
        boxes.setdefault(k, Counter())[r["判定"]] += 1
    data = []
    for (fno, box), c in sorted(boxes.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        total = sum(c.values())
        data.append([fno, box, total, c.get("PASS", 0), c.get("FAIL", 0), c.get("BLOCKED", 0),
                     c.get("UNREADABLE", 0), c.get("N/A", 0), c.get("NOT_RUN", 0)])
    sheet(ws, ["图框", "电箱编号", "候选/清单行数", "PASS", "FAIL", "BLOCKED", "UNREADABLE", "N/A", "NOT_RUN"],
          data, [8, 20, 12, 8, 8, 10, 12, 8, 10])
    ws2 = wb.create_sheet("判定说明")
    for i, (k, v) in enumerate([("清单行数", summary["回路行数"]), ("电箱数", summary["电箱数"]),
                                ("判定分布", json.dumps(summary["判定分布"], ensure_ascii=False)),
                                ("FAIL", summary["判定分布"].get("FAIL", 0)),
                                ("BLOCKED", summary["判定分布"].get("BLOCKED", 0)),
                                ("PASS", summary["判定分布"].get("PASS", 0)),
                                ("规则命中", json.dumps(summary["规则命中"], ensure_ascii=False)),
                                ("生成时间", summary["生成时间"]),
                                ("口径", "未给修正后载流量 Iz 的回路一律 BLOCKED（不得判符合）；备用/进线候选 N/A；示例表不作依据")], 1):
        ws2.cell(row=i, column=1, value=k)
        ws2.cell(row=i, column=2, value=str(v))
    ws2.column_dimensions["A"].width = 14
    ws2.column_dimensions["B"].width = 90

    # 回路明细
    ws3 = wb.create_sheet("回路明细")
    hdr = ["图号", "图框", "电箱编号", "电箱名称", "回路编号", "回路用途", "相别", "开关", "整定In_A", "极数",
           "线缆规格", "线缆截面_mm2", "敷设方式", "负荷Pe_kW", "计算电流Ib_A", "修正后载流量Iz_A",
           "上级开关In_A", "电能表额定最大电流_A", "是否消防回路", "过负荷保护动作", "RCD_mA",
           "判定", "判定说明", "关联意见", "需核实", "证据说明"]
    data = [[r.get(c, "") for c in hdr] for r in results]
    sheet(ws3, hdr, data, [12, 6, 16, 22, 10, 16, 8, 16, 8, 6, 26, 8, 20, 9, 10, 12, 10, 12, 10, 12, 8,
                           10, 46, 10, 10, 50], states=(21, 22))

    # 问题清单
    ws4 = wb.create_sheet("问题清单")
    data = [[r.get("图框", ""), r.get("电箱编号", ""), r.get("回路编号", ""), r.get("开关", ""),
             r.get("线缆规格", ""), r["判定"], r["判定说明"], r.get("证据说明", "")]
            for r in results if r["判定"] in ("FAIL", "BLOCKED", "UNREADABLE")]
    sheet(ws4, ["图框", "电箱编号", "回路编号", "开关", "线缆规格", "判定", "判定说明", "证据说明"],
          data, [6, 16, 10, 16, 26, 10, 50, 50], states=(5, 6))

    # 规则说明
    ws5 = wb.create_sheet("规则说明")
    sheet(ws5, ["规则", "名称", "触发判定", "说明"], [list(x) for x in RULES], [6, 20, 12, 80])
    wb.save(path)


def main() -> int:
    ap = argparse.ArgumentParser(description="配电系统图逐电箱逐回路确定性校核")
    ap.add_argument("--in", dest="inp", default="", help="配电系统图-电箱回路清单.csv")
    ap.add_argument("--out-dir", default="", help="输出目录（默认与输入同目录）")
    ap.add_argument("--self-test", action="store_true", help="用合成清单做正/负例自测")
    args = ap.parse_args()

    if args.self_test:
        return self_test()

    src = Path(args.inp)
    if not src.is_file():
        print(f"错误：找不到清单 {src}", file=sys.stderr)
        return 2
    rows = list(csv.DictReader(src.open(encoding="utf-8-sig")))
    if not rows:
        print("错误：清单为空", file=sys.stderr)
        return 2
    missing_cols = [c for c in COLUMNS if c not in rows[0]]
    if missing_cols:
        print(f"错误：清单缺列 {missing_cols}（对照 assets/配电系统图-电箱回路清单-模板.csv）", file=sys.stderr)
        return 2

    results, hits_all = [], Counter()
    for r in rows:
        st, why, hits = eval_row(r)
        for h in hits:
            hits_all[h] += 1
        rr = dict(r)
        rr["判定"], rr["判定说明"] = st, why
        results.append(rr)

    box_issues, box_hits = check_boxes(rows)
    for h in box_hits:
        hits_all[h] += 1
    if box_issues:
        note = "；".join(box_issues)
        for r in results:
            if r["判定"] != "FAIL" and "进线 In=" in note and f"电箱{r.get('电箱编号','')}" in note:
                r["判定"] = "FAIL"
                r["判定说明"] = "FAIL R11 " + note

    dist = {s: 0 for s in SIX_STATES}
    for r in results:
        dist[r["判定"]] = dist.get(r["判定"], 0) + 1

    out_dir = Path(args.out_dir) if args.out_dir else src.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    summary = {
        "清单": src.name, "生成时间": stamp, "电箱数": len({(r.get("图框", ""), r.get("电箱编号", "")) for r in results}),
        "回路行数": len(results), "判定分布": dist, "规则命中": dict(sorted(hits_all.items())),
        "进线开关校核问题": box_issues,
        "说明": "未给修正后载流量Iz的回路判BLOCKED（须核原表）；备用/进线候选判N/A；示例表不作依据",
    }

    # 判定/判定说明是机填列：写回清单（仅在列与 COLUMNS 完全一致时），G9 闸门读清单即可对账
    if list(rows[0].keys()) == COLUMNS:
        with src.open("w", encoding="utf-8-sig", newline="") as fp:
            w = csv.DictWriter(fp, fieldnames=COLUMNS)
            w.writeheader()
            w.writerows(results)

    (out_dir / "回路级核查汇总.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out_dir / "逐电箱逐回路核查结果.csv").open("w", encoding="utf-8-sig", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(results)

    md = ["# 逐电箱逐回路核查（配电系统图）", "",
          f"> 清单：`{src.name}`；{stamp}；由 `scripts/check_panel_circuits.py` 确定性生成，禁止手改统计。", "",
          "## 一、判定分布", "",
          "| 行数（候选/清单） | PASS | FAIL | BLOCKED | UNREADABLE | N/A | NOT_RUN | 电箱数 |",
          "| --- | --- | --- | --- | --- | --- | --- | --- |",
          f"| {len(results)} | {dist['PASS']} | {dist['FAIL']} | {dist['BLOCKED']} | {dist['UNREADABLE']} | {dist['N/A']} | {dist['NOT_RUN']} | {summary['电箱数']} |",
          "", "> 未给修正后载流量 Iz 的回路一律 BLOCKED（不得当符合）；备用/进线候选 N/A。", "",
          "## 二、规则命中", "",
          "| 规则 | 名称 | 命中行数 |", "| --- | --- | --- |"]
    for code, name, _, _ in RULES:
        md.append(f"| {code} | {name} | {hits_all.get(code, 0)} |")
    if box_issues:
        md += ["", "## 三、电箱进线校核问题（R11）", ""] + [f"- {x}" for x in box_issues]
    md += ["", "## 四、产物", "",
           "- `逐电箱逐回路核查表.xlsx`（汇总 / 判定说明 / 回路明细 / 问题清单 / 规则说明）",
           "- `逐电箱逐回路核查结果.csv`（与 xlsx 回路明细同源）",
           "- `回路级核查汇总.json`（G9 闸门读取）", ""]
    (out_dir / "逐电箱逐回路核查.md").write_text("\n".join(md), encoding="utf-8")

    try:
        write_xlsx(out_dir / "逐电箱逐回路核查表.xlsx", results, summary)
    except ImportError:
        print("警告：未安装 openpyxl，仅写 CSV/JSON/MD（xlsx 未生成）", file=sys.stderr)

    print(f"逐电箱逐回路校核：行 {len(results)} / 电箱 {summary['电箱数']} / 判定 {dist}")
    print(f"FAIL {dist['FAIL']}；BLOCKED {dist['BLOCKED']}；PASS {dist['PASS']}；N/A {dist['N/A']}")
    print(f"输出：{out_dir}（判定/判定说明已写回清单 {src.name}）")
    return 0


def self_test() -> int:
    """合成清单自测：正例 PASS / 各规则负例 FAIL / 缺 Iz → BLOCKED。"""
    print("=== check_panel_circuits 自测 ===")
    base = {c: "" for c in COLUMNS}
    base.update({"图号": "DQ-X-01", "图框": "14", "电箱编号": "DP1", "回路编号": "d1", "回路用途": "照明",
                 "相别": "L1L2L3", "开关": "25A/3P", "整定In_A": "25", "极数": "3P",
                 "线缆规格": "ZC-YJV-5×4", "线缆截面_mm2": "4", "敷设方式": "CT.SCE.WC",
                 "负荷Pe_kW": "15", "计算电流Ib_A": "20", "修正后载流量Iz_A": "32", "上级开关In_A": "100"})
    cases = [
        ("正例·全字段通过", base, "PASS"),
        ("负例·缺 Iz → BLOCKED", {**base, "修正后载流量Iz_A": ""}, "BLOCKED"),
        ("负例·Ib>In", {**base, "计算电流Ib_A": "30"}, "FAIL"),
        ("负例·In>Iz", {**base, "修正后载流量Iz_A": "20"}, "FAIL"),
        ("负例·上级≤本级无级差", {**base, "上级开关In_A": "25"}, "FAIL"),
        ("负例·出线>电表", {**base, "电能表额定最大电流_A": "20"}, "FAIL"),
        ("负例·单相配3P", {**base, "相别": "L1"}, "FAIL"),
        ("负例·三相配2P", {**base, "极数": "2P"}, "FAIL"),
        ("正例·备用回路N/A", {**base, "回路用途": "备用"}, "N/A"),
        ("负例·消防过负荷跳闸", {**base, "是否消防回路": "是", "过负荷保护动作": "跳闸"}, "FAIL"),
        ("负例·消防动作未标 → BLOCKED", {**base, "是否消防回路": "是", "过负荷保护动作": ""}, "BLOCKED"),
        ("负例·插座回路缺RCD → BLOCKED", {**base, "回路用途": "插座", "RCD_mA": ""}, "BLOCKED"),
        ("正例·插座回路有RCD", {**base, "回路用途": "插座", "RCD_mA": "30"}, "PASS"),
        ("负例·缺整定 → BLOCKED", {**base, "整定In_A": ""}, "BLOCKED"),
    ]
    ok_n = 0
    for name, row, want in cases:
        st, why, _ = eval_row(row)
        ok = st == want
        ok_n += ok
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: 期望 {want} 实得 {st}")
        if not ok:
            print("   ", why)
    # R11：进线 40A，出线 63A → 检出的问题里应含该箱
    rows2 = [dict(base, 回路用途="进线", 整定In_A="40", RCD_mA=""),
             dict(base, 回路编号="d2", 整定In_A="63")]
    issues, _ = check_boxes(rows2)
    ok = any("DP1" in x for x in issues)
    ok_n += ok
    print(f"[{'PASS' if ok else 'FAIL'}] 负例·进线<出线(R11): {issues}")
    total = len(cases) + 1
    print(f"自测 {ok_n}/{total} PASS")
    return 0 if ok_n == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
