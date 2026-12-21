#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图例说明提取（1.0.32 图纸数字化前置第 2 步）。

按图例表区域 bbox 抽取：符号块（EQUIP 层实例）+ 名称列 + 安装方式列 + 属性 A/B/REMARK/标注。
表格排版为该类图纸标准图例表（左/右两栏，符号列—名称列—安装方式列），列带按 bbox 相对比例定位；
换版式时先渲染裁剪确认，再调 --bbox；抽不准就人工补录，**不得按块名猜设备类型**。

用法：
  python scripts/plan_legend.py --instances T23-instances.json --texts T23-texts.json \
      --bbox="-349597,-2068022,-265597,-2008622" --out 02-图例清单-原始.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

# 参考版式（T23 XF-T02 消防电气图例表 bbox = 84000×59400）上的列带，换算为相对比例
_REF_W, _REF_H = 84000.0, 59400.0
# 列带相对左边界偏移 / 宽
_NAME_L = (46200.0 / _REF_W, 49300.0 / _REF_W)
_INST_L = (50800.0 / _REF_W, 54000.0 / _REF_W)
_NAME_R = (59800.0 / _REF_W, 63000.0 / _REF_W)
_INST_R = (64600.0 / _REF_W, 67800.0 / _REF_W)
_SYMB_L = (44997.0 / _REF_W, 48197.0 / _REF_W)
_SYMB_R = (58800.0 / _REF_W, 61800.0 / _REF_W)


def load_instances(path: Path) -> list[dict]:
    d = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(d, dict) and "instances" in d:
        return d["instances"]
    if isinstance(d, dict) and "inspect" in d and "instances" in d["inspect"]:
        return d["inspect"]["instances"]
    raise SystemExit(f"实例 JSON 结构不符：{path}")


def load_texts(path: Path) -> list[dict]:
    d = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(d, dict) and "inspect" in d:
        return d["inspect"].get("texts", [])
    if isinstance(d, dict) and "texts" in d:
        return d["texts"]
    raise SystemExit(f"文字 JSON 结构不符：{path}")


def rows_of(lst: list[dict], tol: float = 320.0) -> list[list]:
    out: list[list] = []
    for t in sorted(lst, key=lambda a: -a["y"]):
        if out and abs(t["y"] - out[-1][0]) <= tol:
            out[-1][1].append(t)
        else:
            out.append([t["y"], [t]])
    return out


def best_text(cells: list[dict]) -> str:
    cells = sorted(cells, key=lambda t: (-len(t["text"].strip()), t["x"]))
    return cells[0]["text"].strip()


def main() -> int:
    ap = argparse.ArgumentParser(description="图例说明提取（符号块 + 名称 + 安装方式 + 属性）")
    ap.add_argument("--instances", type=Path, required=True)
    ap.add_argument("--texts", type=Path, required=True)
    ap.add_argument("--bbox", required=True, help="图例表 bbox：x0,y0,x1,y1（世界坐标）")
    ap.add_argument("--out", type=Path, required=True, help="输出 图例清单-原始.csv")
    ap.add_argument("--layer-prefix", default="EQUIP", help="图例符号所在图层前缀（默认 EQUIP）")
    args = ap.parse_args()

    x0, y0, x1, y1 = [float(v) for v in args.bbox.split(",")]
    w, h = x1 - x0, y1 - y0
    ins = load_instances(args.instances)
    tx = load_texts(args.texts)
    texts = [t for t in tx if x0 <= t["x"] <= x1 and y0 <= t["y"] <= y1 and (t.get("text") or "").strip()]

    def col_of(t: dict) -> str | None:
        rx = (t["x"] - x0) / w
        if _NAME_L[0] <= rx <= _NAME_L[1]:
            return "L_name"
        if _INST_L[0] <= rx <= _INST_L[1]:
            return "L_install"
        if _NAME_R[0] <= rx <= _NAME_R[1]:
            return "R_name"
        if _INST_R[0] <= rx <= _INST_R[1]:
            return "R_install"
        return None

    cols: dict[str, list[dict]] = defaultdict(list)
    for t in texts:
        c = col_of(t)
        if c:
            cols[c].append(t)
    for c in cols:
        cols[c].sort(key=lambda a: (-a["y"], a["x"]))

    left_names, right_names = rows_of(cols["L_name"]), rows_of(cols["R_name"])
    left_inst, right_inst = rows_of(cols["L_install"]), rows_of(cols["R_install"])

    def find_install(rows: list[list], y: float) -> str:
        c = [r for r in rows if abs(r[0] - y) <= 450]
        c.sort(key=lambda r: abs(r[0] - y))
        return best_text(c[0][1]) if c else ""

    def find_symbol(rlo: float, rhi: float, y: float) -> list[dict]:
        xlo, xhi = x0 + rlo * w, x0 + rhi * w
        c = [x for x in ins if xlo <= x["x"] <= xhi and abs(x["y"] - y) <= 500
             and str(x.get("layer", "")).startswith(args.layer_prefix)]
        c.sort(key=lambda x: (abs(x["y"] - y), abs(x["x"] - (xlo + xhi) / 2)))
        return c

    items: list[dict] = []
    for side, names, insts, srange in [("左", left_names, left_inst, _SYMB_L),
                                       ("右", right_names, right_inst, _SYMB_R)]:
        for y, cells in names:
            nm = best_text(cells)
            if not nm or nm in ("图例", "名称"):
                continue
            syms = find_symbol(srange[0], srange[1], y)
            sym = syms[0] if syms else None
            at = (sym.get("attribs") or {}) if sym else {}
            items.append(dict(
                侧=side, y=round(y), 图例名称=nm, 安装方式=find_install(insts, y),
                符号块=sym["block_name"] if sym else "",
                符号图层=sym["layer"] if sym else "",
                符号x=round(sym["x"]) if sym else "", 符号y=round(sym["y"]) if sym else "",
                属性A=(at.get("A") or "").strip(), 属性B=(at.get("B") or "").strip(),
                属性REMARK=(at.get("REMARK") or "").strip(),
                标注=(at.get("$TEXT$") or "").strip(), 符号数=len(syms),
            ))
    if not items:
        print("[ERROR] 图例区未抽到任何条目（检查 bbox 与图层前缀）", file=sys.stderr)
        return 2
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(items[0].keys()))
        w.writeheader()
        w.writerows(items)
    print(f"图例原始行 {len(items)} 条（左 {len(left_names)} 行 / 右 {len(right_names)} 行）→ {args.out}")
    print(f"  无符号 {sum(1 for it in items if not it['符号块'])} 条（需人工补录或调 bbox）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
