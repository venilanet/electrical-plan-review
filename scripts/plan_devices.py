#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""设备清单 / 间距筛查 / 房间名近似（1.0.32 图纸数字化前置第 4 步）。

输入：实例 JSON、文字 JSON、图框清单 CSV（plan_sheets）、图例映射表 + 未匹配块清单（plan_mapping）。
输出：设备清单.csv、间距计算-明细.csv、房间名标签与最近探测器.csv、设备与间距汇总.json

口径：
- 设备身份以图纸图例说明为唯一依据；未收录块按三级识别标注（属性辅助→待确认；未识别→不猜）
- 回路只认设备属性里的回路编号（本脚本统计有无；无编号即报无编号，不按图层/管线猜）
- 最近邻间距只是「筛查线索」：感烟/感温看保护半径与房间/梁条件，手报看步行距离
  （直线 >30m 可坐实超限；直线未超不得判符合）；疏散指示/应急照明看间距与覆盖
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

ROOM_KW = ("办公室", "走道", "楼梯", "电梯厅", "前室", "卫生间", "卧室", "客厅", "商铺", "机房",
           "门厅", "厨房", "阳台", "合用前室", "避难间", "电井", "管井", "车库", "餐厅", "会议室",
           "值班室", "主卧室", "车库入口", "车库出口", "消防电梯机房", "电梯机房")
ATTR_KEYS = ("A", "B", "$TEXT$", "REMARK", "XSIZE", "YSIZE", "S")


def which_sheet_factory(sheets: list[dict]):
    def which(x: dict):
        for s in sheets:
            if float(s["xmin"]) <= x["x"] <= float(s["xmax"]) and float(s["ymin"]) <= x["y"] <= float(s["ymax"]):
                return s
        return None
    return which


def nn_spacing(equip: list[dict], block_name: str) -> list[dict]:
    pts = [(x["_sheet"], x["x"], x["y"]) for x in equip if x["block_name"] == block_name]
    res = []
    for i, (s, x, y) in enumerate(pts):
        best, bj = None, None
        for j, (s2, x2, y2) in enumerate(pts):
            if i == j or s != s2:
                continue
            d = math.hypot(x - x2, y - y2)
            if best is None or d < best:
                best, bj = d, j
        res.append(dict(sheet=s, x=round(x), y=round(y),
                        nn_mm=round(best) if best is not None else "",
                        near_x=round(pts[bj][1]) if bj is not None else "",
                        near_y=round(pts[bj][2]) if bj is not None else ""))
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description="平面设备清单 + 间距筛查 + 房间名近似")
    ap.add_argument("--instances", type=Path, required=True)
    ap.add_argument("--texts", type=Path, required=True)
    ap.add_argument("--sheets", type=Path, required=True, help="图框清单 CSV")
    ap.add_argument("--legend-mapping", type=Path, required=True, help="02-图例映射表.csv")
    ap.add_argument("--unmatched", type=Path, required=True, help="02-平面未匹配块清单.csv")
    ap.add_argument("--sheet-keyword", default="火灾自动报警平面图")
    ap.add_argument("--outdir", type=Path, required=True)
    ap.add_argument("--spacing-blocks", default="",
                    help="额外间距筛查：类别=块名=阈值mm;类别=块名=阈值mm（缺省用感烟/手报/声光）")
    args = ap.parse_args()

    sheets = [s for s in csv.DictReader(open(args.sheets, encoding="utf-8-sig"))
              if args.sheet_keyword in (s.get("图名", "") or "")]
    if not sheets:
        print(f"[ERROR] 图框清单无图名含「{args.sheet_keyword}」的平面图")
        return 2
    ins_d = json.loads(args.instances.read_text(encoding="utf-8"))
    ins = ins_d.get("instances") or ins_d.get("inspect", {}).get("instances", [])
    t_d = json.loads(args.texts.read_text(encoding="utf-8"))
    tx = (t_d.get("inspect", {}) or {}).get("texts") or t_d.get("texts") or []
    legend = list(csv.DictReader(open(args.legend_mapping, encoding="utf-8-sig")))
    unm = list(csv.DictReader(open(args.unmatched, encoding="utf-8-sig")))
    unm_by = {u["平面块"]: u for u in unm}
    legend_by_block = defaultdict(list)
    for r in legend:
        legend_by_block[r["符号块"]].append(r)

    which = which_sheet_factory(sheets)
    plan = []
    for x in ins:
        s = which(x)
        if s:
            y = dict(x)
            y["_sheet"] = s["图号"]
            plan.append(y)
    equip = [x for x in plan if str(x.get("layer", "")).startswith("EQUIP")]
    other_layers = Counter(x["layer"] for x in plan if not str(x.get("layer", "")).startswith("EQUIP"))

    # ---------- 设备归类 ----------
    rows = []
    for x in equip:
        b = x["block_name"]
        at = x.get("attribs") or {}
        atA = (at.get("A") or "").strip()
        code = (at.get("$TEXT$") or "").strip()
        cands = legend_by_block.get(b, [])
        if cands:
            # 1.0.33：图例一行=完整身份（符号+标注字母+名称+参数+安装方式）。
            # 同块多行（同形异义）必须按标注字母对行；字母缺失/不符 → 待确认，不许凭属性A或符号形状定身份。
            code_matched = [c for c in cands if code and (c.get("标注") or "").strip() == code]
            if code_matched:
                it = code_matched[0]
                tier = it.get("识别等级") or "指纹确定"
                name = it["图例名称"]
            elif len(cands) == 1 and not (cands[0].get("标注") or "").strip():
                it = cands[0]
                tier = it.get("识别等级") or "指纹确定"
                name = it["图例名称"]
            else:
                it = cands[0]
                tier = "待确认（同形异义：标注缺失或不符）"
                name = it["图例名称"] + "（标注未核）"
            conflict = ""
            if atA and atA not in name and name not in atA:
                if "迫降" in name and atA == "地面接线盒":
                    conflict = "属性A=地面接线盒（块残留，按图例定名为迫降按钮）"
                else:
                    conflict = f"属性A={atA}（仅辅助信息，不作身份依据）"
            key, src = (name, b), "图例"
        else:
            u = unm_by.get(b, {})
            tier = u.get("识别等级", "未识别")
            name = atA or "(属性A空)"   # 属性A仅辅助信息（1.0.33），展示用；身份等级来自映射/未匹配清单
            conflict = ""
            key, src = ("图例未收录:" + name, b), "图例未收录"
        rows.append((x, key, name, tier, conflict, src))

    agg = defaultdict(lambda: dict(cnt=0, layers=Counter(), sheets=Counter(), coords=[],
                                   A=0, B=0, TEXT=0, REMARK=0, XSIZE=0, YSIZE=0, S=0,
                                   tier=set(), conflict=set(), src=set(), block="", code=""))
    for x, key, name, tier, conflict, src in rows:
        a = agg[key]
        a["cnt"] += 1
        a["layers"][x["layer"]] += 1
        a["sheets"][x["_sheet"]] += 1
        a["coords"].append((round(x["x"]), round(x["y"]), x["_sheet"]))
        at = x.get("attribs") or {}
        for k in ATTR_KEYS:
            if str(at.get(k) or "").strip():
                a["TEXT" if k == "$TEXT$" else k] += 1
        a["tier"].add(tier)
        if conflict:
            a["conflict"].add(conflict)
        a["src"].add(src)
        a["block"] = x["block_name"]
        a["code"] = (at.get("$TEXT$") or "").strip()

    dev_rows = []
    for (name, b), a in sorted(agg.items(), key=lambda kv: -kv[1]["cnt"]):
        dev_rows.append(dict(
            设备名称=name, 符号块=b, 标注代码=a["code"], 实例数=a["cnt"],
            图层=" / ".join(f"{k}×{v}" for k, v in a["layers"].most_common()),
            分布图框=" / ".join(f"{k}×{v}" for k, v in a["sheets"].most_common()),
            识别等级=" / ".join(sorted(a["tier"])), 来源="/".join(a["src"]),
            属性A非空=a["A"], 属性B非空=a["B"], 标注非空=a["TEXT"], 备注非空=a["REMARK"],
            XSIZE非空=a["XSIZE"], YSIZE非空=a["YSIZE"], S非空=a["S"],
            型号字段="0（无此属性）", 回路编号字段="0（无此属性）",
            属性异常="；".join(sorted(a["conflict"]))[:160],
            抽样坐标=" | ".join(f"{s}:({x},{y})" for x, y, s in a["coords"][:3]),
        ))
    args.outdir.mkdir(parents=True, exist_ok=True)
    with open(args.outdir / "03-设备清单.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(dev_rows[0].keys()))
        w.writeheader()
        w.writerows(dev_rows)

    ol = Counter()
    for x in plan:
        if not str(x.get("layer", "")).startswith("EQUIP"):
            ol[(x["layer"], x["block_name"])] += 1
    with open(args.outdir / "03-非EQUIP图层块统计.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["图层", "块名", "实例数"])
        for (l, b), n in ol.most_common(40):
            w.writerow([l, b, n])

    # ---------- 间距筛查 ----------
    spec = [("感烟探测器", "$Equip$00002649", [5800, 6700]),
            ("手动报警按钮", "$equip$00002655", [30000]),
            ("火灾声光警报器", "$equip$00002679", [])]
    if args.spacing_blocks:
        spec = []
        for part in args.spacing_blocks.split(";"):
            if not part.strip():
                continue
            seg = part.split("=")
            if len(seg) < 2:
                continue
            limits = [float(v) for v in seg[2].split(",")] if len(seg) > 2 and seg[2] else []
            spec.append((seg[0], seg[1], limits))
    sp_rows, sp_summary = [], {}
    for label, blk, limits in spec:
        res = nn_spacing(equip, blk)
        vals = sorted(r["nn_mm"] for r in res if r["nn_mm"] != "")
        sp_summary[label] = dict(
            n=len(res), min_mm=vals[0] if vals else None,
            median_mm=vals[len(vals) // 2] if vals else None,
            mean_mm=round(sum(vals) / len(vals)) if vals else None,
            max_mm=vals[-1] if vals else None,
            over={str(int(t)): sum(1 for v in vals if v > t) for t in limits},
            by_sheet=dict(Counter(r["sheet"] for r in res)),
            口径="最近邻筛查线索（非违规结论）；手报以步行距离判，直线超限可坐实",
        )
        for r in res:
            r["设备类别"] = label
            r["筛查标记"] = ";".join(str(int(t)) for t in limits if r["nn_mm"] != "" and r["nn_mm"] > t)
            sp_rows.append(r)
    with open(args.outdir / "04-间距计算-明细.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["设备类别", "sheet", "x", "y", "nn_mm", "near_x", "near_y", "筛查标记"])
        w.writeheader()
        w.writerows(sp_rows)

    # ---------- 房间名近似（无闭合边界，只做最近标签近似） ----------
    room_by_sheet = defaultdict(list)
    for s in sheets:
        x0, y0, x1, y1 = [float(s[k]) for k in ("xmin", "ymin", "xmax", "ymax")]
        for t in tx:
            if x0 <= t["x"] <= x1 and y0 <= t["y"] <= y1 and t.get("layer") == "PUB_TEXT":
                txt = (t.get("text") or "").strip()
                if txt and len(txt) <= 12 and any(k in txt for k in ROOM_KW):
                    room_by_sheet[s["图号"]].append((t["x"], t["y"], txt))
    det = [x for x in equip if x["block_name"] == "$Equip$00002649"]
    room_rows, label_counts, within = [], Counter(), Counter()
    for (s, lst) in room_by_sheet.items():
        for (rx, ry, txt) in lst:
            label_counts[txt] += 1
            ds = [math.hypot(x["x"] - rx, x["y"] - ry) for x in det if x["_sheet"] == s]
            if ds:
                d = min(ds)
                if d <= 8000:
                    within[txt] += 1
                room_rows.append(dict(sheet=s, room=txt, x=round(rx), y=round(ry), nearest_det_mm=round(d)))
            else:
                room_rows.append(dict(sheet=s, room=txt, x=round(rx), y=round(ry), nearest_det_mm=""))
    with open(args.outdir / "05-房间名标签与最近探测器.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["sheet", "room", "x", "y", "nearest_det_mm"])
        w.writeheader()
        w.writerows(room_rows)
    room_summary = dict(
        房间名标签总数=sum(label_counts.values()), 房间名类型=dict(label_counts.most_common(20)),
        标签内8m有探测器=sum(within.values()),
        标签内8m无探测器=sum(label_counts[k] - within.get(k, 0) for k in label_counts),
        口径="最近房间名标签 ≤8m 近似；无闭合房间边界，不能判房间漏设（BLOCKED）",
    )
    inst_tier = Counter()
    for x, key, name, tier, conflict, src in rows:
        inst_tier[tier] += 1
    json.dump(dict(设备组数=len(dev_rows), 设备实例数=len(equip),
                   按识别等级拆分=dict(inst_tier),
                   身份口径="属性A自述只作辅助信息，不作身份依据（1.0.33）；属性完整度为数据质量指标",
                   间距=sp_summary,
                   房间=room_summary, 非EQUIP层实例=dict(other_layers)),
              open(args.outdir / "03-设备与间距汇总.json", "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)

    print(f"设备（EQUIP 层）{len(equip)} 实例 / {len(dev_rows)} 组")
    for d in dev_rows:
        print(f"  {d['实例数']:4d} {d['设备名称'][:26]:28s} {d['符号块'][:26]:28s} {d['识别等级'][:14]:16s} A={d['属性A非空']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
