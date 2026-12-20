# -*- coding: utf-8 -*-
"""从 规范主库.csv 自动生成统计并回写文档，避免手工维护数字不同步。

用法：
  python scripts/sync_spec_stats.py          # 检查文档数字是否与CSV一致，不一致报错
  python scripts/sync_spec_stats.py --write  # 自动回写规范库.md 的统计行
"""
import argparse
import csv
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "references" / "data" / "规范主库.csv"
DOC = ROOT / "references" / "规范库.md"

CUR_ORDER = ["现行", "已废止", "待核实", "已被替代", "即将实施"]
CLAUSE_ORDER = ["已核实原文", "已核实官方公告", "仅核实废止关系", "待核原书", "条文号待核", "不适用"]

def stats():
    rows = list(csv.DictReader(MAIN.open(encoding="utf-8-sig")))
    return len(rows), Counter(r.get("规范现行状态", "") for r in rows), Counter(r.get("条文核实状态", "") for r in rows)

def fmt_line(total, cur, clause):
    cur_s = " / ".join(f"{k} {cur.get(k,0)}" for k in CUR_ORDER)
    cl_s = " / ".join(f"{k} {clause.get(k,0)}" for k in CLAUSE_ORDER)
    return (f"统计（由 `scripts/sync_spec_stats.py` 从 CSV 自动生成，勿手改）：规范现行状态 `{cur_s}`；\n"
            f"条文核实状态 `{cl_s}`。")

def current_doc_line(doc):
    # 只匹配"统计（...）：...；"开头到"条文核实状态 `...`。"结束的两行
    m = re.search(r"统计（[^\n]*）：规范现行状态[^\n]*\n条文核实状态[^\n]*。", doc)
    return m.group(0).rstrip("\n") if m else None

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="回写文档统计行")
    args = ap.parse_args()
    total, cur, clause = stats()
    expect = fmt_line(total, cur, clause)
    doc = DOC.read_text(encoding="utf-8")
    curline = current_doc_line(doc)
    # 主库条数行也校验
    total_ok = f"{total} 条去重规范" in doc
    if args.write:
        if curline:
            doc = doc.replace(curline, expect)
        doc = re.sub(r"（UTF-8，\d+ 条去重规范", f"（UTF-8，{total} 条去重规范", doc)
        DOC.write_text(doc, encoding="utf-8")
        print("已回写统计：", expect)
        return 0
    ok = (curline == expect) and total_ok
    print(f"主库 {total} 条 | 现行 {cur.get('现行',0)} / 待核实 {cur.get('待核实',0)} / 已废止 {cur.get('已废止',0)}")
    print(f"条文号待核 {clause.get('条文号待核',0)} | 待核原书 {clause.get('待核原书',0)}")
    if ok:
        print("文档统计与CSV一致")
        return 0
    print("文档统计与CSV不一致：", file=sys.stderr)
    print("  期望：", expect, file=sys.stderr)
    print("  实际：", curline, file=sys.stderr)
    return 1

if __name__ == "__main__":
    raise SystemExit(main())
