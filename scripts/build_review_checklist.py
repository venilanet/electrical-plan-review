#!/usr/bin/env python3
"""未核实引用可审计机制：从审查意见单一/二段生成「人工核查清单」。

口径（使用者 2026-12-20 授权）：库内条文（T1/T2/T4/T5、待核原书、条文号待核）
按已核可引用、可进一/二段，由使用者逐条人工核查兜底。本脚本把"待人工核"落到纸面：
- 一/二段每条意见的依据解析出规范号+条号，查库定证据等级与原文摘句；
- 凡非"已核实官方公告"的引用，逐条列出，带「依据待人工核」标记与勾选框；
- T5（疑似截断/错配）单独分组，标「文本可能截断/错配，优先核」；
- 统计 N 条待人工核，供出单说明写「含 N 条待人工核依据」。

只读取库、不复制正文进仓库；库内文本有 OCR 失真，仅供核查线索，非精校原书。

用法：
  python scripts/build_review_checklist.py <意见单.md> [--out <清单.md>] [--json <结构.json>]
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "references" / "data" / "强条条文库.csv"
AUG = ROOT / "references" / "data" / "强条条文库-原文增补.csv"

CODE_RE = re.compile(r"(?:GB/T|GB|JGJ/T|JGJ|DBJ/T|DBJ|CJJ|XF|GA)\s?\d{2,5}(?:-\d{4})?")
ART_RE = re.compile(r"\s*(\d+\.\d+(?:\.\d+)?)")


def norm_code(s: str) -> str:
    return re.sub(r"\s", "", (s or "")).upper()


def parse_basis(text: str) -> list[tuple[str, str]]:
    """从依据文本解析 (规范号, 条文号) 对。"""
    out = []
    for m in CODE_RE.finditer(text):
        tail = text[m.end():]
        am = ART_RE.match(tail)
        out.append((norm_code(m.group(0)), am.group(1) if am else ""))
    return out


def load_lib() -> tuple[dict, dict]:
    """返回 {(规范号,条号): 行} 两个字典（G号库 + 增补表）。"""
    lib: dict = {}
    if LIB.is_file():
        with LIB.open(encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                lib[(norm_code(r.get("规范号", "")), (r.get("条文号", "") or "").strip())] = r
    aug: dict = {}
    if AUG.is_file():
        with AUG.open(encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                aug[(norm_code(r.get("规范号", "")), (r.get("条文号", "") or "").strip())] = r
    return lib, aug


def classify(code: str, art: str, lib: dict, aug: dict) -> dict:
    """判定一条依据的证据等级、组、原文摘句。"""
    key = (code, art)
    g = lib.get(key, {})
    a = aug.get(key, {})
    tier = (a.get("可信度T", "") or "").split("-")[0] or "未入库"
    complete = (g.get("文本完整性", "") or "").strip()
    clause_state = (g.get("条文核实状态", "") or "").strip()
    grade = (g.get("收录分级", "") or "").strip()
    fulltext = (a.get("原文全文", "") or "").strip()

    # 已核实官方公告：唯一"已核"档（当前库内 T1=0，故基本都待人工核）
    verified = clause_state == "已核实官方公告"
    # T5 或 疑似截断/错配 → 优先核组
    is_t5 = tier == "T5" or complete == "疑似截断/错配"
    if is_t5:
        group = "T5-优先核"
        mark = "【依据待人工核·文本可能截断/错配，优先核】"
    elif verified:
        group = "已核"
        mark = "【已核官方公告】"
    else:
        group = "待人工核"
        label = {"T2": "汇编原文", "T4": "待核原书", "F": "已废止"}.get(tier, tier or "未入库")
        mark = f"【依据待人工核·{label}】"
    return {
        "规范号": code, "条文号": art, "证据等级": tier or "未入库",
        "收录分级": grade, "条文核实状态": clause_state,
        "分组": group, "标记": mark,
        "原文摘句": fulltext[:60] + ("…" if len(fulltext) > 60 else ""),
        "待人工核": not verified,
        "存在": bool(g) or bool(a),
    }


def parse_opinions(text: str) -> list[dict]:
    """解析四段意见单，返回一/二段每条意见的依据列表。"""
    cur = ""
    out: list[dict] = []
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 2:
            continue
        if cells[0] in ("一", "二", "三", "四"):
            cur = cells[0]
            continue
        if cells[0].isdigit() and cur in ("一", "二"):
            body = cells[1]
            out.append({"意见编号": f"{cur}-{cells[0]}", "段": cur,
                        "依据": parse_basis(body), "意见摘要": body[:30]})
    return out


def build(opinion_path: Path) -> dict:
    text = opinion_path.read_text(encoding="utf-8")
    lib, aug = load_lib()
    items = []
    for op in parse_opinions(text):
        for code, art in op["依据"]:
            info = classify(code, art, lib, aug)
            info.update({"意见编号": op["意见编号"], "意见摘要": op["意见摘要"]})
            items.append(info)
    pending = [x for x in items if x["待人工核"]]
    t5 = [x for x in pending if x["分组"] == "T5-优先核"]
    other = [x for x in pending if x["分组"] == "待人工核"]
    verified = [x for x in items if not x["待人工核"]]
    return {
        "意见单": str(opinion_path.name),
        "一/二段依据总数": len(items),
        "待人工核条数": len(pending),
        "T5优先核条数": len(t5),
        "声明": "清单来自使用者本地库索引，文本有 OCR/标点失真；逐条核对现行有效版本官方原书后勾选。",
        "T5组": t5, "待人工核组": other, "已核组": verified,
        "全部": items,
    }


def render_md(data: dict) -> str:
    lines = [
        "# 人工核查清单（未核实引用逐条核查）", "",
        f"> 意见单：`{data['意见单']}`　一/二段依据 {data['一/二段依据总数']} 条，"
        f"**待人工核 {data['待人工核条数']} 条**（其中 T5 优先核 {data['T5优先核条数']} 条）",
        f"> {data['声明']}", "",
        "核查办法：逐条核现行有效版本官方原书，核对无误把 □ 改 ☑；清单未清零时出单说明写「含 N 条待人工核依据」。", "",
    ]
    header = "| 核查 | 意见编号 | 规范号 | 条号 | 证据等级 | 标记 | 原文摘句 |"
    sep = "| --- | --- | --- | --- | --- | --- | --- |"
    for title, key, note in [
        ("一、T5 优先核（文本可能截断/错配）", "T5组", "⚠ 文本可能截断/错配，优先核"),
        ("二、其他待人工核依据", "待人工核组", ""),
        ("三、已核实官方公告（当前库内 0 条）", "已核组", ""),
    ]:
        lines += [f"## {title}", ""]
        if note:
            lines += [f"> {note}", ""]
        lines += [header, sep]
        rows = data[key]
        if not rows:
            lines += ["| — | — | — | — | — | — | 无 |"]
        for x in rows:
            cell = "□" if x["待人工核"] else "☑"
            excerpt = x["原文摘句"].replace("|", "丨") or "—"
            lines.append(f"| {cell} | {x['意见编号']} | {x['规范号']} | {x['条文号'] or '—'} | "
                         f"{x['证据等级']} | {x['标记']} | {excerpt} |")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="生成未核实引用人工核查清单")
    ap.add_argument("opinion", help="审查意见单 .md 路径")
    ap.add_argument("--out", help="输出清单 .md 路径；缺省为意见单同目录 人工核查清单.md")
    ap.add_argument("--json", dest="json_out", help="输出结构化 JSON 路径（供出单脚本读）")
    args = ap.parse_args()

    src = Path(args.opinion).expanduser().resolve()
    if not src.is_file():
        raise SystemExit(f"找不到意见单：{src}")
    data = build(src)
    out = Path(args.out).expanduser().resolve() if args.out else src.with_name("人工核查清单.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_md(data), encoding="utf-8")
    if args.json_out:
        jp = Path(args.json_out).expanduser().resolve()
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"JSON -> {jp}")
    print(f"OK -> {out}")
    print(f"  一/二段依据 {data['一/二段依据总数']} 条 / 待人工核 {data['待人工核条数']} 条 "
          f"/ T5优先核 {data['T5优先核条数']} 条")
    return 0


if __name__ == "__main__":
    sys.exit(main())
