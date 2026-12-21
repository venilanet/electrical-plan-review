# -*- coding: utf-8 -*-
"""按四段式四列表版式，把审查意见单 Markdown 转成可填写的 xlsx。

用法：
    python build_opinion_xlsx.py <意见单.md> [输出.xlsx] [--force] [--no-aigc]

规则：
- 不传输出路径时，写到 md 同目录的同名 .xlsx。
- 目标已存在时默认自动加时间戳（不覆盖）；传 --force 则直接覆盖。
- 默认写入「AI 辅助生成」标识（文档属性 + 出单说明 sheet），--no-aigc 可关闭。
- 保存后自动用 openpyxl 回读，逐格与源 Markdown 比对，不一致直接报错。
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

try:
    import openpyxl
except ImportError:
    print("缺少依赖 openpyxl。请先执行 `pip install -r requirements.txt` 安装依赖后重试；"
          "本脚本不会自动联网安装，以保证不同运行环境版本一致。", file=sys.stderr)
    raise SystemExit(2)

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.worksheet.page import PageMargins

AIGC_NOTE = (
    "本意见单由 AI 辅助生成，须由具备相应资格的审查人员逐条复核、"
    "按所在地规定完成标识与签章后方可使用；不构成法定施工图审查结论。"
)


MAJORS = {"供配电", "照明", "消防配电", "火灾自动报警", "弱电智能化", "防雷接地", "人防", "节能绿建", "机电抗震"}
SECTIONS = {"一", "二", "三", "四"}


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="四段式四列审查意见单 Markdown → 可填写 xlsx")
    ap.add_argument("src", help="意见单 .md 路径")
    ap.add_argument("output", nargs="?", help="输出 .xlsx 路径；缺省为 md 同目录同名")
    ap.add_argument("--force", action="store_true", help="目标已存在时直接覆盖，不加时间戳")
    ap.add_argument("--no-aigc", action="store_true", help="不写入 AI 辅助生成标识")
    ap.add_argument("--no-strict", action="store_true", help="跳过语义校验（禁专业标签/90字/段内序号），仅供历史数据出单")
    ap.add_argument("--checklist-json", help="build_review_checklist.py 产出的 JSON；据此在 xlsx 加人工核查清单 sheet 与出单说明")
    ap.add_argument("--coverage-json", help="build_coverage_summary.py 产出的 JSON；据此在出单说明写覆盖四数与范围受限")
    return ap.parse_args()


def strict_check(body: list[list[str]]) -> None:
    """语义校验：正文禁专业分类标签、≤90字、四段序号连续。失败即 SystemExit。
    2026-12-21 使用者明确要求：正式意见单正文只写「图号：…」，不写【专业】/【供配电】等分类标签；
    专业归属只记入依据明细/台账/逐条核查表。故此处由「必须带标签」改为「带分类标签即报错」。"""
    errors: list[str] = []
    sec_seq: dict[str, list[int]] = {s: [] for s in SECTIONS}
    cur = ""
    for i, r in enumerate(body, start=2):
        a = (r[0] or "").strip()
        if a in SECTIONS:
            cur = a
            continue
        if not a.isdigit():
            continue
        text = (r[1] or "").strip()
        if text == "无":
            continue
        # 正式意见单正文不得出现专业分类标签（【供配电】/【照明】…）
        tags = re.findall(r"【([^】]+)】", text)
        bad = [t for t in tags if t in MAJORS]
        if bad:
            errors.append(f"第{i}行出现专业分类标签 {bad}；正式意见单不写专业标签，专业记入依据明细/台账")
        # ≤90字
        if len(text) > 90:
            errors.append(f"第{i}行 {len(text)} 字 > 90")
        if cur:
            sec_seq[cur].append(int(a))
    for sec, seqs in sec_seq.items():
        if seqs and seqs != list(range(1, len(seqs) + 1)):
            errors.append(f"第{sec}段序号不连续：{seqs}")
    if errors:
        raise SystemExit("语义校验未通过（--no-strict 可跳过，仅供历史数据）：\n  " + "\n  ".join(errors[:20]))


def xl_color(css_hex: str) -> str:
    value = css_hex.removeprefix("#").upper()
    if len(value) != 6:
        raise ValueError(f"Expected #RRGGBB, got: {css_hex}")
    return "FF" + value


XL_BLACK = xl_color("#000000")
XL_WHITE = xl_color("#FFFFFF")


def parse_markdown(text: str) -> tuple[str, list[str], list[list[str]], list[tuple[str, str]]]:
    lines = text.splitlines()
    sheet_title = lines[0].lstrip("# ").strip() or "电气专业审查意见单"

    table_rows: list[list[str]] = []
    notes: list[tuple[str, str]] = []
    in_notes = False
    for line in lines:
        if line.startswith("## 出单说明"):
            in_notes = True
            continue
        if in_notes:
            m = re.match(r"^-\s+\*\*(.+?)\*\*[：:]\s*(.*)$", line.strip())
            if m:
                notes.append((m.group(1).strip(),
                              m.group(2).replace("**", "").replace("`", "").strip()))
            continue
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if all(re.fullmatch(r":?-{3,}:?", c) for c in cells if c):
            continue
        table_rows.append(cells)

    if not table_rows:
        raise SystemExit("源 Markdown 里没有找到四列表格")
    header, body = table_rows[0], table_rows[1:]
    if len(header) != 4 or any(len(r) != 4 for r in body):
        bad = [i + 2 for i, r in enumerate(body) if len(r) != 4]
        raise SystemExit(f"意见单表格列数不是 4（表头 {len(header)} 列，异常数据行 {bad}），请核对源 md")
    return sheet_title, header, body, notes


def load_json_data(path: str | None, kind: str = "JSON") -> dict | None:
    if not path:
        return None
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise SystemExit(f"找不到{kind}：{p}")
    import json
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SystemExit(f"{kind}格式不符（须为对象）：{p}")
    return data


def build(src: Path, output: Path, *, aigc: bool, strict: bool = True,
          checklist: dict | None = None, coverage: dict | None = None) -> tuple[list[list[str]], Path]:
    text = src.read_text(encoding="utf-8")
    sheet_title, header, body, notes = parse_markdown(text)
    if strict:
        strict_check(body)

    if coverage is not None:
        notes.append(("覆盖四数", coverage.get("出单说明", "覆盖统计缺失")))
        pw = coverage.get("平面类五数")
        if isinstance(pw, dict):
            nr = pw.get("未覆盖(NOT_RUN)", 0)
            notes.append(("平面类五数",
                          f"平面类强条：适用 {pw.get('平面类强条适用数', 0)} 条 / "
                          f"已审(PASS+FAIL) {pw.get('已审数(PASS+FAIL)', 0)} / 未覆盖 {nr} / "
                          f"BLOCKED {pw.get('BLOCKED', 0)} / N/A {pw.get('N/A', 0)}"
                          + ("；平面范围受限（平面类未覆盖>0）" if nr else "")))
    if checklist is not None:
        n = checklist.get("待人工核条数", 0)
        t5 = checklist.get("T5优先核条数", 0)
        extra = f"含 {n} 条待人工核依据" + (f"（其中 T5 优先核 {t5} 条）" if t5 else "")
        notes.append(("人工核查", extra + "；见「人工核查清单」sheet，逐条核对官方原书后勾选"))
    if aigc:
        notes.append(("生成方式", "AI 辅助生成（须人工复核）"))
        notes.append(("免责声明", AIGC_NOTE))

    thin = Side(style="thin", color=XL_BLACK)
    medium = Side(style="medium", color=XL_BLACK)
    FONT_BODY = Font(name="宋体", size=10.5, color=XL_BLACK)
    FONT_BOLD = Font(name="宋体", size=10.5, bold=True, color=XL_BLACK)
    FONT_HEAD = Font(name="宋体", size=11, bold=True, color=XL_BLACK)
    FONT_TITLE = Font(name="黑体", size=18, bold=True, color=XL_BLACK)

    wb = Workbook()
    wb.properties.title = sheet_title
    wb.properties.subject = "建筑电气施工图审查意见单"
    if aigc:
        wb.properties.keywords = "AI辅助生成;须人工复核;建筑电气;审查意见单"
        wb.properties.description = AIGC_NOTE
    ws = wb.active
    ws.title = "审查意见单"
    ws.sheet_properties.tabColor = XL_WHITE

    TITLE_ROW, HEAD_ROW, DATA_START, LAST_COL = 1, 2, 3, 4
    DATA_END = DATA_START + len(body) - 1

    ws.merge_cells(start_row=TITLE_ROW, start_column=1, end_row=TITLE_ROW, end_column=LAST_COL)
    tc = ws.cell(TITLE_ROW, 1, sheet_title)
    tc.font = FONT_TITLE
    tc.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[TITLE_ROW].height = 34

    for c, name in enumerate(header, 1):
        cell = ws.cell(HEAD_ROW, c, name)
        cell.font = FONT_HEAD
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = Border(left=thin, right=thin, top=medium, bottom=medium)
    ws.row_dimensions[HEAD_ROW].height = 30

    category_rows: list[int] = []
    for i, row in enumerate(body):
        r = DATA_START + i
        is_cat = row[0] in ("一", "二", "三", "四")
        if is_cat:
            category_rows.append(r)
        for c, raw in enumerate(row, 1):
            val: object = raw
            if not is_cat and c == 1 and raw.isdigit():
                val = int(raw)
            cell = ws.cell(r, c, val if val != "" else None)
            cell.font = FONT_BOLD if is_cat else FONT_BODY
            top_side = medium if (is_cat or r == DATA_START) else thin
            cell.border = Border(left=thin, right=thin, top=top_side, bottom=thin)
            if c == 1:
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            else:
                cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)

    for c in range(1, LAST_COL + 1):
        cell = ws.cell(DATA_END, c)
        cell.border = Border(left=thin, right=thin, top=cell.border.top, bottom=medium)

    for col, width in {"A": 8, "B": 96, "C": 30, "D": 26}.items():
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "B3"
    ws.sheet_view.showGridLines = False
    ws.print_area = f"A1:D{DATA_END}"
    ws.print_title_rows = f"{TITLE_ROW}:{HEAD_ROW}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A3
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.page_margins = PageMargins(left=0.3, right=0.3, top=0.5, bottom=0.5,
                                  header=0.2, footer=0.2)
    ws.print_options.horizontalCentered = True
    ws.oddFooter.center.text = "第 &P 页 / 共 &N 页"
    ws.oddFooter.center.size = 9

    # 第二张表：出单说明（非意见单正文）
    ns = wb.create_sheet("出单说明")
    ns.merge_cells("A1:B1")
    nc = ns["A1"]
    nc.value = "出单说明（非意见单正文）"
    nc.font = FONT_TITLE
    nc.alignment = Alignment(horizontal="center", vertical="center")
    ns.row_dimensions[1].height = 32
    for c, name in enumerate(("项目", "内容"), 1):
        cell = ns.cell(2, c, name)
        cell.font = FONT_HEAD
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for i, (key, val) in enumerate(notes, 3):
        kc, vc = ns.cell(i, 1, key), ns.cell(i, 2, val)
        kc.font, vc.font = FONT_BOLD, FONT_BODY
        kc.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
        vc.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
        kc.border = vc.border = Border(left=thin, right=thin, top=thin, bottom=thin)
    ns.column_dimensions["A"].width = 20
    ns.column_dimensions["B"].width = 110
    ns.freeze_panes = "A3"
    ns.sheet_view.showGridLines = False
    ns.page_setup.orientation = "landscape"
    ns.sheet_properties.pageSetUpPr.fitToPage = True
    ns.page_setup.fitToWidth = 1
    ns.page_setup.fitToHeight = 0
    ns.print_area = f"A1:B{max(2, 2 + len(notes))}"

    # 第三张表：人工核查清单（未核实引用逐条核查；T5 单独分组）
    if checklist is not None:
        cs = wb.create_sheet("人工核查清单")
        cs.merge_cells("A1:G1")
        c0 = cs["A1"]
        c0.value = (f"人工核查清单 · 一/二段依据 {checklist.get('一/二段依据总数',0)} 条 / "
                    f"待人工核 {checklist.get('待人工核条数',0)} 条 / T5 优先核 {checklist.get('T5优先核条数',0)} 条")
        c0.font = FONT_TITLE
        c0.alignment = Alignment(horizontal="center", vertical="center")
        cs.row_dimensions[1].height = 30
        hdrs = ("核查", "意见编号", "规范号", "条号", "证据等级", "标记", "原文摘句")
        for c, name in enumerate(hdrs, 1):
            cell = cs.cell(2, c, name)
            cell.font = FONT_HEAD
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = Border(left=thin, right=thin, top=thin, bottom=thin)
        r = 3
        for title, key in [("T5 优先核（文本可能截断/错配）", "T5组"),
                           ("其他待人工核依据", "待人工核组"),
                           ("已核实官方公告", "已核组")]:
            cs.merge_cells(start_row=r, start_column=1, end_row=r, end_column=7)
            gc = cs.cell(r, 1, title)
            gc.font = FONT_BOLD
            gc.alignment = Alignment(horizontal="left", vertical="center")
            r += 1
            rows = checklist.get(key, [])
            if not rows:
                for c, val in enumerate(("—", "—", "—", "—", "—", "—", "无"), 1):
                    cs.cell(r, c, val)
                r += 1
            for x in rows:
                vals = ("□" if x.get("待人工核") else "☑", x.get("意见编号", ""),
                        x.get("规范号", ""), x.get("条文号", "") or "—",
                        x.get("证据等级", ""), x.get("标记", ""), x.get("原文摘句", "") or "—")
                for c, val in enumerate(vals, 1):
                    cell = cs.cell(r, c, val)
                    cell.font = FONT_BODY
                    cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
                    cell.border = Border(left=thin, right=thin, top=thin, bottom=thin)
                r += 1
        for col, w in {"A": 6, "B": 10, "C": 18, "D": 10, "E": 10, "F": 34, "G": 70}.items():
            cs.column_dimensions[col].width = w
        cs.freeze_panes = "A3"
        cs.sheet_view.showGridLines = False

    output.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output))
    return body, output


def verify(output: Path, header: list[str], body: list[list[str]]) -> None:
    """回读 xlsx，逐格与源 md 比对，并校验四段序号各自连续。"""
    wb = openpyxl.load_workbook(str(output), data_only=True)
    ws = wb["审查意见单"]
    for c, name in enumerate(header, 1):
        got = ws.cell(2, c).value
        if got != name:
            raise SystemExit(f"回读失败：表头第 {c} 列为 {got!r}，应为 {name!r}")
    for i, row in enumerate(body, 3):
        for c, raw in enumerate(row, 1):
            expect: object = raw
            if c == 1 and raw.isdigit():
                expect = int(raw)
            elif raw == "":
                expect = None
            got = ws.cell(i, c).value
            if got != expect:
                raise SystemExit(f"回读失败：{ws.title}!{ws.cell(i, c).coordinate} "
                                 f"为 {got!r}，应为 {expect!r}")
    # 四段序号连续性
    seg = ""
    seq = 0
    for row in body:
        if row[0] in ("一", "二", "三", "四"):
            seg, seq = row[0], 0
            continue
        if row[0].isdigit():
            seq += 1
            if int(row[0]) != seq:
                raise SystemExit(f"回读失败：{seg} 段序号不连续，应为 {seq}，实为 {row[0]}")
    print(f"回读校验通过：{len(body)} 行 × 4 列，四段序号各自连续")


def main() -> int:
    args = parse_args()
    src = Path(args.src).expanduser().resolve()
    if not src.is_file():
        raise SystemExit(f"找不到源意见单：{src}")
    output = (Path(args.output).expanduser().resolve() if args.output
              else src.with_suffix(".xlsx"))
    if output.exists() and not args.force:
        output = output.with_name(output.stem + "_" +
                                  datetime.now().strftime("%Y%m%d_%H%M%S") + ".xlsx")
        print(f"目标已存在且未指定 --force，改写到：{output.name}")

    text = src.read_text(encoding="utf-8")
    _, header, body, _ = parse_markdown(text)
    checklist = load_json_data(args.checklist_json, "人工核查清单 JSON")
    coverage = load_json_data(args.coverage_json, "覆盖四数 JSON")
    build(src, output, aigc=not args.no_aigc, strict=not args.no_strict,
          checklist=checklist, coverage=coverage)
    verify(output, header, body)
    print(f"OK -> {output}")
    print(f"  主表：标题行 1 / 表头行 2 / 数据 3-{2 + len(body)}（{len(body)} 行）")
    if not args.no_aigc:
        print("  已写入 AI 辅助生成标识（文档属性 + 出单说明）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
