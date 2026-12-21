#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图例映射（1.0.32 图纸数字化前置第 3 步）：几何指纹 + 三级识别。

- 图例说明清洗（续行合并、去重），每个图例项 → 符号块 → 块定义几何指纹
- 平面图实例共用同一指纹（去重心/归一/24 分位距离向量 + 几何类型计数，缩放/旋转/镜像无关）
- 三级识别（随结论透传）：
    指纹确定      图例块与平面块同块同名，几何一致 → 可下确定性结论
    属性辅助（待确认）  平面块未收录图例，几何相似≥0.90 且块属性A自述名称 → 标待确认
    未识别        图例未收录且几何不相似 → 列出不猜，计未覆盖
  图例项级「平面未见」单独列（图例有、该平面无实例）

用法：
  python scripts/plan_mapping.py --legend 02-图例清单-原始.csv --blocks T23-inst-blocks.json \
      --instances T23-instances.json --sheets 01-图框清单-T23.csv \
      --sheet-keyword 火灾自动报警平面图 --outdir .
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

CONT_PREFIX = ("和供", "开启", "求详", "及关闭", "电控", "280℃", "闭，其", "与风机", "求详空", "求详水")


def clean_legend(raw_rows: list[dict]) -> list[dict]:
    clean: list[dict] = []
    for r in raw_rows:
        name = (r.get("图例名称") or "").strip()
        if not r.get("符号块"):
            continue
        if name.startswith("人防密闭"):
            continue
        if name.startswith(CONT_PREFIX):
            if clean:
                clean[-1]["图例名称"] += name
            continue
        if name.startswith("1个输入"):
            name = "模块箱(" + (r.get("标注") or "?") + ")"
        clean.append(dict(
            侧=r.get("侧", ""), y=r.get("y", ""), 图例名称=name,
            安装方式=r.get("安装方式", ""), 标注=r.get("标注", ""),
            符号块=r["符号块"], 符号图层=r.get("符号图层", ""),
            属性A=r.get("属性A", ""), 属性B=r.get("属性B", ""), 属性REMARK=r.get("属性REMARK", ""),
        ))
    seen: set = set()
    items: list[dict] = []
    for it in clean:
        key = (it["符号块"], it["标注"], it["图例名称"])
        if key in seen:
            continue
        seen.add(key)
        items.append(it)
    for i, it in enumerate(items, 1):
        it["序号"] = i
    return items


def build_fingerprints(blocks: dict[str, dict]) -> dict[str, dict]:
    def rot(x: float, y: float, deg: float) -> tuple[float, float]:
        a = math.radians(deg)
        return x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)

    def collect_points(b, depth: int = 0):
        pts, types = [], Counter()
        if not b:
            return pts, types
        for e in b.get("entities", []):
            et = e.get("type")
            try:
                if et == "line":
                    types["line"] += 1
                    pts += [e["from"], e["to"]]
                elif et == "polyline":
                    types["polyline"] += 1
                    pts += e.get("points", [])
                elif et == "point":
                    types["point"] += 1
                    pts += [e["at"]]
                elif et == "circle":
                    types["circle"] += 1
                    cx, cy = e["center"]
                    r = e.get("radius", 0)
                    pts += [[cx, cy], [cx + r, cy], [cx - r, cy], [cx, cy + r], [cx, cy - r]]
                elif et == "arc":
                    types["arc"] += 1
                    cx, cy = e["center"]
                    r = e.get("radius", 0)
                    pts += [[cx, cy]]
                    for ang in (e.get("start_deg", 0), e.get("end_deg", 0)):
                        pts.append([cx + r * math.cos(math.radians(ang)), cy + r * math.sin(math.radians(ang))])
                elif et == "ellipse":
                    types["ellipse"] += 1
                    cx, cy = e["center"]
                    mx, my = e.get("major_axis", [0, 0])
                    pts += [[cx, cy], [cx + mx, cy + my], [cx - mx, cy - my]]
                elif et == "spline":
                    types["spline"] += 1
                    pts += e.get("control_points", [])
                elif et == "insert" and depth < 2:
                    child = blocks.get(e.get("block"))
                    if child:
                        sx = e.get("scale_x", 1) or 1
                        sy = e.get("scale_y", 1) or 1
                        at = e.get("at", [0, 0])
                        rd = e.get("rotation_deg", 0) or 0
                        sub, st = collect_points(child, depth + 1)
                        types.update(st)
                        for px, py in sub:
                            qx, qy = rot(px * sx, py * sy, rd)
                            pts.append([qx + at[0], qy + at[1]])
            except Exception:
                continue
        return pts, types

    def fp_of(name: str) -> dict:
        b = blocks.get(name)
        pts, types = collect_points(b)
        uniq, seen = [], set()
        for p in pts:
            k = (round(p[0], 4), round(p[1], 4))
            if k not in seen:
                seen.add(k)
                uniq.append(k)
        if len(uniq) < 2:
            return dict(n=len(uniq), q=[0.0] * 24, types=dict(types), ok=False)
        if len(uniq) > 36:
            step = len(uniq) / 36.0
            uniq = [uniq[int(i * step)] for i in range(36)]
        cx = sum(p[0] for p in uniq) / len(uniq)
        cy = sum(p[1] for p in uniq) / len(uniq)
        rel = [(p[0] - cx, p[1] - cy) for p in uniq]
        maxd = max(math.hypot(x, y) for x, y in rel) or 1.0
        rel = [(x / maxd, y / maxd) for x, y in rel]
        ds = []
        for i in range(len(rel)):
            for j in range(i + 1, len(rel)):
                ds.append(math.hypot(rel[i][0] - rel[j][0], rel[i][1] - rel[j][1]))
        ds.sort()
        if not ds:
            ds = [0.0]
        q = [round(ds[min(len(ds) - 1, int((len(ds) - 1) * k / 23))], 4) for k in range(24)]
        return dict(n=len(uniq), q=q, types=dict(types), ok=True)

    out: dict[str, dict] = {}
    for name, b in blocks.items():
        if (b.get("entity_count") or 0) <= 200:
            out[name] = fp_of(name)
    return out


def sim(fp: dict[str, dict], a: str, b: str) -> float:
    fa, fb = fp.get(a), fp.get(b)
    if not fa or not fb or not fa["ok"] or not fb["ok"]:
        return 0.0
    dq = sum(abs(x - y) for x, y in zip(fa["q"], fb["q"])) / len(fa["q"])
    dn = abs(fa["n"] - fb["n"]) / max(fa["n"], fb["n"], 1)
    ta, tb = Counter(fa["types"]), Counter(fb["types"])
    tot = sum(ta.values()) + sum(tb.values()) or 1
    dt = sum(abs(ta[k] - tb[k]) for k in set(ta) | set(tb)) / tot
    return max(0.0, 1.0 - dq * 2.2 - dn * 0.25 - dt * 0.35)


def main() -> int:
    ap = argparse.ArgumentParser(description="图例映射（几何指纹 + 三级识别）")
    ap.add_argument("--legend", type=Path, required=True, help="plan_legend.py 产出的 图例清单-原始.csv")
    ap.add_argument("--blocks", type=Path, required=True, help="query --instances --include-blocks 导出 JSON（含 blocks）")
    ap.add_argument("--instances", type=Path, required=True, help="块实例 JSON")
    ap.add_argument("--sheets", type=Path, required=True, help="plan_sheets.py 产出的 图框清单.csv")
    ap.add_argument("--sheet-keyword", default="火灾自动报警平面图", help="目标平面图名关键词")
    ap.add_argument("--outdir", type=Path, required=True)
    args = ap.parse_args()

    raw = list(csv.DictReader(open(args.legend, encoding="utf-8-sig")))
    items = clean_legend(raw)
    if not items:
        print("[ERROR] 图例清洗后为 0 项（检查图例清单原始 CSV）", file=sys.stderr)
        return 2

    blkdata = json.loads(args.blocks.read_text(encoding="utf-8"))
    blocks = {b["name"]: b for b in blkdata.get("blocks", [])}
    FP = build_fingerprints(blocks)

    sheets = list(csv.DictReader(open(args.sheets, encoding="utf-8-sig")))
    target = [s for s in sheets if args.sheet_keyword in (s.get("图名", "") or "")]
    if not target:
        print(f"[ERROR] 图框清单中无图名含「{args.sheet_keyword}」的平面图", file=sys.stderr)
        return 2
    ins_d = json.loads(args.instances.read_text(encoding="utf-8"))
    ins = ins_d.get("instances") or ins_d.get("inspect", {}).get("instances", [])

    def which_sheet(x: dict):
        for s in target:
            if float(s["xmin"]) <= x["x"] <= float(s["xmax"]) and float(s["ymin"]) <= x["y"] <= float(s["ymax"]):
                return s
        return None

    plan_eq = []
    for x in ins:
        s = which_sheet(x)
        if s and str(x.get("layer", "")).startswith("EQUIP"):
            y = dict(x)
            y["_sheet"] = s["图号"]
            plan_eq.append(y)
    plan_blocks = Counter(x["block_name"] for x in plan_eq)
    # (块, 标注字母) 粒度计数：同形异义靠标注字母分（1.0.33）
    plan_by_code = Counter((x["block_name"], ((x.get("attribs") or {}).get("$TEXT$") or "").strip())
                           for x in plan_eq)
    legend_blocks = {it["符号块"] for it in items}

    # 1.0.33 身份口径：属性A自述只作辅助信息，不参与身份判定。
    # 识别等级：指纹确定（同块且标注字母一致；图例行无标注字母时同块即定）/
    #           待确认（同形异义标注缺失或不符；异块几何相似≥0.90）/
    #           未识别（图例未收录且几何不相似）——模板确定由 plan_template_match.py 第三通道补充。
    for it in items:
        b = it["符号块"]
        code = (it.get("标注") or "").strip()
        it["指纹点数"] = FP[b]["n"] if b in FP else 0
        it["平面块"] = b
        n = sum(c for (blk, cd), c in plan_by_code.items() if blk == b and (not code or cd == code))
        it["平面实例数"] = n
        if n == 0:
            other = plan_blocks.get(b, 0) or sum(1 for x in ins if x["block_name"] == b)
            it["识别等级"] = "平面未见（其他图出现）" if other else "平面未见（全图未见）"
            it["相似度"] = ""
        else:
            siblings = [r for r in items if r["符号块"] == b]
            if len(siblings) > 1 and not code:
                it["识别等级"] = "待确认（同形异义：图例行无标注字母）"
            else:
                it["识别等级"] = "指纹确定"
            it["相似度"] = 1.0
        it["匹配档"] = it["识别等级"]

    # 同块但标注字母缺失/不符的实例：不落入任何图例行 → 待确认（不许凭符号形状定身份）
    covered = Counter()
    for it in items:
        if it["识别等级"] != "指纹确定":
            continue
        b = it["符号块"]
        code = (it.get("标注") or "").strip()
        if code:
            covered[(b, code)] += it["平面实例数"]
        else:
            for (blk, cd), c in plan_by_code.items():
                if blk == b:
                    covered[(blk, cd)] += c
    unmatched = []
    for (b, cd), cnt in sorted(plan_by_code.items(), key=lambda kv: (-kv[1], kv[0])):
        if b not in legend_blocks or covered.get((b, cd)):
            continue
        rows_same = [r for r in items if r["符号块"] == b]
        codes_avail = " / ".join(sorted({(r.get("标注") or "").strip() or "(无)" for r in rows_same}))
        unmatched.append(dict(
            平面块=b, 实例标注=cd or "(空)", 实例数=cnt, 属性A自述="",
            最佳图例=rows_same[0]["图例名称"] if rows_same else "", 最佳图例块=b,
            相似度=1.0, 识别等级="待确认（同形异义：标注缺失或不符）", 指纹点数=FP[b]["n"] if b in FP else 0,
            图例行标注=codes_avail, 身份依据="同块但标注字母未核对到图例行（属性A不作身份依据）",
        ))
    for b, cnt in plan_blocks.most_common():
        if b in legend_blocks:
            continue
        best, bs = None, 0.0
        for it in items:
            s = sim(FP, b, it["符号块"])
            if s > bs:
                bs, best = s, it
        vals = Counter(((x.get("attribs") or {}).get("A") or "").strip() for x in plan_eq if x["block_name"] == b)
        a_self = " / ".join(f"{k or '(空)'}×{v}" for k, v in vals.most_common(4))
        # 属性A自述只作辅助信息记录（1.0.33），不再作为身份依据
        tier = "待确认（几何相似，标注未核）" if bs >= 0.90 else "未识别"
        unmatched.append(dict(
            平面块=b, 实例标注="", 实例数=cnt, 属性A自述=a_self,
            最佳图例=best["图例名称"] if best else "", 最佳图例块=best["符号块"] if best else "",
            相似度=round(bs, 3), 识别等级=tier, 指纹点数=FP[b]["n"] if b in FP else 0,
            图例行标注="", 身份依据="图例未收录该块；几何指纹相似度 %.3f；属性A仅辅助" % bs,
        ))

    args.outdir.mkdir(parents=True, exist_ok=True)
    fields = ["序号", "侧", "y", "图例名称", "安装方式", "标注", "符号块", "符号图层",
              "属性A", "属性B", "属性REMARK", "指纹点数", "平面实例数", "识别等级", "匹配档", "相似度"]
    with open(args.outdir / "02-图例映射表.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for it in items:
            w.writerow({k: it.get(k, "") for k in fields})
    ufields = ["平面块", "实例标注", "实例数", "属性A自述", "最佳图例", "最佳图例块", "相似度",
               "识别等级", "指纹点数", "图例行标注", "身份依据"]
    with open(args.outdir / "02-平面未匹配块清单.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=ufields)
        w.writeheader()
        w.writerows(unmatched)

    tiers = Counter(it["识别等级"] for it in items)
    pend = [u for u in unmatched if u["识别等级"].startswith("待确认")]
    unk = [u for u in unmatched if u["识别等级"] == "未识别"]
    inst_tier = Counter()
    for it in items:
        inst_tier[it["识别等级"]] += it["平面实例数"]
    for u in unmatched:
        inst_tier[u["识别等级"]] += u["实例数"]
    summary = {
        "目标平面图": [s["图号"] for s in target],
        "图例项数": len(items),
        "指纹确定项数": tiers.get("指纹确定", 0),
        "待确认项数": sum(v for k, v in tiers.items() if k.startswith("待确认")),
        "平面未见项数": sum(v for k, v in tiers.items() if k.startswith("平面未见")),
        "平面未见": [it["图例名称"] for it in items if it["识别等级"].startswith("平面未见")],
        "平面EQUIP实例总数": len(plan_eq),
        "实例按识别等级拆分": dict(inst_tier),
        "指纹确定覆盖实例": inst_tier.get("指纹确定", 0),
        "平面块种数": len(plan_blocks),
        "未匹配块": {
            "待确认": {"种": len(pend), "实例": sum(u["实例数"] for u in pend),
                       "块": [u["平面块"] for u in pend]},
            "未识别": {"种": len(unk), "实例": sum(u["实例数"] for u in unk),
                       "块": [u["平面块"] for u in unk]},
        },
        "身份口径（1.0.33）": "图例一行=完整身份定义（符号+标注字母+名称+参数+安装方式）；"
                          "平面实例须符号几何+邻近标注字母双重对到图例行；属性A自述只作辅助信息，不作身份依据；"
                          "模板确定由 plan_template_match.py 第三通道补充",
        "等级定义": {"指纹确定": "图例同块且标注字母一致（图例行无标注字母时同块即定）",
                  "待确认": "同块但标注字母缺失/不符（同形异义），或异块几何相似≥0.90 —— 须模板匹配/人工核标注后才可定身份",
                  "未识别": "图例未收录且几何不相似，列出不猜，计未覆盖"},
    }
    (args.outdir / "02-图例映射汇总.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"图例项 {len(items)}（清洗后）｜指纹确定 {summary['指纹确定项数']} 项 / 覆盖实例 "
          f"{summary['指纹确定覆盖实例']}/{len(plan_eq)}｜平面未见 {summary['平面未见项数']} 项")
    print(f"平面块 {len(plan_blocks)} 种：未匹配 {len(unmatched)} 组 = 待确认 {len(pend)} 组/"
          f"{sum(u['实例数'] for u in pend)} 实例 + 未识别 {len(unk)} 组/{sum(u['实例数'] for u in unk)} 实例")
    print("实例按识别等级拆分：", dict(inst_tier))
    for u in pend + unk:
        print(f"  {u['实例数']:4d} {u['平面块']:26s} {u['实例标注'] or '(空)':6s} {u['识别等级']:22s} {u['属性A自述'][:24]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
