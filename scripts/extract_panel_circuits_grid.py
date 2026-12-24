#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""配电系统图 · 列对齐行锚点提取（表格型电箱系统图适配）。

extract_panel_circuits.py 面向「电箱表头 XX1: + 开关锚点」形态；实测表格型系统图
（同一图框内并列多列电箱、开关/线缆/回路号/去向/用途按行同 y 对齐）识别 0 箱。
本脚本按列（开关 x 聚簇）+ 行（同列 y 聚簇）提取：
- 只写图上实际文字，配不上的字段留空，`需核实=是`；
- 输出列与 `assets/配电系统图-电箱回路清单-模板.csv` 一致，供 check_panel_circuits.py /
  recalc_circuits_19dx101.py / panel_topology.py 消费；
- 电箱编号按该列上方最近的箱号文字归属，标 `电箱归属依据` 于证据说明，不猜。

用法：
  python scripts/extract_panel_circuits_grid.py --texts <texts.json> --frames <01-图框清单.csv> \
      --frame-dnos D-XT1,D-XT2,D-XT3 --out <配电系统图-电箱回路清单.csv>
  python scripts/extract_panel_circuits_grid.py --self-test
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path

COLUMNS = [
    "图号", "图框", "电箱编号", "电箱名称", "回路编号", "回路用途", "相别",
    "开关", "整定In_A", "极数", "线缆规格", "线缆截面_mm2", "敷设方式",
    "负荷Pe_kW", "计算电流Ib_A", "修正后载流量Iz_A", "上级开关In_A",
    "电能表额定最大电流_A", "是否消防回路", "过负荷保护动作", "RCD_mA",
    "判定", "判定说明", "关联意见", "证据说明", "需核实",
]
SW_RE = re.compile(r"(?:MCB|MCCB|ATS|RCBO|RCD)[^\s]*|(?:\d+(?:\.\d+)?A/\dP)", re.I)
IN_RE = re.compile(r"(\d+(?:\.\d+)?)\s*A")
POLE_RE = re.compile(r"/(\dP)\b|/(\d)P", re.I)
CABLE_RE = re.compile(r"(?=.*\d+[x×]\d+)(?=.*(?:YJV|YJY|YJLV|BV|BYJ|BTTZ|RVS|RVV|WDZ|ZC-|ZR-))")
CORE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)(?:\s*\+\s*\d+(?:\.\d+)?)?")
KW_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*kW$", re.I)
ID_RE = re.compile(r"^(?:[a-z]\d{1,2}|[A-Z]{1,3}\d{1,2}|[A-Z]{1,3}\d{1,2}-\d+)$")
BOX_RE = re.compile(r"^(?:\d-)?[A-Z]{1,4}\d?[a-z]?$")
PHASE_RE = re.compile(r"^(L1|L2|L3|N|PE)$")
USE_KEYWORDS = ("照明", "插座", "空调", "排风", "消防", "应急", "动力", "备用", "照明", "呼叫", "监控", "网络")
LAYER_SKIP = ("ZQ-TY-图框", "AXIS", "WALL", "SPACE", "1A文字", "1P平面标注")


def load_texts(path: Path) -> list[dict]:
    d = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(d, dict) and "texts" in d:
        return d["texts"]
    raise SystemExit(f"texts JSON 结构不符：{path}")


def load_frames(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _cluster(vals: list[float], tol: float) -> list[list[float]]:
    """按一维间距聚类（已排序）。"""
    out: list[list[float]] = []
    for v in sorted(vals):
        if out and v - out[-1][-1] <= tol:
            out[-1].append(v)
        else:
            out.append([v])
    return out


def extract_frame(texts: list[dict], fr: dict, col_tol: float = 6000,
                  row_tol: float = 40) -> list[dict]:
    x0, y0, x1, y1 = map(float, (fr["xmin"], fr["ymin"], fr["xmax"], fr["ymax"]))
    ts = [t for t in texts
          if x0 <= float(t["x"]) <= x1 and y0 <= float(t["y"]) <= y1
          and (t.get("text") or "").strip()
          and t.get("layer") not in LAYER_SKIP]
    sw = [t for t in ts if SW_RE.search(t["text"]) and IN_RE.search(t["text"])]
    if not sw:
        return []
    # 开关 x 聚簇 → 列
    col_centers = [sum(c) / len(c) for c in _cluster([float(t["x"]) for t in sw], col_tol)]
    # 每列内行聚类（以开关 y 为锚，容差 row_tol）
    rows: list[dict] = []
    for ci, cx in enumerate(col_centers, 1):
        col_sw = [t for t in sw if abs(float(t["x"]) - cx) <= col_tol]
        # 按最近列中心分配全部文字，不设固定宽度上限（线缆/用途与开关 x 相距可达 8000+）
        col_all = [t for t in ts
                   if min(abs(float(t["x"]) - c) for c in col_centers) == abs(float(t["x"]) - cx)]
        # 列上方最近箱号（PUB_TEXT 层，y 高于该列最高开关）
        top_y = max(float(t["y"]) for t in col_sw)
        box_cands = [t for t in col_all if t.get("layer") == "PUB_TEXT"
                     and BOX_RE.fullmatch(t["text"].strip())
                     and float(t["y"]) >= top_y - 100]
        box = min(box_cands, key=lambda t: top_y - float(t["y"]))["text"].strip() if box_cands else ""
        for band in _cluster([float(t["y"]) for t in col_sw], row_tol):
            line = sorted([t for t in col_all if min(abs(float(t["y"]) - b) for b in band) <= row_tol],
                          key=lambda a: float(a["x"]))
            sw_t = next((t for t in line if SW_RE.search(t["text"]) and IN_RE.search(t["text"])), None)
            if sw_t is None:
                continue
            cab_t = next((t for t in line if CABLE_RE.search(t["text"])), None)
            id_t = next((t for t in line if ID_RE.fullmatch(t["text"].strip())
                         and PHASE_RE.fullmatch(t["text"].strip()) is None
                         and float(t["x"]) < float(sw_t["x"])), None)
            kw_t = next((t for t in line if KW_RE.fullmatch(t["text"].strip())), None)
            use_t = next((t for t in line if any(k in t["text"] for k in USE_KEYWORDS)
                          and len(t["text"].strip()) <= 20 and not CABLE_RE.search(t["text"])), None)
            dest_t = next((t for t in line if float(t["x"]) > float(sw_t["x"])
                           and t is not cab_t and t is not kw_t and t is not use_t
                           and re.fullmatch(r"[A-Z]{1,4}\d?[a-z]?(?:-\d+)?", t["text"].strip())), None)
            sw_s = sw_t["text"].strip()
            m_in = IN_RE.search(sw_s)
            m_p = POLE_RE.search(sw_s)
            cab_s = cab_t["text"].strip() if cab_t else ""
            m_c = CORE_RE.search(cab_s)
            # 敷设：只取线缆中明确含管槽/敷设关键词的尾段，避免把 0.45/0.75kV 的 "/0" 当敷设
            lay = ""
            if cab_s:
                lay_kw = ("MR", "SC", "JDG", "PC", "HDPE", "PE", "ZSC", "WS", "WC",
                          "SCE", "FC", "WE", "CC", "CT", "CE")
                for seg in re.split(r"[/\s]+", cab_s):
                    if any(k in seg.upper() for k in lay_kw) and not re.fullmatch(r"\d+(?:\.\d+)?", seg):
                        lay = seg
                # 保留完整尾段（如 MR/JDG20/SCE/WC）
                m_tail = re.search(r"((?:MR|SC|JDG|PC|HDPE|PE|ZSC|WS|WC|SCE|FC|WE|CC|CT)[A-Z0-9/\-]*)$", cab_s)
                if m_tail:
                    lay = m_tail.group(1)
            ev = (f"图号={fr['图号']} 列{ci} 行y={round(float(sw_t['y']))}；"
                  f"开关({round(float(sw_t['x']))},{round(float(sw_t['y']))})={sw_s}；"
                  + (f"线缆({round(float(cab_t['x']))},{round(float(cab_t['y']))})={cab_s}；" if cab_t else "线缆未配；")
                  + (f"箱号归属={box}（列上方最近PUB_TEXT）" if box else "箱号未配"))
            rows.append(dict(
                图号=fr["图号"], 图框=fr["图号"], 电箱编号=box, 电箱名称=box,
                回路编号=id_t["text"].strip() if id_t else "",
                回路用途=use_t["text"].strip() if use_t else "",
                相别="", 开关=sw_s,
                整定In_A=m_in.group(1) if m_in else "",
                极数=(m_p.group(1) or m_p.group(2) + "P") if m_p else "",
                线缆规格=cab_s,
                线缆截面_mm2=m_c.group(2) if m_c else "",
                敷设方式=lay,
                负荷Pe_kW=KW_RE.fullmatch(kw_t["text"].strip()).group(1) if kw_t else "",
                计算电流Ib_A="", 修正后载流量Iz_A="", 上级开关In_A="",
                电能表额定最大电流_A="", 是否消防回路="", 过负荷保护动作="", RCD_mA="",
                判定="", 判定说明="", 关联意见="", 证据说明=ev, 需核实="是",
            ))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description="配电系统图列对齐行锚点提取（候选，需复核）")
    ap.add_argument("--texts", type=Path)
    ap.add_argument("--frames", type=Path)
    ap.add_argument("--frame-dnos", default="")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        tx = [
            {"text": "2-AL1", "layer": "PUB_TEXT", "x": 1000, "y": 1000},
            {"text": "W1", "layer": "系统文字", "x": 100, "y": 500},
            {"text": "MCB-C20A/2P", "layer": "系统文字", "x": 200, "y": 500},
            {"text": "WDUZC-BYJ-B1 3x4-MR/JDG20", "layer": "系统文字", "x": 300, "y": 500},
            {"text": "2kW", "layer": "系统文字", "x": 500, "y": 500},
            {"text": "照明", "layer": "系统文字", "x": 600, "y": 500},
        ]
        fr = {"图号": "D-XT1", "xmin": "0", "ymin": "0", "xmax": "2000", "ymax": "1200"}
        rows = extract_frame(tx, fr)
        assert len(rows) == 1, rows
        r = rows[0]
        assert r["电箱编号"] == "2-AL1" and r["整定In_A"] == "20" and r["极数"] == "2P", r
        assert r["线缆截面_mm2"] == "4" and r["回路编号"] == "W1" and r["负荷Pe_kW"] == "2", r
        print("extract_panel_circuits_grid.py --self-test OK（列对齐、开关/线缆/箱号/功率提取）")
        return 0
    if not (args.texts and args.frames and args.out):
        ap.error("需 --texts --frames --out 或 --self-test")
    tx = load_texts(args.texts)
    want = {s.strip() for s in args.frame_dnos.split(",") if s.strip()}
    frames = [f for f in load_frames(args.frames) if not want or f["图号"] in want]
    rows = []
    for fr in frames:
        rows.extend(extract_frame(tx, fr))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    print(f"列对齐提取 {len(frames)} 框 / {len(rows)} 行候选（全部需核实）→ {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
