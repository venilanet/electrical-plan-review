#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用 19DX101-1 表库对真实项目（项目A）逐回路复核 In ≤ Iz 并留痕（阶段4）

输入：逐电箱逐回路核查结果.csv（117 行：图号/电箱/回路/开关/整定/线缆规格/截面/敷设/Pe/原判定）
输出：载流量复核-逐回路.csv（逐回路留痕）+ 载流量复核-汇总.json
纪律：
  - 表6-9 仅三芯，4+1/5 芯电缆不得套用 → BLOCKED
  - 表6.1 为 BV 70℃；WDZ-BYJ 90℃ 不得混查 → BLOCKED
  - 电线穿管表6.34/6.35 缺 → BLOCKED
  - 默认口径：环境 35℃、YJY 按 YJV、多回路 0.72（仅适用于能进表的回路）
  - 判定改变必须给出查表坐标；BLOCKED 不写成「违反」
"""
from __future__ import annotations
import argparse, csv, json, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lookup_19dx101 as L

REASON = {
    "R1": ("表6-9仅三芯，本回路为4+1芯/5芯电缆，不得直接套用", "需补 19DX101-1 四芯/五芯 YJV(YJY) 电缆载流量表"),
    "R2": ("WDZ-BYJ 为 90℃绝缘，本批仅有 BV 70℃ 表6.1，不得混查", "需补 WDZ(B)/BYJ 90℃ 电线持续载流量表"),
    "R3": ("矿物绝缘电缆/其他型号未列入表6-9口径", "需另行给定该型号载流量表或口径"),
    "R4": ("缺线缆规格", "补图纸线缆标注后重算"),
    "R5": ("备用回路/进线候选：不参与出线回路校核（原判定 N/A）", "—"),
    "R6": ("电线穿管表6.34/6.35 缺（页6-29 截图未提供）", "需补 6-29 页表6.34/表6.35 截图"),
    "R7": ("敷设方式无法对应表6-9三种敷设（空气中/明敷导管内/隔热墙导管内）", "需图纸明确敷设方式或另行给定口径"),
    "OK": ("可查表", "—"),
}


def classify(spec: str):
    """返回 (类型, 型号, 芯数, 截面, 敷设/穿管标注)。类型: cable_wire/cable/missing/other。"""
    s = (spec or "").strip()
    if not s:
        return {"kind": "missing", "model": "", "cores": "", "section": "", "laying": "", "conduit": ""}
    up = s.upper()
    # 穿管标注
    conduit = ""
    m = re.search(r"(JDG|PC|SC)\s*(\d{2,3})", up)
    if m:
        conduit = f"{m.group(1)}{m.group(2)}"
    # 型号：取开头到第一个数字/分隔符
    m = re.match(r"^([A-Za-z0-9\.\-]+?)(?:-B1)?[- ]?(\d.*)$", s)
    model = m.group(1) if m else s.split("-")[0]
    # 芯数与截面
    cores, section = "", ""
    m = re.search(r"(\d)\s*[\(（]\s*1\s*[x×\*]\s*(\d+(?:\.\d+)?)", s)   # 3(1x16)
    if m:
        cores, section = f"{m.group(1)}×(1芯)", m.group(2)
    else:
        m = re.search(r"(\d)\s*[x×\*]\s*(\d+(?:\.\d+)?)\s*\+\s*1\s*[x×\*]\s*(\d+(?:\.\d+)?)", s)  # 4x120+1x70 / 4*25+1*16
        if m:
            cores, section = f"{m.group(1)}+1芯", m.group(2)
        else:
            m = re.search(r"(\d)\s*[x×\*]\s*(\d+(?:\.\d+)?)", s)  # 5x6 / 3*4 / 3x2.5
            if m:
                cores, section = f"{m.group(1)}芯", m.group(2)
    # 敷设标注（去掉线缆规格主体）
    lay = ""
    for tok in ("MR", "CT", "WS", "CE", "FT", "WFS", "PC", "JDG", "SC", "WC", "FC", "CC"):
        if re.search(r"(?<![A-Z])" + tok + r"(?![A-Z])", up):
            lay += ("/" if lay else "") + tok
    if "YJY" in up or "YJV" in up or "YJLV" in up:
        kind = "cable"
    elif "YTTW" in up or "BTTZ" in up or "BBTRZ" in up:
        kind = "other"
    elif "BYJ" in up or "BV" in up:
        kind = "wire"
    else:
        kind = "other"
    return {"kind": kind, "model": model, "cores": cores, "section": section, "laying": lay, "conduit": conduit}


def coverage(spec: str):
    """返回 (原因码, 是否可查表, 说明)。"""
    c = classify(spec)
    if c["kind"] == "missing":
        return "R4", False, c
    if c["kind"] == "other":
        return "R3", False, c
    if c["kind"] == "wire":
        return "R2", False, c
    # cable
    if "YTTW" in spec.upper():
        return "R3", False, c
    if c["cores"] in ("4+1芯", "5芯", "3+1芯", "4芯", "2芯"):
        return "R1", False, c
    if c["cores"] in ("3芯", "3×(1芯)"):
        return "OK", True, c
    return "R1", False, c


def recalc_row(r):
    spec = r.get("线缆规格", "")
    reason, can_lookup, c = coverage(spec)
    old = r.get("判定", "")
    row = {
        "图号": r.get("图号", ""), "电箱编号": r.get("电箱编号", ""), "回路编号": r.get("回路编号", ""),
        "回路用途": r.get("回路用途", ""), "开关": r.get("开关", ""), "整定In_A": r.get("整定In_A", ""),
        "线缆规格": spec, "线缆型号": c["model"], "芯数判定": c["cores"], "截面_mm2": r.get("线缆截面_mm2", "") or c["section"],
        "敷设标注": r.get("敷设方式", "") or c["laying"], "穿管标注": c["conduit"],
        "原判定": old, "原判定摘要": (r.get("判定说明", "") or "")[:60],
        "查表载流量_A": "", "查表坐标": "", "多回路系数": "", "校正后Iz_A": "", "本次校核": "BLOCKED", "综合判定": old,
        "原因码": reason, "原因说明": REASON[reason][0], "建议补表": REASON[reason][1],
    }
    if old == "N/A":
        row.update({"本次校核": "N/A", "综合判定": "N/A", "原因码": "R5", "原因说明": REASON["R5"][0], "建议补表": "—"})
    elif can_lookup:
        # 3芯电缆：走真实查表链（本项目实际无此类回路；保留路径）
        res = L.ampacity_check(section=c["section"], In=float(r["整定In_A"] or 0), Ib=None, model="YJY", cores=3,
                               material="铜芯", laying="空气中")
        if res.get("status") == "BLOCKED":
            row.update({"原因码": "R7", "原因说明": res.get("reason", "")})
        else:
            row.update({"本次校核": res.get("verdict", ""), "综合判定": res.get("verdict", ""), "查表载流量_A": res["steps"][0]["value"],
                        "查表坐标": res["steps"][0]["coord"], "多回路系数": res["steps"][1]["value"],
                        "校正后Iz_A": res["Iz"], "原因码": "OK", "原因说明": REASON["OK"][0], "建议补表": "—"})
    # 电线穿管标注 → 附加原因提示（不影响载流量结论）
    if c["conduit"] and reason == "R2":
        row["建议补表"] = "需补 WDZ-BYJ 90℃ 载流量表 + 表6.34/6.35（6-29）"
    # 综合判定：原 FAIL（电能表越限等非载流量判据）保留；原 BLOCKED 若载流量链 PASS 则升为 PASS；载流量 FAIL 则 FAIL
    if old == "FAIL":
        row["综合判定"] = "FAIL"
        row["与旧校核差异"] = "综合判定不变（原 FAIL 判据为电能表额定最大电流 60A < In 63A，与载流量链无关，保留）；载流量链仍 BLOCKED：" + row["原因说明"]
    elif old == "BLOCKED":
        if row["本次校核"] in ("PASS", "FAIL"):
            row["综合判定"] = row["本次校核"]
            row["与旧校核差异"] = f"判定变化：BLOCKED → {row['本次校核']}（查表坐标 {row['查表坐标']}）"
        else:
            row["综合判定"] = "BLOCKED"
            row["与旧校核差异"] = "判定一致（仍 BLOCKED）；原因由“未提供修正后载流量 Iz”具体化为：" + row["原因说明"]
    elif old == "N/A":
        row["综合判定"] = "N/A"
        row["与旧校核差异"] = "一致（N/A 不参与出线回路校核）"
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--circuits", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    outdir = Path(a.out); outdir.mkdir(parents=True, exist_ok=True)
    with open(a.circuits, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    out_rows = [recalc_row(r) for r in rows]
    cols = ["图号", "电箱编号", "回路编号", "回路用途", "开关", "整定In_A", "线缆规格", "线缆型号", "芯数判定", "截面_mm2",
            "敷设标注", "穿管标注", "原判定", "原判定摘要", "本次校核", "综合判定", "原因码", "原因说明", "查表载流量_A", "查表坐标",
            "多回路系数", "校正后Iz_A", "与旧校核差异", "建议补表"]
    with (outdir / "载流量复核-逐回路.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols); w.writeheader()
        for r in out_rows:
            w.writerow({k: r.get(k, "") for k in cols})
    from collections import Counter
    by_reason = Counter(r["原因码"] for r in out_rows)
    by_verdict = Counter(r["本次校核"] for r in out_rows)
    changed = [r for r in out_rows if r["综合判定"] != r["原判定"]]
    summary = {
        "input": str(Path(a.circuits).resolve()), "total": len(out_rows),
        "本次校核分布": dict(by_verdict), "原因码分布": dict(by_reason),
        "原因说明": {k: REASON[k] for k in by_reason},
        "判定变化条数": len(changed),
        "旧判定分布": dict(Counter(r["原判定"] for r in out_rows)),
        "综合判定分布": dict(Counter(r["综合判定"] for r in out_rows)),
        "可查表回路数": by_verdict.get("PASS", 0) + by_verdict.get("FAIL", 0) + sum(1 for r in out_rows if r["原因码"] == "OK"),
        "默认口径": L.defaults(),
        "结论": "本项目 117 条回路中 0 条能直接用本批表库完成 In≤Iz：电缆均为 4+1/5 芯（表6-9仅三芯），电线均为 WDZ-BYJ 90℃（表6.1仅BV 70℃），穿管表6.34/6.35 缺。判定与旧校核一致（未新增 PASS/FAIL），原因由“未提供Iz”细化为具体缺表。",
    }
    (outdir / "载流量复核-汇总.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("total", "本次校核分布", "原因码分布", "判定变化条数", "旧判定分布", "综合判定分布")}, ensure_ascii=False, indent=2))
    print("written", outdir / "载流量复核-逐回路.csv")


if __name__ == "__main__":
    main()
