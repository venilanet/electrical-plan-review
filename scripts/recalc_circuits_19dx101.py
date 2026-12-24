#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用 19DX101-1 表库（含 2026-12-24 补表口径）对真实项目（项目A）逐回路复核 Ib ≤ In ≤ Iz 并留痕（阶段4）

输入：逐电箱逐回路核查结果.csv（117 行：图号/电箱/回路/开关/整定/线缆规格/截面/敷设/Pe/原判定）
输出：载流量复核-逐回路.csv + 载流量复核-汇总.json + 新判FAIL清单.csv

口径（使用者 2026-12-24 定）：
  - 电缆：表6-9 为三芯表；**4 芯/5 芯/4+1 芯直接按三芯表同截面值查**（留痕「4/5 芯按三芯表」），不再因芯数 BLOCKED；
    型号 YJY 按 YJV（WDZ/WDZC/WDZCN/ZR/NH 等前缀不改变表6-9口径）；**矿物绝缘电缆（NW-YTTW-BT / BTTZ / BBTRZ 等）按 YJV 表查**（使用者 2026-12-24 批复口径，坐标留痕，不编造矿物绝缘专用表）；
    敷设标注 CT/MR/WS（桥架/线槽/沿墙明敷）按「空气中」。
  - 电线：WDZ-BYJ 90℃ 穿管载流量查表9.3-16（B1）：**3 芯按「每管二线」、5 芯按「每管四线」**（4 芯按「每管三线」同原则；保护线不计带负荷根数）；
    四线列 150mm² 及以上与五线列原表无载流量 → BLOCKED 写明。
  - 默认口径：环境 35℃；多回路降低系数（使用者 2026-12-24 补充）：
      ① 图纸注明排列+回路数 → 查表6.27；
      ② 标注管敷设（JDG/PC/SC/MT）→ 按 1.0；
      ③ 该电箱只有 1 个出线回路 → 按 1.0；
      ④ 未标管敷设 → 默认 0.72。
  - 穿管管径校核（使用者整理版《穿管.pdf》，2026-12-24 批复）：标注管径 < 保护管选择表最小 SC 管径 → FAIL 并给最小值；
    ≥ 最小值 → PASS（放大一级不判错）；JDG/PC/SC 按公称直径与 SC 对照；表外或管径缺失 → BLOCKED 不估数。
  - 校核链：Iz = 表载流量 × 系数；In ≤ Iz；Ib（无计算电流数据时标未验算）。
  - 判定改变必须给出查表坐标；BLOCKED 不写成「违反」；原 FAIL 不被静默改写。
  - 人工复核（礼貌留痕，不抹载流量链结果）：`references/data/19DX101-1/人工复核记录.csv` 命中且结论「通过」时，
    本次校核保留 FAIL（真实算得 Iz < In），综合判定改 `PASS(人工复核)` 并写「人工复核依据」。
"""
from __future__ import annotations
import argparse, csv, json, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lookup_19dx101 as L
import lookup_conduit as C

REASON = {
    "R1": ("电缆型号/芯数不在表6-9口径（3/4/5/4+1 芯，YJV/YJY 及 WDZ/ZR/NH 前缀型）", "补对应型号载流量表或给定口径"),
    "R2": ("电线非 WDZ-BYJ 或芯数不在表9.3-16映射（3/4/5 芯）", "按 3/4/5 芯映射或补对应表"),
    "R3": ("其他型号未列入表6-9口径（矿物绝缘 YTTW/BTTZ/BBTRZ 已按 YJV 表查，不计 R3）", "另行给定该型号载流量表或口径"),
    "R4": ("缺线缆规格", "补图纸线缆标注后重算"),
    "R5": ("备用回路/进线候选：不参与出线回路校核（原判定 N/A）", "—"),
    "R6": ("电线穿管最小管径表6.34/6.35 缺（页6-29 截图未收到）", "补 6-29 页表6.34/表6.35 截图"),
    "R7": ("敷设方式无法对应表6-9三种敷设（空气中/明敷导管内/隔热墙导管内）", "图纸明确敷设方式或另行给定口径"),
    "R8": ("表9.3-16 原表空白（四线列150mm²及以上、五线列无载流量）", "补更大截面/五线载流量表或另行给定口径"),
    "OK": ("可查表（已给出查表坐标与 Iz）", "—"),
}

DEFAULT_OVERRIDES = (Path(__file__).resolve().parent.parent
                     / "references/data/19DX101-1/人工复核记录.csv")


def _load_overrides(path=None):
    """读人工复核记录（图号,电箱编号,回路编号）→ 行。"""
    p = Path(path) if path else DEFAULT_OVERRIDES
    if not p.is_file():
        return {}
    with p.open(encoding="utf-8-sig") as f:
        return {(r.get("图号", "").strip(), r.get("电箱编号", "").strip(), r.get("回路编号", "").strip()): r
                for r in csv.DictReader(f) if (r.get("图号") or "").strip()}


# 敷设标注 → 表6-9 敷设方式（桥架/线槽/沿墙明敷按「空气中」；导管按「明敷的导管内」）
CONDUIT_TOKENS = ("PC", "JDG", "SC", "MT")
SURFACE_TOKENS = ("CT", "MR", "WS", "CE", "FT", "WFS")


def classify(spec: str):
    """返回类型/型号/芯数文本/截面/敷设标注/穿管标注。"""
    s = (spec or "").strip()
    if not s:
        return {"kind": "missing", "model": "", "cores": "", "section": "", "laying": "", "conduit": ""}
    up = s.upper()
    conduit = ""
    m = re.search(r"(JDG|PC|SC|MT)\s*[-]?\s*(\d{2,3})", up)
    if m:
        conduit = f"{m.group(1)}{m.group(2)}"
    # 型号：开头到芯数/截面之前
    model = re.split(r"[- ](?=\d|B1|3\s*[\*x×(\[]|5\s*[\*x×(\[])|\s+(?=\d)", s, maxsplit=1)[0]
    model = model.strip()
    cores, section = "", ""
    m = re.search(r"(\d)\s*[\(（]\s*1\s*[x×\*]\s*(\d+(?:\.\d+)?)", s)  # 3(1x16)
    if m:
        cores, section = f"{m.group(1)}芯", m.group(2)
    else:
        m = re.search(r"(\d)\s*[x×\*]\s*(\d+(?:\.\d+)?)\s*\+\s*1\s*[x×\*]\s*(\d+(?:\.\d+)?)", s)  # 4x120+1x70
        if m:
            cores, section = f"{m.group(1)}+1芯", m.group(2)
        else:
            m = re.search(r"(\d)\s*[x×\*]\s*(\d+(?:\.\d+)?)", s)  # 5x6 / 3*4 / 3x2.5
            if m:
                cores, section = f"{m.group(1)}芯", m.group(2)
    lay = ""
    for tok in ("MR", "CT", "WS", "CE", "FT", "WFS", "PC", "JDG", "SC", "WC", "FC", "CC"):
        if re.search(r"(?<![A-Z])" + tok + r"(?![A-Z])", up):
            lay += ("/" if lay else "") + tok
    if ("YJY" in up or "YJV" in up or "YJLV" in up or "YJLY" in up
            or any(t in up for t in ("YTTW", "BTTZ", "BBTRZ", "BTTQ", "BTTV"))):
        kind = "cable"
    elif "BYJ" in up or "BV" in up:
        kind = "wire"
    else:
        kind = "other"
    return {"kind": kind, "model": model, "cores": cores, "section": section, "laying": lay, "conduit": conduit}


def _core_num(cores_text: str):
    m = re.match(r"(\d)", str(cores_text))
    return int(m.group(1)) if m else None


def coverage(spec: str):
    """返回 (原因码, 是否可查表, 分类结果)。"""
    c = classify(spec)
    if c["kind"] == "missing":
        return "R4", False, c
    if c["kind"] == "other":
        return "R3", False, c
    cnum = _core_num(c["cores"])
    if c["kind"] == "wire":
        if "BYJ" not in spec.upper():
            return "R2", False, c
        if cnum not in (3, 4, 5) or not c["section"]:
            return "R2", False, c
        return "OK", True, c
    # cable
    if cnum in (3, 4, 5) and c["section"]:
        return "OK", True, c
    return "R1", False, c


def _verdict_norm(v: str) -> str:
    return "PASS" if str(v).startswith("PASS") else ("FAIL" if v == "FAIL" else v)


def _box_outgoing_counts(rows):
    """每个电箱的有效出线回路数（不含进线、不含原判定 N/A 的备用）。"""
    from collections import Counter
    cnt = Counter()
    for r in rows:
        rid = str(r.get("回路编号", "") or "")
        use = str(r.get("回路用途", "") or "")
        if "进线" in rid or "进线" in use:
            continue
        if str(r.get("判定", "") or "") == "N/A":
            continue
        cnt[(r.get("图号", ""), r.get("电箱编号", ""))] += 1
    return cnt


def recalc_row(r, outgoing_count=None):
    spec = r.get("线缆规格", "")
    reason, can_lookup, c = coverage(spec)
    old = r.get("判定", "")
    row = {
        "图号": r.get("图号", ""), "电箱编号": r.get("电箱编号", ""), "回路编号": r.get("回路编号", ""),
        "回路用途": r.get("回路用途", ""), "开关": r.get("开关", ""), "整定In_A": r.get("整定In_A", ""),
        "Ib_A": r.get("计算电流Ib_A", "") or "",
        "线缆规格": spec, "线缆型号": c["model"], "芯数判定": c["cores"], "截面_mm2": r.get("线缆截面_mm2", "") or c["section"],
        "敷设标注": r.get("敷设方式", "") or c["laying"], "穿管标注": c["conduit"],
        "原判定": old, "原判定摘要": (r.get("判定说明", "") or "")[:60],
        "查表方法": "", "查表载流量_A": "", "查表坐标": "", "多回路系数": "", "校正后Iz_A": "",
        "本次校核": "BLOCKED", "综合判定": old,
        "原因码": reason, "原因说明": REASON[reason][0], "建议补表": REASON[reason][1],
        "管径校核": "", "最小管径_SC_mm": "", "标注管径_mm": "", "管径依据": "",
        "人工复核": "", "人工复核依据": "",
    }
    if old == "N/A":
        row.update({"本次校核": "N/A", "综合判定": "N/A", "原因码": "R5", "原因说明": REASON["R5"][0], "建议补表": "—"})
        row["与旧校核差异"] = "一致（N/A 不参与出线回路校核）"
        return row

    if can_lookup and c["kind"] == "wire":
        cnum = _core_num(c["cores"])
        res = L.wdz_byj_check(section=c["section"], In=float(r.get("整定In_A") or 0), Ib=None, cores=cnum,
                              conduit=bool(c["conduit"]), outgoing_count=outgoing_count)
        if res.get("status") == "BLOCKED":
            if "空白" in res.get("reason", "") or "原表" in res.get("reason", ""):
                row.update({"原因码": "R8", "原因说明": res.get("reason", "")})
            else:
                row.update({"原因码": "R2", "原因说明": res.get("reason", "")})
        else:
            _fill_ok(row, res)
            mode = {3: "每管二线", 4: "每管三线", 5: "每管四线"}[cnum]
            row["查表方法"] = f"表9.3-16 {mode}（{cnum}芯→{mode}，B1，90℃）"
    elif can_lookup and c["kind"] == "cable":
        cnum = _core_num(c["cores"])
        lay = "空气中"
        if c["conduit"]:
            lay = "明敷的导管内"
        res = L.ampacity_check(section=c["section"], In=float(r.get("整定In_A") or 0), Ib=None,
                               model=c["model"], cores=c["cores"], material="铜芯", laying=lay,
                               conduit=bool(c["conduit"]), outgoing_count=outgoing_count)
        if res.get("status") == "BLOCKED":
            if "敷设" in res.get("reason", ""):
                row.update({"原因码": "R7", "原因说明": res.get("reason", "")})
            else:
                row.update({"原因码": "R1", "原因说明": res.get("reason", "")})
        else:
            _fill_ok(row, res)
            mineral = any(t in c["model"].upper() for t in ("YTTW", "BTTZ", "BBTRZ", "BTTQ", "BTTV"))
            row["查表方法"] = (f"表6-9 三芯表 {lay}" + ("；4/5/4+1 芯按三芯表" if cnum != 3 else "")
                               + (f"；矿物绝缘 {c['model']} 按 YJV 表查（使用者 2026-12-24 批复口径）" if mineral
                                  else f"；{c['model']} 按 YJV/YJY 口径"))

    # 穿管管径校核（使用者整理版保护管选择表；独立于载流量链）
    conduit_fail = False
    if c["conduit"] and spec:
        cr = C.conduit_check(
            spec, c["conduit"], model=c["model"],
            fire=("消防" in str(r.get("回路用途", "")) or "WDZN" in spec.upper() or "NH" in spec.upper()),
        )
        row["管径校核"] = cr["status"]
        if cr["status"] == "BLOCKED":
            row["管径依据"] = cr.get("reason", "")
        else:
            row["最小管径_SC_mm"] = cr["min_SC"]
            row["标注管径_mm"] = cr["marked_mm"]
            row["管径依据"] = (cr["coord"] + ("；" + cr["size_note"] if cr["status"] == "PASS" else "；" + cr["reason"]))
        conduit_fail = cr["status"] == "FAIL"

    # 综合判定：原 FAIL 保留；原 BLOCKED 只有载流量链判出 PASS/FAIL 才变；管径 FAIL 一律判 FAIL
    if conduit_fail and row["综合判定"] != "N/A":
        pass  # 下方统一写 FAIL 与差异说明
    if old == "FAIL":
        row["综合判定"] = "FAIL"
        if row["本次校核"] != "BLOCKED" and row["本次校核"] != "N/A":
            row["与旧校核差异"] = (f"综合判定不变（原 FAIL 判据为电能表额定最大电流 60A < 整定 In 63A，属非载流量判据，保留）；"
                              f"载流量链本次 {row['本次校核']}，查表坐标 {row['查表坐标']}（不改变原 FAIL）")
        else:
            row["与旧校核差异"] = "综合判定不变（原 FAIL 为非载流量判据）；载流量链仍 BLOCKED：" + row["原因说明"]
    elif old == "BLOCKED":
        if row["本次校核"] in ("PASS", "FAIL"):
            row["综合判定"] = row["本次校核"]
            row["与旧校核差异"] = f"判定变化：BLOCKED → {row['本次校核']}（查表坐标 {row['查表坐标']}；Iz={row['校正后Iz_A']}A）"
        elif row["本次校核"].startswith("PASS"):
            row["综合判定"] = "PASS"
            row["与旧校核差异"] = f"判定变化：BLOCKED → PASS（仅 In≤Iz，Ib 未验算；查表坐标 {row['查表坐标']}；Iz={row['校正后Iz_A']}A）"
        else:
            row["综合判定"] = "BLOCKED"
            row["与旧校核差异"] = "判定一致（仍 BLOCKED）；原因：" + row["原因说明"]
    elif old == "N/A":
        row["综合判定"] = "N/A"
        row["与旧校核差异"] = "一致（N/A 不参与出线回路校核）"
    if conduit_fail and row["综合判定"] != "N/A":
        row["综合判定"] = "FAIL"
        suffix = f"；管径校核 FAIL：{row['管径依据']}"
        row["与旧校核差异"] = (row["与旧校核差异"] + suffix) if row["与旧校核差异"] else ("判定变化：管径校核 FAIL" + suffix)
    return row


def _fill_ok(row, res):
    st = res.get("steps", [])
    partial = res.get("status") == "PARTIAL" or "Ib 未验算" in res.get("verdict", "")
    row.update({
        "本次校核": res.get("verdict", ""),
        "查表载流量_A": st[0].get("value", "") if st else "",
        "查表坐标": st[0].get("coord", "") if st else "",
        "多回路系数": st[1].get("value", "") if len(st) > 1 else "",
        "系数依据": (st[1].get("coord", "") if len(st) > 1 else ""),
        "校正后Iz_A": res.get("Iz", ""),
        "原因码": "PARTIAL" if partial else "OK",
        "原因说明": "仅In≤Iz已验算，Ib≤In未提供计算电流，不得作完整通过" if partial else REASON["OK"][0],
        "建议补表": "—",
    })


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--circuits", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--overrides", default=None, help="人工复核记录 CSV（默认 references/data/19DX101-1/人工复核记录.csv）")
    a = ap.parse_args()
    outdir = Path(a.out); outdir.mkdir(parents=True, exist_ok=True)
    with open(a.circuits, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    counts = _box_outgoing_counts(rows)
    out_rows = [recalc_row(r, outgoing_count=counts.get((r.get("图号", ""), r.get("电箱编号", "")))) for r in rows]
    # 人工复核（不抹载流量链结果：本次校核保留真实 FAIL，综合判定改 PASS(人工复核)）
    ov = _load_overrides(a.overrides)
    manual_pass = []
    for r in out_rows:
        o = ov.get((r.get("图号", "").strip(), r.get("电箱编号", "").strip(), r.get("回路编号", "").strip()))
        if not o or str(o.get("人工复核结论", "")).strip() != "通过":
            continue
        if r["本次校核"] == "FAIL":
            r["人工复核"] = f"通过（使用者 {o.get('复核日期', '')} 复核）"
            r["人工复核依据"] = o.get("复核依据", "")
            r["综合判定"] = "PASS(人工复核)"
            r["与旧校核差异"] = (f"判定变化：BLOCKED → PASS（人工复核）：载流量链算得 Iz={r['校正后Iz_A']}A < In {r['整定In_A']}A"
                              f"（查表坐标 {r['查表坐标']}；差 {abs(float(r['校正后Iz_A']) - float(r['整定In_A'])):.2f}A）；"
                              f"{o.get('复核依据', '')}（复核日期 {o.get('复核日期', '')}）")
            manual_pass.append(r)
    cols = ["图号", "电箱编号", "回路编号", "回路用途", "开关", "整定In_A", "Ib_A", "线缆规格", "线缆型号",
            "芯数判定", "截面_mm2", "敷设标注", "穿管标注", "原判定", "原判定摘要", "查表方法", "本次校核", "综合判定",
            "原因码", "原因说明", "查表载流量_A", "查表坐标", "多回路系数", "系数依据", "校正后Iz_A", "与旧校核差异", "建议补表",
            "管径校核", "最小管径_SC_mm", "标注管径_mm", "管径依据", "人工复核", "人工复核依据"]
    with (outdir / "载流量复核-逐回路.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols); w.writeheader()
        for r in out_rows:
            w.writerow({k: r.get(k, "") for k in cols})
    from collections import Counter
    by_reason = Counter(r["原因码"] for r in out_rows)
    by_verdict = Counter(r["本次校核"] for r in out_rows)
    new_verdict = Counter(r["综合判定"] for r in out_rows)
    changed = [r for r in out_rows if r["综合判定"] != r["原判定"]]
    new_fail = [r for r in out_rows if r["原判定"] == "BLOCKED" and r["综合判定"] == "FAIL"]
    new_pass_strict = [r for r in out_rows if r["原判定"] == "BLOCKED" and r["综合判定"] == "PASS"]
    new_pass = [r for r in out_rows if r["原判定"] == "BLOCKED" and r["综合判定"].startswith("PASS")]
    old_fail_n = sum(1 for r in out_rows if r["原判定"] == "FAIL")
    can = sum(1 for r in out_rows if r["原因码"] == "OK")
    non_na = sum(1 for r in out_rows if r["原判定"] != "N/A")
    tail_cols = ["图号", "电箱编号", "回路编号", "线缆规格", "整定In_A", "查表坐标", "查表载流量_A",
                 "多回路系数", "系数依据", "校正后Iz_A", "本次校核", "原因码"]
    with (outdir / "新判FAIL清单.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=tail_cols); w.writeheader()
        for r in new_fail:
            w.writerow({k: r.get(k, "") for k in tail_cols})
    with (outdir / "判定变化明细.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=tail_cols + ["原判定", "综合判定", "人工复核", "与旧校核差异"]); w.writeheader()
        for r in changed:
            w.writerow({**{k: r.get(k, "") for k in tail_cols}, "原判定": r["原判定"],
                        "综合判定": r["综合判定"], "人工复核": r["人工复核"], "与旧校核差异": r["与旧校核差异"]})
    mp_cols = ["图号", "电箱编号", "回路编号", "线缆规格", "整定In_A", "查表坐标", "查表载流量_A", "多回路系数",
               "系数依据", "校正后Iz_A", "本次校核", "人工复核", "人工复核依据", "原判定", "综合判定"]
    with (outdir / "人工复核通过清单.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=mp_cols); w.writeheader()
        for r in manual_pass:
            w.writerow({k: r.get(k, "") for k in mp_cols})
    summary = {
        "input": str(Path(a.circuits).resolve()), "total": len(out_rows),
        "能查表条数": can, "能算比例_占全部": round(can / len(out_rows), 4) if out_rows else 0,
        "能算比例_占非N/A": round(can / non_na, 4) if non_na else 0,
        "本次校核分布": dict(by_verdict), "原因码分布": dict(by_reason),
        "原因说明": {k: REASON[k] for k in by_reason},
        "判定变化条数": len(changed), "新判PASS条数": len(new_pass_strict),
        "新判PASS含人工复核": len(new_pass), "人工复核通过条数": len(manual_pass),
        "新判FAIL条数": len(new_fail),
        "人工复核": [{"电箱编号": r["电箱编号"], "回路编号": r["回路编号"], "规格": r["线缆规格"],
                  "In": r["整定In_A"], "Iz": r["校正后Iz_A"], "依据": r["人工复核依据"]} for r in manual_pass],
        "旧判定分布": dict(Counter(r["原判定"] for r in out_rows)),
        "综合判定分布": dict(new_verdict),
        "默认口径": dict(L.defaults(), 多回路系数规则="标注管敷设→1.0；电箱仅1个出线回路→1.0；未标管且多回路→默认0.72；图纸注明排列+回路数→查表6.27（使用者 2026-12-24 口径）"),
        "系数分布": dict(Counter(str(r.get("多回路系数", "")) for r in out_rows)),
        "管径校核分布": dict(Counter(str(r.get("管径校核", "")) for r in out_rows)),
        "结论": (f"{len(out_rows)} 条中 {can} 条可完成载流量查表并给出 In≤Iz 判定（占全部 {can/len(out_rows):.1%}，占非 N/A {can/non_na:.1%}）；"
               f"剩余不可算按原因：R3 矿物绝缘等 {by_reason.get('R3',0)}、R4 缺规格 {by_reason.get('R4',0)}、"
               f"R5 备用/进线 N/A {by_reason.get('R5',0)}、R8 原表空白 {by_reason.get('R8',0)}、其他 {by_reason.get('R1',0)+by_reason.get('R2',0)+by_reason.get('R7',0)}。"
               f"新判 PASS {len(new_pass_strict)} 条 + 人工复核通过 {len(manual_pass)} 条（载流量链保留 FAIL，综合判定 PASS(人工复核)）、"
               f"新判 FAIL {len(new_fail)} 条；原 FAIL {old_fail_n} 条保留并附载流量链结果。"
               "注：多回路系数据使用者 2026-12-24 补充口径：标注管敷设按1.0、电箱仅1个出线回路按1.0、未标管多回路默认0.72；"
               "Ib（计算电流）原清单全列为空，本次仅验 In≤Iz，Ib≤In 标未验算；穿管管径按使用者整理版《穿管.pdf》保护管选择表校核，表外规格标 BLOCKED 不估数。"),
    }
    (outdir / "载流量复核-汇总.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("total", "能查表条数", "能算比例_占全部", "能算比例_占非N/A",
                                              "本次校核分布", "原因码分布", "判定变化条数", "新判PASS条数",
                                              "新判FAIL条数", "旧判定分布", "综合判定分布")}, ensure_ascii=False, indent=2))
    print("written", outdir / "载流量复核-逐回路.csv")
    print("新判FAIL:", [(r["图号"], r["电箱编号"], r["回路编号"], r["线缆规格"], r["整定In_A"], r["校正后Iz_A"]) for r in new_fail])
    print("新判PASS(含人工复核):", len(new_pass))


if __name__ == "__main__":
    main()
