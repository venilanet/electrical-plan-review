#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""电箱名称三源清单提取（系统图 / 平面图 / 竖向干线图）—— 供对照核查用（候选）。

输入：`maiyulao-cad inspect <dwg> --full --json` 的 JSON（可选 `--panels-csv` 直接用已建回路清单里的系统图电箱）。
做法：
- 系统图：取已建回路清单的电箱（推荐），或按 `--system-frames` 走 extract_panel_circuits 的表头识别；
- 平面图：自动选图名含「平面图」且非弱电/防雷的图框，扫文字中的电箱编号候选；
- 竖向干线：自动选图名含「干线」「竖向」的图框（本套图无独立干线图→来源标记「未提供」）。
输出：`电箱名称来源清单.csv`（长表：来源,电箱名称原文,归一化键,图号,图框,出现次数,坐标,需核实）

纪律：平面图候选含设备/风口/风管等编号噪音，全部 `需核实=是`，须人工核；系统图侧沿用回路清单候选状态。
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter, OrderedDict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import extract_panel_circuits as epc  # noqa: E402

COLS = ["来源", "电箱名称原文", "归一化键", "图号", "图框", "出现次数", "坐标", "需核实"]

CODE_RE = re.compile(r"^[A-Za-z]{2,4}-?\d{1,2}[A-Za-z]?$")
NON_BOX_PREFIX = ("ZCBV", "WDZ", "YJV", "BV", "KBG", "SC", "CT", "PE", "NH")
WEAK_TITLE = ("网络", "视频监控", "门禁", "弱电", "等电位", "避雷", "防雷")


def norm(s: str) -> str:
    s = (s or "").strip().upper()
    s = s.replace("（", "(").replace("）", ")")
    return re.sub(r"[^0-9A-Z\u4e00-\u9fa5()]", "", s)


def load_inspect(p: Path) -> dict:
    d = json.loads(p.read_text(encoding="utf-8"))
    return d.get("inspect", d)


def frame_texts(insp: dict, f: dict):
    x0, y0, x1, y1 = f["bbox"]
    return [(t["x"], t["y"], (t.get("text") or "").strip(), t.get("handle", ""))
            for t in insp.get("texts", [])
            if t.get("x") is not None and t.get("y") is not None
            and x0 - 1 <= t["x"] <= x1 + 1 and y0 - 1 <= t["y"] <= y1 + 1 and (t.get("text") or "").strip()]


def frame_titles(insp: dict, f: dict) -> str:
    return " ".join(s for _, _, s, _ in frame_texts(insp, f))


def short_titles(insp: dict, f: dict, maxlen: int = 26) -> list[str]:
    """图名类短文字（排除图内说明长句，避免被说明里的「防雷/弱电」等词误排除）。"""
    return [s for _, _, s, _ in frame_texts(insp, f) if len(s) <= maxlen and ("图" in s)]


def guess_drawing_no(f: dict, texts) -> str:
    return epc.guess_drawing_no(f, texts)


def is_box_candidate(s: str) -> bool:
    s = s.strip()
    if CODE_RE.fullmatch(s) and not s.upper().startswith(NON_BOX_PREFIX):
        return True
    if "箱" in s and re.search(r"[A-Za-z0-9]", s) and len(s) <= 16:
        if any(w in s for w in ("方便", "接线", "变频", "预留", "加药")):
            return False
        return True
    return False


def scan_frame(insp: dict, f: dict, source: str, exclude_keys: set[str] | None = None) -> list[dict]:
    texts = frame_texts(insp, f)
    drawing = guess_drawing_no(f, texts)
    excl = exclude_keys or set()
    bag: "OrderedDict[str, dict]" = OrderedDict()
    for x, y, s, h in texts:
        # 平面图常见标注「箱名:回路号」：取冒号前的箱名做对照
        base = re.split(r"[:：]", s, maxsplit=1)[0].strip()
        if not is_box_candidate(base):
            continue
        if norm(base) in excl:          # 图号（DQ-01…）不是电箱
            continue
        if re.fullmatch(r"(?:DQ|RD|XF|DS|QS|JS|ZN)-?\d{1,2}", base.strip().upper()):
            continue                    # 图号型编号（DQ-04 等）不是电箱
        key = norm(base)
        s = base
        if key not in bag:
            bag[key] = {"来源": source, "电箱名称原文": s, "归一化键": key, "图号": drawing,
                        "图框": str(f.get("index", "")), "出现次数": 0,
                        "坐标": f"({x:.0f},{y:.0f})", "需核实": "是"}
        bag[key]["出现次数"] += 1
    return list(bag.values())


def main() -> int:
    ap = argparse.ArgumentParser(description="电箱名称三源清单提取（候选）")
    ap.add_argument("--inspect", required=True)
    ap.add_argument("--panels-csv", default="", help="配电系统图-电箱回路清单.csv（取其电箱作为系统图来源）")
    ap.add_argument("--system-frames", default="", help="系统图图框，逗号分隔（无 --panels-csv 时用）")
    ap.add_argument("--plane-frames", default="", help="平面图图框，逗号分隔（默认自动识别）")
    ap.add_argument("--riser-frames", default="", help="竖向干线图框，逗号分隔（默认自动识别）")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    insp = load_inspect(Path(args.inspect))
    frames = insp.get("frames", {}).get("frames", [])
    if not frames:
        print("错误：inspect JSON 无 frames", file=sys.stderr)
        return 2

    rows: list[dict] = []

    # ---- 系统图来源 ----
    if args.panels_csv:
        pc = Path(args.panels_csv)
        if not pc.is_file():
            print(f"错误：{pc} 不存在", file=sys.stderr)
            return 2
        seen = OrderedDict()
        for r in csv.DictReader(pc.open(encoding="utf-8-sig")):
            name = (r.get("电箱编号", "") or "").strip()
            if not name:
                continue
            k = (r.get("图框", ""), norm(name))
            if k not in seen:
                seen[k] = {"来源": "系统图", "电箱名称原文": name, "归一化键": norm(name),
                           "图号": r.get("图号", ""), "图框": r.get("图框", ""), "出现次数": 0,
                           "坐标": "", "需核实": "是"}
            seen[k]["出现次数"] += 1
        rows.extend(seen.values())
        sys_cnt = len(seen)
    else:
        want = {int(x) for x in args.system_frames.split(",") if x.strip()}
        picked = [f for f in frames if (f.get("index") in want if want else "系统图" in frame_titles(insp, f))]
        for f in picked:
            seen = OrderedDict()
            for rr in epc.extract_frame(insp, f):
                name = rr.get("电箱编号", "")
                if name and name not in seen:
                    seen[name] = {"来源": "系统图", "电箱名称原文": name, "归一化键": norm(name),
                                  "图号": rr.get("图号", ""), "图框": str(f.get("index")), "出现次数": 0,
                                  "坐标": "", "需核实": "是"}
                if name:
                    seen[name]["出现次数"] += 1
            rows.extend(seen.values())
        sys_cnt = sum(1 for r in rows if r["来源"] == "系统图")
        print(f"系统图自动识别：图框 {[f.get('index') for f in picked]}")

    # 图号集合（排除把图号当电箱）
    exclude_keys = set()
    for f in frames:
        dn = guess_drawing_no(f, frame_texts(insp, f))
        if dn:
            exclude_keys.add(norm(dn))

    # ---- 平面图来源 ----
    if args.plane_frames:
        pw = {int(x) for x in args.plane_frames.split(",") if x.strip()}
        plane_frames = [f for f in frames if f.get("index") in pw]
    else:
        plane_frames = []
        for f in frames:
            ts = short_titles(insp, f)
            if any("平面图" in t for t in ts) and not any(any(w in t for w in WEAK_TITLE) for t in ts):
                plane_frames.append(f)
    for f in plane_frames:
        rows.extend(scan_frame(insp, f, "平面图", exclude_keys))
    plane_cnt = sum(1 for r in rows if r["来源"] == "平面图")

    # ---- 竖向干线来源（无独立图框则记「未提供」）----
    if args.riser_frames:
        rw = {int(x) for x in args.riser_frames.split(",") if x.strip()}
        riser_frames = [f for f in frames if f.get("index") in rw]
    else:
        riser_frames = []
        for f in frames:
            ts = short_titles(insp, f)
            if any(("干线" in t or "竖向" in t) for t in ts) and not any(("平面图" in t or "系统图" in t) for t in ts):
                riser_frames.append(f)
    for f in riser_frames:
        rows.extend(scan_frame(insp, f, "干线图", exclude_keys))
    riser_cnt = sum(1 for r in rows if r["来源"] == "干线图")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=COLS)
        w.writeheader()
        w.writerows(rows)

    print(f"系统图 电箱 {sys_cnt}；平面图候选 {plane_cnt}（{len(plane_frames)} 框）；干线图 {riser_cnt}"
          f"（{'未提供独立干线图' if not riser_frames else str(len(riser_frames)) + ' 框'}）")
    print(f"平面图图框：{[f.get('index') for f in plane_frames]}")
    print(f"已写 {out}；来源清单全部需核实=是（平面候选含设备编号噪音）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
