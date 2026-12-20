#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""配电系统图逐电箱候选提取（draft，供人工/渲染逐行复核后转为正式清单）。

输入：`maiyulao-cad inspect <dwg> --full --json` 的 JSON 输出。
做法：按图框取文字坐标 → 识别电箱表头（`XX1:` / `XX-01：`）→ 按列聚簇分块 →
      块内以「开关整定」为锚点，按 y 坐标把回路号 / 线缆 / 敷设 / 功率 / 用途配到同一行。
输出：`配电系统图-电箱回路清单.csv`（列与 assets/配电系统图-电箱回路清单-模板.csv 一致）。

纪律（不许静默编造）：
- 只写图上文字实际抽到的值；配不上的字段留空，`需核实` 列写「是」。
- 本脚本是**候选提取**，不是终审：正式清单须对渲染图/放大图逐行确认，
  坐标与原始文本保留在「证据说明」列里可回查。
- 电箱块归属、行配对靠几何启发式，存在错配可能；`待核原因` 会写清哪几项没配上。

用法：
    python scripts/extract_panel_circuits.py --inspect inspect.json --frames 14,15,16 \
        --out 配电系统图-电箱回路清单.csv
    python scripts/extract_panel_circuits.py --inspect inspect.json --auto-system \
        --out 配电系统图-电箱回路清单.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path

# 与 assets/配电系统图-电箱回路清单-模板.csv 一致
COLUMNS = [
    "图号", "图框", "电箱编号", "电箱名称", "回路编号", "回路用途", "相别",
    "开关", "整定In_A", "极数", "线缆规格", "线缆截面_mm2", "敷设方式",
    "负荷Pe_kW", "计算电流Ib_A", "修正后载流量Iz_A", "上级开关In_A",
    "电能表额定最大电流_A", "是否消防回路", "过负荷保护动作", "RCD_mA",
    "判定", "判定说明", "关联意见", "证据说明", "需核实",
]

SW_RE = re.compile(r"^[A-Z]?\d+(?:\.\d+)?A/\d{1,2}P")
ID_RE = re.compile(r"^(?:[a-z]{1,3}\d{1,2}|[A-Z]{1,3}\d{1,2})$")
ID_BLOCK = {"L1", "L2", "L3", "L1L2L3", "N", "PE", "PEN", "P1", "L11", "L12", "L13"}
CABLE_RE = re.compile(r"^(?=.*[×*])(?=.*(?:YJV|YJY|YJLV|BV|BYJ|BTTZ|RVS|RVV|NH-|WDZ|ZC-|ZR-))")
KW_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*kW$", re.I)
PHASE_RE = re.compile(r"^(L1|L2|L3|L1L2L3|N|PE|R|S|T)$")
PARAM_RE = re.compile(r"^(Pn|Pc|Pe|Kd|Cos[ØΦφ]|Ic)\s*=")
DRAWING_RE = re.compile(r"^[A-Z]{1,4}-?[A-Z]{0,2}-?\d{1,2}$")

HEADER_BLACKLIST = ("证书编号", "编号", "图号", "日期", "设计", "校对", "审核", "审定",
                    "项目", "建设", "专业", "阶段", "比例", "图幅", "会签", "会 签", "注")


def load_inspect(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("inspect", data)


def frame_texts(insp: dict, frame: dict) -> list[tuple[float, float, str, str]]:
    x0, y0, x1, y1 = frame["bbox"]
    out = []
    for t in insp.get("texts", []):
        x, y = t.get("x"), t.get("y")
        if x is None or y is None:
            continue
        if x0 - 1 <= x <= x1 + 1 and y0 - 1 <= y <= y1 + 1:
            s = (t.get("text") or "").strip()
            if s:
                out.append((float(x), float(y), s, t.get("handle", "")))
    return out


def guess_drawing_no(frame: dict, texts: list[tuple[float, float, str, str]]) -> str:
    if frame.get("drawing_no"):
        return str(frame["drawing_no"])
    # 图签里的图号：短、带 -、字母开头（如 DQ-X-01 / DQ-01）
    cands = [s for _, _, s, _ in texts
             if DRAWING_RE.match(s) and "-" in s and any(ch.isdigit() for ch in s)]
    if not cands:
        return ""
    # 优先含 X（系统图）或出现次数多的
    cands.sort(key=lambda s: ("X" not in s, len(s)))
    return cands[0]


def is_header(s: str) -> bool:
    s = s.strip()
    if not (s.endswith(":") or s.endswith("：")):
        return False
    name = s[:-1].strip()
    if not (1 <= len(name) <= 16) or " " in name:
        return False
    if not re.search(r"[A-Za-z0-9]", name):
        return False
    return not any(b in name for b in HEADER_BLACKLIST)


def classify(items: list[tuple[float, float, str, str]]) -> dict[str, list[tuple[float, float, str, str]]]:
    g: dict[str, list] = {"sw": [], "id": [], "cable": [], "kw": [], "phase": [], "param": [], "other": []}
    for it in items:
        x, y, s, h = it
        if SW_RE.match(s):
            g["sw"].append(it)
        elif CABLE_RE.match(s):
            g["cable"].append(it)
        elif KW_RE.match(s):
            g["kw"].append(it)
        elif PARAM_RE.match(s):
            g["param"].append(it)
        elif PHASE_RE.match(s):
            g["phase"].append(it)
        elif ID_RE.match(s) and s not in ID_BLOCK:
            g["id"].append(it)
        else:
            g["other"].append(it)
    for k in g:
        g[k].sort(key=lambda a: (a[1], a[0]))
    return g


def pick_id_column(ids: list, sw_x_med: float) -> list:
    """回路号只取离开关列最近、数量最多的那一列，避免把右端负荷编号/相别混进来。"""
    if not ids:
        return []
    xs = sorted(i[0] for i in ids)
    clusters: list[list] = []
    for x in xs:
        if clusters and x - clusters[-1][-1] <= 1500:
            clusters[-1].append(x)
        else:
            clusters.append([x])
    best = None
    for c in clusters:
        lo, hi = min(c), max(c)
        col = [i for i in ids if lo <= i[0] <= hi]
        if hi < sw_x_med - 300:
            continue
        score = (len(col), -(min(c) - sw_x_med if min(c) > sw_x_med else 0))
        if best is None or score > best[0]:
            best = (score, sorted(col, key=lambda a: (a[1], a[0])))
    return best[1] if best else []


def pair_anchor(anchors: list, ids: list, tol: float = 420.0):
    """按 y 单调配对 开关锚点 ↔ 回路号。返回 (pairs[(id, sw)], 未配对开关)。"""
    pairs, used = [], set()
    for cid in ids:
        best, bd = None, 1e18
        for i, sw in enumerate(anchors):
            if i in used:
                continue
            d = abs(sw[1] - cid[1])
            if d <= tol and d < bd:
                best, bd = i, d
        if best is not None:
            used.add(best)
            pairs.append((cid, anchors[best]))
    unused = [a for i, a in enumerate(anchors) if i not in used]
    return pairs, unused


def assign_by_order_or_near(pool: list, rows: list, tol: float = 500.0) -> list:
    """把电缆/功率配到每一行：数量相等按 y 顺序一一对应，否则按最近 y 取（限 tol）。"""
    if not rows:
        return []
    if len(pool) == len(rows):
        return list(pool)
    out = []
    for r in rows:
        c = [p for p in pool if abs(p[1] - r["y"]) <= tol]
        c.sort(key=lambda p: abs(p[1] - r["y"]))
        out.append(c[0] if c else None)
    return out


def parse_sw(s: str) -> dict:
    m = re.match(r"^[A-Z]?(\d+(?:\.\d+)?)A/(\d{1,2})P", s)
    rcd = ""
    mm = re.search(r"(?:VEA|VEG|RCD|RCBO)[^\d]*0?\.?(\d+)\s*(?:mA|A)?", s)
    if mm and "0.03" in s:
        rcd = "30"
    elif "30mA" in s:
        rcd = "30"
    return {
        "in": (m.group(1) if m else ""),
        "pole": (m.group(2) + "P" if m else ""),
        "rcd": rcd,
    }


def parse_cable(s: str) -> tuple[str, str]:
    if "." in s:
        i = s.index(".")
        return s[:i], s[i + 1:]
    return s, ""


def parse_section(spec: str) -> str:
    m = re.search(r"\d+\s*[×*]\s*(\d+(?:\.\d+)?)", spec)
    if m:
        return m.group(1)
    m = re.search(r"[×*]\s*(\d+(?:\.\d+)?)", spec)
    return m.group(1) if m else ""


def extract_frame(insp: dict, frame: dict) -> list[dict]:
    texts = frame_texts(insp, frame)
    if not texts:
        return []
    drawing = guess_drawing_no(frame, texts)
    fno = frame.get("index", "")

    headers = [t for t in texts if is_header(t[2])]
    if not headers:
        return []

    # 本套图（及常见 CAD 系统图）表头在各列顶端、箱块向下展开（y 递减）；
    # 若检测到参数（Pn=/Ic=）多数位于表头上方，则认为方向相反（--auto 兜底）。
    # 列聚簇（x 方向）
    hs = sorted(headers, key=lambda a: a[0])
    cols: list[list] = []
    for h in hs:
        if cols and h[0] - cols[-1][-1][0] <= 5000:
            cols[-1].append(h)
        else:
            cols.append([h])

    out: list[dict] = []
    par = [(x, y, s) for x, y, s, _h in texts if PARAM_RE.match(s)]
    for ci, col in enumerate(cols):
        col_x = min(h[0] for h in col)
        left = col_x - 5000
        right = (min(h[0] for h in cols[ci + 1]) - 2000) if ci + 1 < len(cols) else 1e18
        col_by_y = sorted(col, key=lambda a: a[1], reverse=True)

        def direction(h) -> int:
            """箱块从表头向上还是向下展开：看同一 x 列的箱参数（Pn=/Ic=）在表头上方还是下方。"""
            up = [y - h[1] for x, y, s in par if abs(x - h[0]) <= 2000 and 0 < y - h[1] <= 8000]
            dn = [h[1] - y for x, y, s in par if abs(x - h[0]) <= 2000 and 0 < h[1] - y <= 8000]
            if up and dn:
                return 1 if min(up) < min(dn) else -1
            if up:
                return 1
            if dn:
                return -1
            # 无参数：看最近的开关锚点在表头哪一侧
            sws = [t for t in texts if SW_RE.match(t[2]) and left <= t[0] < right
                   and abs(t[0] - h[0]) <= 30000]
            u = [t[1] - h[1] for t in sws if 0 < t[1] - h[1] <= 4000]
            d = [h[1] - t[1] for t in sws if 0 < h[1] - t[1] <= 4000]
            if u and d:
                return 1 if min(u) < min(d) else -1
            return 1 if u else -1

        for hi, h in enumerate(col):
            if len(col) == 1:                            # 该列只有一个电箱：整列都归它
                y_lo, y_hi = frame["bbox"][1], frame["bbox"][3]
                sgn = 1
            else:
                sgn = direction(h)
            if len(col) > 1 and sgn < 0:
                below = [c[1] for c in col_by_y if c[1] < h[1]]
                y_lo, y_hi = (max(below) if below else frame["bbox"][1]), h[1]
            elif len(col) > 1:
                above = [c[1] for c in col_by_y if c[1] > h[1]]
                y_lo, y_hi = h[1], (min(above) if above else frame["bbox"][3])
            lo, hi_y = min(y_lo, y_hi), max(y_lo, y_hi)
            items = [(x, y, s, hh) for x, y, s, hh in texts if left <= x < right and lo <= y <= hi_y]
            if not items:
                continue
            g = classify(items)
            box = h[2].rstrip(":：").strip()
            params = "; ".join(it[2] for it in g["param"])
            sw_x_med = sorted(it[0] for it in g["sw"])[len(g["sw"]) // 2] if g["sw"] else col_x + 6000
            ids = pick_id_column(g["id"], sw_x_med)
            pairs, unused = pair_anchor(g["sw"], ids)
            rows = [{"id": p[0], "sw": p[1]} for p in pairs]

            cables = assign_by_order_or_near(g["cable"], [{"y": r["id"][1]} for r in rows])
            kws = assign_by_order_or_near(g["kw"], [{"y": r["id"][1]} for r in rows])
            other_pool = [o for o in g["other"] if re.search(r"[\u4e00-\u9fa5A-Za-z]", o[2])
                          and not any(w in o[2] for w in ("注", "漏电", "引自", "至", "利旧", "原有", "见", "说明"))]

            def near_phase(y):
                c = [p for p in g["phase"] if abs(p[1] - y) <= 220 and abs(p[0] - sw_x_med) <= 2500]
                c.sort(key=lambda p: abs(p[1] - y))
                return c[0][2] if c else ""

            def near_name(y, x_from):
                c = [o for o in other_pool if abs(o[1] - y) <= 420 and o[0] >= x_from]
                c.sort(key=lambda o: abs(o[1] - y))
                return c[0] if c else None

            cable_x = (sum(c[0] for c in g["cable"]) / len(g["cable"])) if g["cable"] else sw_x_med + 3000
            for k, r in enumerate(rows):
                sw_txt = r["sw"][2]
                swp = parse_sw(sw_txt)
                cable = cables[k]
                cspec, clay = parse_cable(cable[2]) if cable else ("", "")
                kw = kws[k]
                nm = near_name(r["id"][1], cable_x - 500)
                desc = nm[2] if nm else ""
                ev = (f"图框{fno} 电箱块「{box}」 坐标(x,y)=({r['id'][0]:.0f},{r['id'][1]:.0f}) "
                      f"开关「{sw_txt}」回路号「{r['id'][2]}」"
                      + (f" 线缆「{cable[2]}」" if cable else "")
                      + (f" 负荷「{desc}」" if desc else ""))
                miss = [n for n, v in (("线缆", cspec), ("功率", kw[2] if kw else ""),
                                       ("用途", desc)) if not v]
                out.append({
                    "图号": drawing, "图框": str(fno), "电箱编号": box, "电箱名称": params,
                    "回路编号": r["id"][2], "回路用途": desc, "相别": near_phase(r["id"][1]),
                    "开关": sw_txt, "整定In_A": swp["in"], "极数": swp["pole"],
                    "线缆规格": cspec, "线缆截面_mm2": parse_section(cspec), "敷设方式": clay,
                    "负荷Pe_kW": (KW_RE.match(kw[2]).group(1) if kw else ""),
                    "计算电流Ib_A": "", "修正后载流量Iz_A": "", "上级开关In_A": "",
                    "电能表额定最大电流_A": "", "是否消防回路": "", "过负荷保护动作": "",
                    "RCD_mA": swp["rcd"], "判定": "", "判定说明": "", "关联意见": "",
                    "证据说明": ev, "需核实": ("是：" + "、".join(miss) + "未配到" if miss else "是"),
                })

            # 未配对开关 → 进线候选 / 待核
            for sw in unused:
                swp = parse_sw(sw[2])
                near_id = ""
                c = [c for c in g["cable"] if abs(c[1] - sw[1]) <= 250]
                c.sort(key=lambda p: abs(p[1] - sw[1]))
                cable = c[0] if c else None
                cspec, clay = parse_cable(cable[2]) if cable else ("", "")
                out.append({
                    "图号": drawing, "图框": str(fno), "电箱编号": box, "电箱名称": params,
                    "回路编号": near_id, "回路用途": "进线候选（未配回路号）", "相别": "",
                    "开关": sw[2], "整定In_A": swp["in"], "极数": swp["pole"],
                    "线缆规格": cspec, "线缆截面_mm2": parse_section(cspec), "敷设方式": clay,
                    "负荷Pe_kW": "", "计算电流Ib_A": "", "修正后载流量Iz_A": "", "上级开关In_A": "",
                    "电能表额定最大电流_A": "", "是否消防回路": "", "过负荷保护动作": "",
                    "RCD_mA": swp["rcd"], "判定": "", "判定说明": "", "关联意见": "",
                    "证据说明": f"图框{fno} 电箱块「{box}」 未配对开关「{sw[2]}」坐标(x,y)=({sw[0]:.0f},{sw[1]:.0f})",
                    "需核实": "是：未配到回路号（可能为进线开关）",
                })
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="配电系统图逐电箱候选回路提取（候选，需复核）")
    ap.add_argument("--inspect", required=True, help="maiyulao-cad inspect --json 输出文件")
    ap.add_argument("--frames", default="", help="图框 index 列表，逗号分隔（如 14,15,16）")
    ap.add_argument("--auto-system", action="store_true", help="自动选含「系统图」的图框")
    ap.add_argument("--out", required=True, help="输出 CSV 路径")
    args = ap.parse_args()

    insp = load_inspect(Path(args.inspect))
    frames = insp.get("frames", {}).get("frames", [])
    if not frames:
        print("错误：inspect JSON 里没有 frames 列表（检查是否用 --full 解析）")
        return 2

    picked = []
    if args.frames:
        want = {int(x) for x in args.frames.split(",") if x.strip()}
        picked = [f for f in frames if f.get("index") in want]
    elif args.auto_system:
        for f in frames:
            ts = frame_texts(insp, f)
            if any("系统图" in s for _, _, s, _ in ts):
                picked.append(f)
    if not picked:
        print("错误：未选中任何图框（用 --frames 指定或 --auto-system）")
        return 2

    rows: list[dict] = []
    for f in picked:
        rs = extract_frame(insp, f)
        rows.extend(rs)
        boxes = sorted({r["电箱编号"] for r in rs})
        print(f"图框 {f.get('index')}: 电箱 {len(boxes)} 个 / 候选行 {len(rs)} 行")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)

    boxes_all = sorted({r["电箱编号"] for r in rows})
    confirm = sum(1 for r in rows if r["需核实"].startswith("是"))
    print(f"总候选行 {len(rows)}；电箱 {len(boxes_all)} 个：{','.join(boxes_all)}")
    print(f"需核实 {confirm}/{len(rows)}；已写 {out}")
    print("→ 候选仅为草稿：逐行对照渲染图确认后才可转为正式清单（判定列由 check_panel_circuits.py 生成）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
