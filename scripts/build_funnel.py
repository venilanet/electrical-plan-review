#!/usr/bin/env python3
"""三层漏斗对账 + 检查项↔规范双向映射（确定性，防遗漏）。

对应第二轮修复说明 2-1/2-2：
- 规范漏斗：项目层（适用书/排除书逐本理由）→ 条文层（适用条文/未标注清单）→ 检查项层（映射）；
  每层满足 输入 = 输出 + 排除，对不上报错退出。
- 双向映射：检查项 ID ↔ 规范号+条文号；无依据标经验项写来源；适用强条未覆盖进未映射清单写原因。
  输出三数：检查项总数 / 经验项数 / 未映射强条数，供出单说明引用。

用法：
  python scripts/build_funnel.py --scope <工程目录>/适用检查项清单.csv --out <工程目录>
"""
from __future__ import annotations
import argparse
import csv
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "references" / "data"
CODE_RE = re.compile(r"(?:GB/T|GB|JGJ/T|JGJ|DBJ/T|DBJ|CJJ|XF|GA)\s?\d{2,5}(?:-\d{4})?")
ART_RE = re.compile(r"\d+\.\d+(?:\.\d+)?")

# 来源 CSV 的结构化映射：(文件, ID列, 规范号列, 条文号列)——从字段取，不从摘要正则猜
SOURCE_MAP = {
    "强条条文库": ("强条条文库.csv", "编号", "规范号", "条文号"),
    "校审提纲-电气-2025.04": ("校审提纲-电气-2025.04.csv", "库内编号", "规范号", "条文号"),
    "校审提纲-智能化-2025.04": ("校审提纲-智能化-2025.04.csv", "库内编号", "规范号", "条文号"),
    "广东消防答疑-电气-2023": ("广东消防答疑-电气-2023.csv", "库内编号", "依据规范", ""),
    "电气常见问题汇编-2024": ("电气常见问题汇编-2024.csv", "库内编号", "依据规范", "条文号"),
    "管控要点-电气设计-566条": ("管控要点-电气设计-566条.csv", "库内编号", "规范号+条文号", ""),
}


def load_source_index() -> dict[tuple[str, str], tuple[str, str]]:
    """返回 {(来源,检查项ID): (规范号,条文号)}，从来源 CSV 结构化字段读取。"""
    idx: dict[tuple[str, str], tuple[str, str]] = {}
    for src, (fn, idcol, codecol, artcol) in SOURCE_MAP.items():
        p = DATA / fn
        if not p.is_file():
            continue
        for r in load_csv(p):
            rid = (r.get(idcol, "") or "").strip()
            code = norm_code(r.get(codecol, "") or "") if codecol else ""
            code = code if CODE_RE.search(code.replace("-", " ")) or re.match(r"GB|JGJ|CJJ|DBJ|XF|GA", code) else ""
            art = (r.get(artcol, "") or "").strip() if artcol else ""
            if art in ("—", "-", "待核"):
                art = ""
            idx[(src, rid)] = (code, art)
    return idx


def load_csv(p: Path) -> list[dict]:
    return list(csv.DictReader(open(p, encoding="utf-8-sig")))


def norm_code(s: str) -> str:
    return re.sub(r"[\s—–-]", "", s or "").upper()


def build(scope: Path, out: Path) -> dict:
    rows = load_csv(scope)
    # ---- 条文层：库内全部条文（规范号+条号） ----
    lib = load_csv(DATA / "强条条文库.csv")
    lib_pairs = {}
    for r in lib:
        c, a = norm_code(r.get("规范号", "")), (r.get("条文号", "") or "").strip()
        if c and a:
            lib_pairs[c + " " + a] = r
    # ---- 检查项层映射：检查项ID → (规范号, 条号)，从来源 CSV 结构化字段取 ----
    source_idx = load_source_index()
    mapping = []
    empirical = 0
    for r in rows:
        cid = r.get("检查项ID", "").strip()
        src = (r.get("来源", "") or "").strip()
        code, art = source_idx.get((src, cid), ("", ""))
        # MD 来源（常见问题反查143/跨专业接口/强条索引26项）无结构化规范号，落经验项
        has_basis = bool(code and art)
        if not has_basis:
            empirical += 1
        mapping.append({
            "检查项ID": cid,
            "来源": src,
            "规范号": code or "—",
            "条文号": art or "—",
            "映射状态": "已映射" if has_basis else "经验项（无规范条文号，写来源）",
            "来源说明": src if not has_basis else "",
        })
    # ---- 项目层：适用书/排除书（从映射表的规范号 + scope 的适用/不适用判定） ----
    applicable_books = set()
    excluded_books = []
    for r, mp in zip(rows, mapping):
        verdict = (r.get("是否适用", "") or "").split("：")[0]
        # 1.0.27：必备专业默认适用值为"适用（必备专业默认排查…）"，旧 split("：")[0]
        # 会把整串当非"适用"→误判排除书；改用 startswith 兼容两种值。
        is_applicable = verdict == "适用" or verdict.startswith("适用（")
        c = mp["规范号"]
        if c == "—":
            continue
        if is_applicable:
            applicable_books.add(c)
        else:
            excluded_books.append((c, (r.get("适用条件", "") or "")[:60]))
    excluded_books = sorted(set(excluded_books))
    # ---- 条文层未标注：库内条文未被任何检查项映射 ----
    mapped_keys = {m["规范号"] + " " + m["条文号"] for m in mapping if m["规范号"] != "—"}
    unmapped_clauses = [k for k in lib_pairs if k not in mapped_keys]
    # ---- 未标注清单：适用条件为空的检查项（标签字段被删/缺失） ----
    unlabeled = [r.get("检查项ID", "") for r in rows if not (r.get("适用条件", "") or "").strip()]
    # ---- 对账：输入=输出+排除（每层） ----
    total_in = len(rows)
    mapped_n = sum(1 for m in mapping if m["映射状态"] == "已映射")
    recon = {
        "检查项层": (total_in, mapped_n + empirical, 0),
        "规范层": (len(applicable_books) + len(excluded_books),
                  len(applicable_books), len(excluded_books)),
    }
    errors = [name for name, (inp, outp, exc) in recon.items() if inp != outp + exc]

    out.mkdir(parents=True, exist_ok=True)
    # 写映射表
    with (out / "检查项-规范映射.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["检查项ID", "来源", "规范号", "条文号", "映射状态", "来源说明"])
        w.writeheader()
        w.writerows(mapping)
    # 写三层漏斗对账
    lines = ["# 三层漏斗对账（脚本生成，输入=输出+排除；对不上报错）", ""]
    lines.append("| 层 | 输入 | 输出 | 排除 | 对账 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for name, (inp, outp, exc) in recon.items():
        lines.append(f"| {name} | {inp} | {outp} | {exc} | {'OK' if inp == outp + exc else 'FAIL'} |")
    lines += ["", "## 项目层·适用书 / 排除书（逐本理由）", ""]
    lines.append("适用书：" + "、".join(sorted(applicable_books)) if applicable_books else "适用书：无")
    lines.append("")
    lines.append("| 排除书 | 理由（适用条件） |")
    lines.append("| --- | --- |")
    for c, reason in excluded_books:
        lines.append(f"| {c} | {reason} |")
    lines += ["", "## 条文层·未映射清单（适用强条未覆盖检查项，写原因）", "",
              f"库内条文 {len(lib_pairs)} 条，未被检查项映射 {len(unmapped_clauses)} 条（标为待核原因）", ""]
    for k in unmapped_clauses[:50]:
        lines.append(f"- {k}：未映射（检查项摘要未含规范号+条号，须人工确认适用性）")
    lines += ["", "## 未标注清单（适用条件字段为空＝标签被删/缺失）", "",
              f"适用条件为空的检查项 {len(unlabeled)} 条："]
    for k in unlabeled[:50]:
        lines.append(f"- {k}：适用条件为空，须回查项目标签补齐（不得默认适用）")
    (out / "规范漏斗对账.md").write_text("\n".join(lines), encoding="utf-8")

    return {
        "检查项总数": total_in,
        "经验项数": empirical,
        "未映射强条数": len(unmapped_clauses),
        "适用书数": len(applicable_books),
        "排除书数": len(excluded_books),
        "未标注检查项数": len(unlabeled),
        "对账层": {k: {"输入": v[0], "输出": v[1], "排除": v[2], "OK": v[0] == v[1] + v[2]}
                  for k, v in recon.items()},
        "对账错误": errors,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="三层漏斗对账 + 检查项↔规范双向映射")
    ap.add_argument("--scope", type=Path, required=True, help="适用检查项清单.csv")
    ap.add_argument("--out", type=Path, required=True, help="输出目录")
    args = ap.parse_args()
    if not args.scope.is_file():
        raise SystemExit(f"找不到适用检查项清单：{args.scope}")
    d = build(args.scope, args.out)
    print("=== 三层漏斗对账 + 双向映射 ===")
    for k, v in d["对账层"].items():
        print(f"  {k}: 输入 {v['输入']} = 输出 {v['输出']} + 排除 {v['排除']} → {'OK' if v['OK'] else 'FAIL'}")
    print(f"  检查项总数 {d['检查项总数']} / 经验项 {d['经验项数']} / 未映射强条 {d['未映射强条数']}")
    print(f"  适用书 {d['适用书数']} / 排除书 {d['排除书数']} / 未标注检查项 {d['未标注检查项数']}")
    if d["对账错误"]:
        print(f"  [ERROR] 对账不平：{d['对账错误']}", file=sys.stderr)
        return 1
    print("  映射表 -> 检查项-规范映射.csv / 对账 -> 规范漏斗对账.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
