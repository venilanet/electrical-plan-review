#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图框逐框拆（1.0.32 图纸数字化前置第 1 步）。

不用 inspect.frame_count（实测只识别 1 个外框，失真）；改用
图框块实例（大尺寸块，自动识别 + 默认两种规格）+ 图签层图号/图名文字逐框拆。
产出 图框清单.csv：图号,图名,图框块,xmin,ymin,xmax,ymax,宽,高,图名候选

用法：
  python scripts/plan_sheets.py --instances T23-instances.json --texts T23-texts.json --out 01-图框清单-T23.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

FRAME_BLOCKS_DEFAULT = ("A$C7045042A", "A$C6F756098")
DNO_RE = re.compile(r"[A-Z]{1,4}[A-Z0-9]*-?[A-Z]?-?\d{1,3}(?:-\d+)?$")
TITLE_KEYS = ("图", "系统", "说明", "表", "目录", "大样", "技术要求")


def load_instances(path: Path) -> list[dict]:
    d = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(d, dict) and "instances" in d:
        return d["instances"]
    if isinstance(d, dict) and "inspect" in d and "instances" in d["inspect"]:
        return d["inspect"]["instances"]
    raise SystemExit(f"实例 JSON 结构不符（需含 instances）：{path}")


def load_texts(path: Path) -> list[dict]:
    d = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(d, dict) and "inspect" in d:
        return d["inspect"].get("texts", [])
    if isinstance(d, dict) and "texts" in d:
        return d["texts"]
    raise SystemExit(f"文字 JSON 结构不符（需含 inspect.texts）：{path}")


def auto_frame_blocks(ins: list[dict]) -> list[str]:
    """自动候选图框块：顶层大块、长宽比 1.30~1.55（A 系列图幅）、宽≥80000、出现≥3 次。"""
    c: Counter = Counter()
    for x in ins:
        b = x.get("bbox") or [0, 0, 0, 0]
        w, h = b[2] - b[0], b[3] - b[1]
        if len(x.get("insert_handle_path") or []) <= 1 and w >= 80000 and h > 0 and 1.30 <= w / h <= 1.55:
            c[x.get("block_name", "")] += 1
    return [k for k, v in c.items() if v >= 3]


def extract(ins: list[dict], tx: list[dict], frame_blocks: tuple[str, ...],
            dno_layer: str = "E-文字") -> list[dict]:
    fr = sorted([x for x in ins if x.get("block_name") in frame_blocks],
                key=lambda a: (-a["bbox"][3], a["bbox"][0]))
    rows: list[dict] = []
    for x in fr:
        x0, y0, x1, y1 = x["bbox"]
        inside = [t for t in tx if x0 <= t["x"] <= x1 and y0 <= t["y"] <= y1
                  and (t.get("text") or "").strip()]
        dn_c = [t for t in inside if t.get("layer") == dno_layer
                and DNO_RE.fullmatch(t["text"].strip())]
        dno = dn_c[0]["text"].strip() if dn_c else ""
        band = [t for t in inside if t.get("layer") == dno_layer
                and t["y"] < y0 + 0.12 * (y1 - y0)
                and 2 <= len(t["text"].strip()) <= 35
                and any(k in t["text"] for k in TITLE_KEYS)
                and t["text"].strip() != dno]
        titles: list[str] = []
        for t in sorted(band, key=lambda a: (-(a.get("height") or 0), -a["y"], a["x"])):
            s = t["text"].strip()
            if not re.match(r"^[\d一二三四五六七八九十]+[）、.]", s) and s not in titles:
                titles.append(s)
        best = ""
        for s in titles[:6]:
            if len(s) > len(best):
                best = s
        titles = [best] + [s for s in titles if s != best] if best else titles
        rows.append(dict(
            图号=dno, 图名=titles[0] if titles else "", 图框块=x["block_name"],
            xmin=round(x0), ymin=round(y0), xmax=round(x1), ymax=round(y1),
            宽=round(x1 - x0), 高=round(y1 - y0), 图名候选=" | ".join(titles[:4]),
        ))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description="图框逐框拆（图名文字 + 图框块定位）")
    ap.add_argument("--instances", type=Path, required=True, help="块实例 JSON（query --instances --limit 0）")
    ap.add_argument("--texts", type=Path, required=True, help="全量文字 JSON（inspect --include-entities 或 --max-texts）")
    ap.add_argument("--out", type=Path, required=True, help="输出 图框清单.csv")
    ap.add_argument("--frame-blocks", default="", help="逗号分隔图框块名；缺省用默认两种图框块规格（自制图框请显式指定）")
    ap.add_argument("--auto-blocks", action="store_true", help="自动识别图框块（顶层大块+长宽比过滤），与默认规格合并")
    ap.add_argument("--dno-layer", default="E-文字", help="图签文字所在图层（图号/图名）")
    args = ap.parse_args()

    ins = load_instances(args.instances)
    tx = load_texts(args.texts)
    if args.frame_blocks:
        blocks = tuple(b.strip() for b in args.frame_blocks.split(",") if b.strip())
    elif args.auto_blocks:
        blocks = tuple(dict.fromkeys(list(auto_frame_blocks(ins)) + list(FRAME_BLOCKS_DEFAULT)))
    else:
        blocks = tuple(FRAME_BLOCKS_DEFAULT)
    rows = extract(ins, tx, blocks, args.dno_layer)
    if not rows:
        print("[ERROR] 未定位到任何图框块（--frame-blocks 指定或检查实例 JSON）", file=sys.stderr)
        return 2
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    no_dno = sum(1 for r in rows if not r["图号"])
    no_title = sum(1 for r in rows if not r["图名"])
    print(f"图框 {len(rows)} 框 → {args.out}")
    print(f"  缺图号 {no_dno} 框 / 缺图名 {no_title} 框（图框块：{', '.join(blocks)}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
