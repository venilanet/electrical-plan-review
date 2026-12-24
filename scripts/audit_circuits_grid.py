#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""列对齐回路候选的 19DX101-1 查表与保护管校核（候选试算，不作整改意见）。

输入 `extract_panel_circuits_grid.py` 的候选清单（全部需核实）；逐行只做确定可查的部分：
- 保护管最小管径：`lookup_conduit.conduit_check`（使用者整理版 78 行表，标注<最小判 FAIL）；
- 载流量：`lookup_19dx101.wdz_byj_check`（表9.3-16）/ `ampacity_check`（表6-9 YJV），
  默认 35℃、图纸注明单回路穿管→多回路系数 1.0；
- 缺 Ib / 缺 In / 表外一律 BLOCKED 写清缺什么，不判违规、不扩豁免。

输出：`19DX101-1查表-候选复核.csv`、`19DX101-1查表-统计.json`。

用法：
  python scripts/audit_circuits_grid.py --circuits <候选清单.csv> --out <dir>
  python scripts/audit_circuits_grid.py --self-test
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lookup_19dx101 as L  # noqa: E402
import lookup_conduit as C  # noqa: E402

FIELDS = ["图号", "电箱编号", "回路编号", "开关", "整定In_A", "线缆规格", "芯数", "截面_mm2",
          "敷设方式", "标注管径_mm", "型号归类", "管径校核", "最小管径_SC_mm",
          "查表载流量_A", "Iz_A", "In≤Iz", "Ib≤In", "综合试算", "查表依据", "备注"]


def parse_row(r: dict) -> dict:
    cab = (r.get("线缆规格") or "").strip()
    lay = (r.get("敷设方式") or "").strip()
    m_core = re.search(r"(\d+)\s*[x×]\s*(\d+(?:\.\d+)?)", cab)
    cores = int(m_core.group(1)) if m_core else None
    sec = float(m_core.group(2)) if m_core else None
    if sec is None:
        try:
            sec = float(r.get("线缆截面_mm2") or "")
        except ValueError:
            sec = None
    m_d = re.search(r"(?:JDG|SC|PC|HDPE|ZSC|PE)(\d+)", lay, re.I)
    d = int(m_d.group(1)) if m_d else None
    up = cab.upper()
    if "BYJ" in up:
        kind, model = "BYJ", "WDZ-BYJ"
    elif "YJY" in up or "YJV" in up:
        kind, model = "YJV", "WDZ-YJY"
    else:
        kind, model = "", ""
    fire = bool(re.search(r"(?:XF|消防|NH-|WDZN|WDUZBN)", (r.get("电箱编号") or "") + cab, re.I))
    return dict(cores=cores, sec=sec, d=d, kind=kind, model=model, fire=fire,
                In=(r.get("整定In_A") or "").strip(), lay=lay)


def audit(r: dict) -> dict:
    p = parse_row(r)
    out = {k: "" for k in FIELDS}
    for k in ("图号", "电箱编号", "回路编号", "开关", "整定In_A", "线缆规格", "敷设方式"):
        out[k] = r.get(k, "")
    out["芯数"] = p["cores"] or ""
    out["截面_mm2"] = p["sec"] if p["sec"] is not None else ""
    out["标注管径_mm"] = p["d"] or ""
    out["型号归类"] = p["kind"]
    notes = ["候选行全部需核实；仅试算，不作整改意见"]
    if p["sec"] is None or p["cores"] is None:
        out["管径校核"] = out["综合试算"] = "BLOCKED"
        out["备注"] = "缺线缆芯数/截面"
        return out
    if p["d"] is None:
        out["管径校核"] = "BLOCKED"
        notes.append("未标注管径")
    else:
        spec = f"{p['cores']}x{p['sec']:g}.JDG{p['d']}"
        cc = C.conduit_check(spec, f"JDG{p['d']}", model=p["model"], fire=p["fire"])
        out["管径校核"] = cc["status"]
        out["最小管径_SC_mm"] = cc.get("min_SC", "")
        out["查表依据"] = cc.get("coord", "")
        if cc.get("reason"):
            notes.append(cc["reason"])
        if cc.get("size_note"):
            notes.append(cc["size_note"])
    if not p["In"]:
        out["In≤Iz"] = out["综合试算"] = "BLOCKED"
        notes.append("缺开关整定 In")
    else:
        # 图纸注明单回路单独穿 JDG → 多回路降低系数 1.0（阶段 4 口径）
        if p["kind"] == "BYJ":
            res = L.wdz_byj_check(p["sec"], In=p["In"], cores=p["cores"],
                                  conduit="JDG", temp=35)
            single = L.wdz_byj_ampacity(p["sec"], cores=p["cores"], temp=35)
        elif p["kind"] == "YJV":
            res = L.ampacity_check(p["sec"], In=p["In"], model="YJV", cores=p["cores"],
                                   laying="空气中", temp=35, conduit="JDG")
            single = L.yjv3_ampacity(p["sec"], model="YJV", cores=p["cores"])
        else:
            res = {"status": "BLOCKED", "reason": "型号未识别，不得凭记忆查载流量", "steps": []}
            single = {"status": "BLOCKED"}
        if single["status"] == "OK":
            out["查表载流量_A"] = single["value"]
            out["查表依据"] = (out["查表依据"] + "；" if out["查表依据"] else "") + str(single["coord"])
        if res["status"] in ("OK", "PARTIAL"):
            iz = next((s["value"] for s in res["steps"] if s.get("name") == "校正后载流量"), "")
            out["Iz_A"] = iz
            st4 = next((s.get("result") for s in res["steps"] if s.get("name") == "In ≤ Iz"), "")
            st5 = next((s.get("result") for s in res["steps"] if s.get("name") == "Ib ≤ In"), "")
            out["In≤Iz"] = st4
            out["Ib≤In"] = st5
            out["综合试算"] = "BLOCKED" if st5 == "BLOCKED" or res["status"] == "PARTIAL" else res["status"]
            if st5 == "BLOCKED" or res["status"] == "PARTIAL":
                notes.append("未提供 Ib（计算电流），Ib≤In 未验算")
        else:
            out["In≤Iz"] = out["综合试算"] = "BLOCKED"
            notes.append(res.get("reason", "查表链未通过"))
    if out["管径校核"] == "FAIL":
        out["综合试算"] = "FAIL（管径）"
    out["备注"] = "；".join(notes)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="回路候选 19DX101-1 查表与管径校核")
    ap.add_argument("--circuits", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        r = {"图号": "D-XT1", "电箱编号": "2-AL1", "回路编号": "W1", "开关": "MCB-C20A/2P",
             "整定In_A": "20", "线缆规格": "WDUZC-BYJ-B1 3x4-MR/JDG20/SCE/WC", "敷设方式": "MR/JDG20/SCE/WC"}
        o = audit(r)
        assert o["管径校核"] == "PASS" and o["查表载流量_A"] == 40 and o["In≤Iz"] == "PASS", o
        assert o["Ib≤In"] == "BLOCKED" and o["综合试算"] == "BLOCKED", o
        r2 = dict(r, 敷设方式="MR/JDG15/SCE/WC")
        o2 = audit(r2)
        assert o2["管径校核"] == "FAIL" and "FAIL" in o2["综合试算"], o2
        print("audit_circuits_grid.py --self-test OK（查表、管径 FAIL、缺 Ib BLOCKED）")
        return 0
    if not (args.circuits and args.out):
        ap.error("需 --circuits --out 或 --self-test")
    with args.circuits.open(encoding="utf-8-sig", newline="") as f:
        rows = [audit(r) for r in csv.DictReader(f)]
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "19DX101-1查表-候选复核.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    st = {
        "候选行数": len(rows),
        "可查表(有Iz)": sum(1 for r in rows if r["Iz_A"] != ""),
        "管径校核": dict(Counter(r["管径校核"] or "未跑" for r in rows)),
        "In≤Iz": dict(Counter(r["In≤Iz"] or "未跑" for r in rows)),
        "Ib≤In": dict(Counter(r["Ib≤In"] or "未跑" for r in rows)),
        "综合试算": dict(Counter(r["综合试算"] or "未跑" for r in rows)),
    }
    (args.out / "19DX101-1查表-统计.json").write_text(
        json.dumps(st, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"查表复核 {len(rows)} 行：可查表 {st['可查表(有Iz)']}；管径 {st['管径校核']}；In≤Iz {st['In≤Iz']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
