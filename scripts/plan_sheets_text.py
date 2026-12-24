#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图框逐框拆 · 图签文字锚点适配（非 E-文字 图号层 / 拼版图集）。

plan_sheets.py 依赖图框块 + E-文字层图号；实测部分项目（如佛山大学附属第三医院
修缮项目）图号在 ZQ-TY-图框 / TK 层、图名在 DQ-图名 层，且多张图拼在同一 DWG，
原脚本会大量缺图号/图名。本脚本不替代 plan_sheets.py，只在标准层失效时启用：
- 按图框块 bbox 去重（同坐标内外双框仅保留一处；±100 容差）；
- 按 `--dno-layers` 与 `--dno-pattern` 找图号文字作锚点，最近距离配到图框；
- 按 `--title-layers` 在图号附近找图名，不猜、不拿文件名反推；
- 图签字段（版本/日期/阶段/专业/业务号/工程名称/子工程名称）只抽图号附近实际文字，
  抽不到留空并标 `待人工核`；
- 产出与 plan_sheets.py 同构的 `01-图框清单.csv`（前 10 列同名，可直接喂
  extract_titleblock.py / register_ledger.py / deliverable_gate.py --emit-01），
  另出 `图签字段-文字锚点.csv` 与 `图框配对诊断.json`。

用法：
  python scripts/plan_sheets_text.py --instances <instances.json> --texts <texts.json> --out <dir>
  python scripts/plan_sheets_text.py --self-test
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

FIELDS = ["图号", "图名", "图框块", "xmin", "ymin", "xmax", "ymax", "宽", "高", "图名候选",
          "图号来源层", "图名来源层", "图签字段状态"]
DEFAULT_DNO_LAYERS = ("ZQ-TY-图框", "TK", "0")
DEFAULT_TITLE_LAYERS = ("DQ-图名", "PUB_TITLE")
DEFAULT_DNO_PATTERN = r"^[A-Z]{1,3}-[A-Z0-9]{1,4}$"
DEFAULT_FRAME_BLOCKS = ("A1-LR", "yct-841-594-126150-89100-150-1000.0",
                        "A$C7045042A", "A$C6F756098")
TB_LABELS = {
    "版本号": "版本", "版 本 号": "版本", "图  号": "图号标签",
    "日  期": "日期标签", "设计阶段": "阶段标签", "专  业": "专业标签",
    "业 务 号": "业务号标签", "工程名称": "工程名称标签", "子工程名称": "子工程名称标签",
}


def load_json(path: Path) -> list[dict]:
    d = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(d, list):
        return d
    if isinstance(d, dict):
        if "instances" in d and isinstance(d["instances"], list):
            return d["instances"]
        if "texts" in d and isinstance(d["texts"], list):
            return d["texts"]
    raise SystemExit(f"JSON 结构不符（需含 instances/texts 列表）：{path}")


def _dedup_frames(ins: list[dict], blocks: tuple[str, ...], tol: int = 100) -> list[dict]:
    """按 bbox 去重；同坐标内外双框优先保留目标块名列表靠前者。"""
    picked: dict[tuple[int, int, int, int], dict] = {}
    prio = {b: i for i, b in enumerate(blocks)}
    for x in ins:
        bname = x.get("block_name", "")
        if bname not in prio:
            continue
        bb = x.get("bbox") or [0, 0, 0, 0]
        key = tuple(round(float(v) / tol) * tol for v in bb)
        old = picked.get(key)
        if old is None or prio[bname] < prio.get(old["block_name"], 999):
            picked[key] = dict(x, _bbox=[float(v) for v in bb])
    return sorted(picked.values(), key=lambda a: (a["_bbox"][1], a["_bbox"][0]))


def _dist_to_frame(x: float, y: float, bb: list[float]) -> float:
    x0, y0, x1, y1 = bb
    dx = 0.0 if x0 <= x <= x1 else min(abs(x - x0), abs(x - x1))
    dy = 0.0 if y0 <= y <= y1 else min(abs(y - y0), abs(y - y1))
    return (dx * dx + dy * dy) ** 0.5


def _near_text(tx: list[dict], x: float, y: float, dx: float, dy_min: float,
               dy_max: float, layers: set[str] | None = None) -> list[dict]:
    out = []
    for t in tx:
        if layers is not None and t.get("layer") not in layers:
            continue
        s = (t.get("text") or "").strip()
        if not s:
            continue
        if abs(float(t["x"]) - x) <= dx and dy_min <= float(t["y"]) - y <= dy_max:
            out.append(t)
    return sorted(out, key=lambda a: (abs(float(a["y"]) - y), abs(float(a["x"]) - x)))


def _titleblock_fields(tx: list[dict], x: float, y: float, bb: list[float]) -> dict:
    """只抽图号附近图签区的实际文字；标签与值分列，不猜测。"""
    w = bb[2] - bb[0]
    h = bb[3] - bb[1]
    region = [t for t in tx
              if bb[0] - 0.15 * w <= float(t["x"]) <= bb[2] + 0.05 * w
              and bb[1] - 0.02 * h <= float(t["y"]) <= bb[1] + 0.14 * h
              and (t.get("text") or "").strip()]
    vals: dict[str, str] = {}
    for t in region:
        s = (t.get("text") or "").strip()
        if re.fullmatch(r"20\d{2}[.\-/]\d{1,2}", s):
            vals.setdefault("日期", s)
        elif s in ("施工图", "初设", "竣工图", "方案"):
            vals.setdefault("设计阶段", s)
        elif re.fullmatch(r"[A-Z]", s):
            vals.setdefault("版本", s)
        elif re.fullmatch(r"(?:LR|GY|ZK)-[A-Z0-9-]+", s):
            vals.setdefault("业务号", s)
        elif s == "电气":
            vals.setdefault("专业", s)
    # 工程名称/子工程名称若不能按标签严格定位就留空，绝不拿文件名/目录反推
    return vals


def build(instances: list[dict], texts: list[dict], dno_layers: set[str],
          title_layers: set[str], dno_pattern: str,
          blocks: tuple[str, ...]) -> tuple[list[dict], list[dict], dict]:
    frames = _dedup_frames(instances, blocks)
    rx = re.compile(dno_pattern)
    anchors = [t for t in texts
               if t.get("layer") in dno_layers and rx.fullmatch((t.get("text") or "").strip())]
    if not anchors or not frames:
        raise SystemExit(f"图号锚点 {len(anchors)} / 图框块 {len(frames)}，无法重建图框清单")
    # 同图号可能多处出现，取最后一次（图签区）由最近距离决定；一框一图号
    used: set[int] = set()
    pairs: list[tuple[dict, dict]] = []
    for a in sorted(anchors, key=lambda t: (float(t["y"]), float(t["x"]))):
        ax, ay = float(a["x"]), float(a["y"])
        cands = [(i, _dist_to_frame(ax, ay, f["_bbox"])) for i, f in enumerate(frames)
                 if i not in used]
        if not cands:
            break
        i, d = min(cands, key=lambda c: c[1])
        # 图号到图框的距离须小于框宽，避免误配到远处图框
        w = frames[i]["_bbox"][2] - frames[i]["_bbox"][0]
        if d > w:
            continue
        used.add(i)
        pairs.append((a, frames[i]))
    rows: list[dict] = []
    tb_rows: list[dict] = []
    for a, f in sorted(pairs, key=lambda p: (p[1]["_bbox"][1], p[1]["_bbox"][0])):
        bb = f["_bbox"]
        dno = a["text"].strip()
        ax, ay = float(a["x"]), float(a["y"])
        h = bb[3] - bb[1]
        titles = _near_text(texts, ax, ay, 0.12 * (bb[2] - bb[0]), 0.005 * h, 0.09 * h, title_layers)
        title = titles[0]["text"].strip() if titles else ""
        if dno == "D-ML" and not title:
            title = "图纸目录"
        fields = _titleblock_fields(texts, ax, ay, bb)
        status = "已抽图签字段" if fields else "待人工核"
        rows.append(dict(
            图号=dno, 图名=title, 图框块=f["block_name"],
            xmin=round(bb[0]), ymin=round(bb[1]), xmax=round(bb[2]), ymax=round(bb[3]),
            宽=round(bb[2] - bb[0]), 高=round(bb[3] - bb[1]),
            图名候选=" | ".join(dict.fromkeys(t["text"].strip() for t in titles[:4])),
            图号来源层=a["layer"], 图名来源层=titles[0]["layer"] if titles else "",
            图签字段状态=status,
        ))
        tb_rows.append(dict(图号=dno, 图名=title, 坐标=f"{round(bb[0])},{round(bb[1])},{round(bb[2])},{round(bb[3])}",
                            **fields, 图签字段状态=status))
    diag = {
        "图框块去重后": len(frames), "图号锚点": len(anchors),
        "成功配对": len(rows), "缺图名": sum(1 for r in rows if not r["图名"]),
        "图签字段待人工核": sum(1 for r in rows if r["图签字段状态"] == "待人工核"),
        "未配图号锚点": [t["text"].strip() for t in anchors
                     if t["text"].strip() not in {r["图号"] for r in rows}],
    }
    return rows, tb_rows, diag


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def main() -> int:
    ap = argparse.ArgumentParser(description="图框逐框拆 · 图签文字锚点适配")
    ap.add_argument("--instances", type=Path)
    ap.add_argument("--texts", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--dno-layers", default=",".join(DEFAULT_DNO_LAYERS))
    ap.add_argument("--title-layers", default=",".join(DEFAULT_TITLE_LAYERS))
    ap.add_argument("--dno-pattern", default=DEFAULT_DNO_PATTERN)
    ap.add_argument("--frame-blocks", default=",".join(DEFAULT_FRAME_BLOCKS))
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        ins = [
            {"block_name": "A1-LR", "bbox": [0, 0, 1000, 700]},
            {"block_name": "A1-LR", "bbox": [0, 0, 1000, 700]},  # 重复去重
            {"block_name": "A1-LR", "bbox": [1100, 0, 2100, 700]},
            {"block_name": "OTHER", "bbox": [3000, 0, 4000, 700]},
        ]
        tx = [
            {"text": "D-01", "layer": "ZQ-TY-图框", "x": 900, "y": 100},
            {"text": "动力配电平面图", "layer": "DQ-图名", "x": 880, "y": 160},
            {"text": "2026.07", "layer": "0", "x": 800, "y": 40},
            {"text": "D-02", "layer": "TK", "x": 2000, "y": 100},
            {"text": "照明平面图", "layer": "DQ-图名", "x": 1980, "y": 160},
            {"text": "D-01", "layer": "PUB_TEXT", "x": 500, "y": 400},  # 目录列，不算锚点
        ]
        rows, tb, diag = build(ins, tx, set(DEFAULT_DNO_LAYERS), set(DEFAULT_TITLE_LAYERS),
                               DEFAULT_DNO_PATTERN, DEFAULT_FRAME_BLOCKS)
        assert len(rows) == 2 and diag["图框块去重后"] == 2, diag
        assert [r["图号"] for r in rows] == ["D-01", "D-02"], rows
        assert [r["图名"] for r in rows] == ["动力配电平面图", "照明平面图"], rows
        assert tb[0].get("日期") == "2026.07", tb[0]
        assert "D-01" not in diag["未配图号锚点"]
        print("plan_sheets_text.py --self-test OK（2 框去重、图号/图名/图签字段锚点配对）")
        return 0
    if not (args.instances and args.texts and args.out):
        ap.error("需 --instances --texts --out 或 --self-test")
    ins = load_json(args.instances)
    tx = load_json(args.texts)
    rows, tb_rows, diag = build(
        ins, tx, set(args.dno_layers.split(",")), set(args.title_layers.split(",")),
        args.dno_pattern, tuple(b.strip() for b in args.frame_blocks.split(",") if b.strip()))
    write_csv(args.out / "01-图框清单.csv", rows)
    write_csv(args.out / "图签字段-文字锚点.csv", tb_rows)
    (args.out / "图框配对诊断.json").write_text(
        json.dumps(diag, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"图框重建 {len(rows)} 框 → {args.out / '01-图框清单.csv'}"
          f"（缺图名 {diag['缺图名']} / 图签待人工核 {diag['图签字段待人工核']}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
