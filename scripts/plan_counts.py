#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""平面图计数口径对账（1.0.32 图纸数字化前置第 5 步）：子集不得大于全集。

分开报：顶层模型空间实体 / 顶层文字实体(TEXT+MTEXT) / 顶层 INSERT / 块实例导出行(含嵌套/阵列)
/ 文字导出行(含块内文字/属性/表格单元，与实体数不同口径) / 属性值条数。逐项断言子集≤全集。

用法：
  python scripts/plan_counts.py --full T23-full.json --instances T23-instances.json \
      --texts T23-texts.json --tag T23 --out 01-计数口径对账.json
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser(description="平面图计数口径对账")
    ap.add_argument("--full", type=Path, required=True, help="inspect --include-entities 导出 JSON")
    ap.add_argument("--instances", type=Path, required=True, help="块实例 JSON")
    ap.add_argument("--texts", type=Path, required=True, help="文字导出 JSON")
    ap.add_argument("--tag", default="DWG")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    f = json.loads(args.full.read_text(encoding="utf-8"))
    f = f.get("inspect", f)
    t = json.loads(args.texts.read_text(encoding="utf-8"))
    tx = (t.get("inspect", {}) or {}).get("texts") or t.get("texts") or []
    ins_d = json.loads(args.instances.read_text(encoding="utf-8"))
    ins = ins_d.get("instances") or ins_d.get("inspect", {}).get("instances", [])

    et = f.get("entity_types", {})
    top_total = f.get("visible_entities", sum(et.values()))
    top_ins = [x for x in ins if len(x.get("insert_handle_path") or []) <= 1]
    top_text = sum(v for k, v in et.items() if k in ("TEXT", "MTEXT"))
    d = {
        "顶层模型空间实体总数": top_total,
        "顶层实体类型分项": et,
        "顶层INSERT实体": et.get("INSERT", 0),
        "块实例导出行数": len(ins),
        "其中顶层块实例(insert_handle_path<=1)": len(top_ins),
        "其中嵌套/阵列块实例": len(ins) - len(top_ins),
        "顶层文字实体(TEXT+MTEXT)": top_text,
        "顶层ATTDEF": et.get("ATTDEF", 0),
        "文字导出行数(展开后，非实体口径)": len(tx),
        "文字展开类型分项": dict(Counter(x.get("type") for x in tx)),
        "文字导出行唯一句柄数": len({x.get("handle") for x in tx}),
        "带属性块实例数": sum(1 for x in ins if x.get("attribs")),
        "属性值总条数": sum(len(x.get("attribs") or {}) for x in ins),
    }
    # 子集≤全集断言
    errs = []
    if top_text > top_total:
        errs.append(f"顶层文字 {top_text} > 顶层实体 {top_total}")
    if et.get("INSERT", 0) > top_total:
        errs.append(f"顶层 INSERT {et.get('INSERT', 0)} > 顶层实体 {top_total}")
    if len(top_ins) > len(ins):
        errs.append("顶层块实例 > 块实例导出行")
    if errs:
        print("[ERROR] 计数口径对账失败：" + "；".join(errs))
        return 1
    if args.out.is_file():
        try:
            prev = json.loads(args.out.read_text(encoding="utf-8"))
        except Exception:
            prev = {}
    else:
        prev = {}
    prev[args.tag] = d
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(prev, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[{args.tag}] 顶层实体 {top_total}｜顶层文字 {top_text}｜顶层INSERT {et.get('INSERT', 0)}｜"
          f"块实例行 {len(ins)}（顶层 {len(top_ins)} + 嵌套 {len(ins)-len(top_ins)}）｜"
          f"文字导出行 {len(tx)}（唯一句柄 {d['文字导出行唯一句柄数']}）｜属性值 {d['属性值总条数']} → {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
