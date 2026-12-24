#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""保护管最小管径查表与校核（使用者整理版《穿管.pdf》，2026-12-24 批复口径）。

依据：references/data/保护管选择-使用者整理版.csv（78 行，逐格展开自 穿管.pdf）
口径（使用者 2026-12-24）：
  - 穿管校核按本表最小管径；标注管径 < 最小值 → FAIL 并给最小值；≥ 最小值 → PASS（放大一级不判错）；
  - JDG/PC/SC 均按公称直径与表内 SC 值对照（留痕）；表外规格/未标管径 → BLOCKED 写明缺什么，不估数；
  - 19DX101-1 表6.34/6.35 原图未到达，本表为使用者整理口径，不冒称 6.34/6.35 原表。
"""
from __future__ import annotations
import argparse
import csv
import re
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "references/data/保护管选择-使用者整理版.csv"
SOURCE_NOTE = "保护管选择（使用者整理版，穿管.pdf，2026-12-24）"


def table_rows():
    with DATA.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def _spec_core(spec):
    """从线缆规格取 (主线芯数, 主线截面, PE芯数, PE截面) 字符串。"""
    s = str(spec or "").upper().replace(" ", "").replace("×", "X").replace("*", "X")
    # 3(1x16) 表示 3 芯 × 16mm²
    m = re.search(r"(\d+)\(1X(\d+(?:\.\d+)?)\)", s)
    if m:
        return m.group(1), m.group(2), "", ""
    m = re.search(r"(\d+)X(\d+(?:\.\d+)?)(?:\+(\d+)X(\d+(?:\.\d+)?))?", s)
    if not m:
        return None
    c1, s1, c2, s2 = m.groups()
    return c1, s1, c2 or "", s2 or ""


def _marked_diameter(conduit):
    """JDG50 / SC25 / PC20 → 50 / 25 / 20。"""
    m = re.search(r"(?:JDG|SC|PC|MT)\s*[-]?\s*(\d{2,3})", str(conduit or "").upper())
    return int(m.group(1)) if m else None


def _classify(spec, model="", fire=None, circuit_type=None):
    """返回 (类别, 回路类型, 是否消防)；回路类型用表内原文。"""
    up = (str(model or "") + " " + str(spec or "")).upper()
    is_fire = ("WDZN" in up or "NH-" in up or "消防" in str(model or "") + str(spec or "")) if fire is None else bool(fire)
    if "KYJY" in up:
        cat = "控制电缆"
        ct = circuit_type or ("消防回路" if is_fire else "一般回路")
    elif "BYJ" in up or "BV" in up or (not model and str(spec or "").strip().upper().endswith(" CC")):
        cat = "电线"
        ct = circuit_type or ("单相回路" if (_spec_core(spec) and int(_spec_core(spec)[0]) <= 3) else "三相回路")
    else:
        cat = "电缆"
        if circuit_type:
            ct = circuit_type
        else:
            cc = _spec_core(spec)
            motor3 = bool(cc and (int(cc[0]) == 3 or (int(cc[0]) == 4 and not cc[2])))
            if is_fire:
                ct = "消防电机末端配电3+1" if motor3 else "消防配电回路4+1（3+2也按此）"
            else:
                ct = "一般非消防电机末端配电3+1" if motor3 else "一般非消防配电回路4+1（3+2也按此）"
    return cat, ct, is_fire


def conduit_min(spec, model="", fire=None, circuit_type=None):
    """查最小 SC 管径；返回 {'status': 'OK'/'BLOCKED', 'min_SC': int, 'coord': str, 'notes': [...]}。"""
    inp = {"spec": spec, "model": model, "fire": fire, "circuit_type": circuit_type}
    cc = _spec_core(spec)
    if not cc:
        return {"status": "BLOCKED", "reason": "线缆规格无可解析芯数/截面", "inputs": inp}
    cat, ct, is_fire = _classify(spec, model, fire, circuit_type)
    notes = [f"{SOURCE_NOTE}；按{cat}/{ct}查最小管径",
             "JDG/PC/SC 按公称直径与表内 SC 值对照；放大一级不判错"]
    for r in table_rows():
        if (r["类别"] == cat and r["回路类型"] == ct
                and r["主线芯数"] == cc[0] and r["主线截面_mm2"] == cc[1]
                and r["PE芯数"] == cc[2] and r["PE截面_mm2"] == cc[3]):
            return {"status": "OK", "min_SC": int(r["最小管径_SC_mm"]),
                    "coord": f"保护管选择（使用者整理版）{r['电缆参考']} | {r['回路类型']} | 行{r['行号']} {r['规格原文']}",
                    "row": r, "notes": notes, "inputs": inp}
    return {"status": "BLOCKED",
            "reason": f"保护管选择表无此规格组合（{cat}/{ct}/{'+'.join(x for x in cc if x)}）；不估数，补图纸规格或另行给定口径",
            "inputs": inp, "notes": notes}


def conduit_check(spec, marked_conduit, model="", fire=None, circuit_type=None):
    """管径校核：标注管径 < 最小 SC 管径 → FAIL 并给最小值；≥ → PASS（放大一级不判错）。"""
    r = conduit_min(spec, model=model, fire=fire, circuit_type=circuit_type)
    d = _marked_diameter(marked_conduit)
    if d is None:
        return {"status": "BLOCKED", "reason": "图纸未标注穿管管径（或管径非数值）", "lookup": r}
    if r["status"] != "OK":
        return {"status": "BLOCKED", "reason": r["reason"], "marked_mm": d, "lookup": r}
    mn = r["min_SC"]
    return {
        "status": "PASS" if d >= mn else "FAIL",
        "marked_mm": d, "min_SC": mn, "coord": r["coord"], "notes": r["notes"],
        "size_note": "放大一级不判错" if d > mn else "等于最小管径",
        "reason": ("" if d >= mn else f"标注管径 {d}mm < 最小管径 {mn}mm（按使用者整理版保护管选择表，需放大至 ≥{mn}mm）"),
    }


def _self_test():
    n = fail = 0
    def chk(name, cond, extra=""):
        nonlocal n, fail
        n += 1
        if cond:
            print(f"[PASS] {name}")
        else:
            fail += 1
            print(f"[FAIL] {name} {extra}")

    r = conduit_min("5x16.SC50", model="WDZ-YJY")
    chk("一般非消防配电 5x16 最小 SC50", r["status"] == "OK" and r["min_SC"] == 50, str(r))
    r = conduit_min("5x6.SC40", model="WDZN-YJY", fire=True)
    chk("消防配电 5x6 最小 SC40", r["status"] == "OK" and r["min_SC"] == 40, str(r))
    r = conduit_min("3x2.5.SC20 CC", model="WDZN-BYJ")
    chk("WDZ-BYJ 单相 3x2.5 最小 SC20", r["status"] == "OK" and r["min_SC"] == 20, str(r))
    r = conduit_min("6x2.5.SC32", model="WDZN-KYJY", fire=True)
    chk("消防控制电缆 6x2.5 最小 SC32", r["status"] == "OK" and r["min_SC"] == 32, str(r))

    r = conduit_min("3(1x16)", model="WDZN-BYJ")
    chk("3(1x16) 按 3x16 查单相最小 SC32", r["status"] == "OK" and r["min_SC"] == 32, str(r))
    r = conduit_check("5x16.SC50", "JDG40", model="WDZ-YJY")
    chk("标注 JDG40 < 最小 50 → FAIL 并给最小值", r["status"] == "FAIL" and r["min_SC"] == 50, str(r))
    r = conduit_check("5x16.SC50", "JDG50", model="WDZ-YJY")
    chk("标注 JDG50 = 最小 50 → PASS", r["status"] == "PASS", str(r))
    r = conduit_check("3x2.5.SC20 CC", "JDG25", model="WDZN-BYJ")
    chk("放大一级 JDG25 > 最小 20 → PASS 不判错", r["status"] == "PASS", str(r))
    r = conduit_check("5x2.5.SC32", "JDG25", model="WDZN-YJY", fire=True)
    chk("消防 5x2.5 最小 32，JDG25 → FAIL", r["status"] == "FAIL" and r["min_SC"] == 32, str(r))
    r = conduit_check("5x16.SC50", "", model="WDZ-YJY")
    chk("未标管径 → BLOCKED", r["status"] == "BLOCKED" and "未标注" in r["reason"], str(r))
    r = conduit_check("7x10", "JDG40")
    chk("表外规格 → BLOCKED 不估数", r["status"] == "BLOCKED", str(r))
    print(f"self-test: {'ALL PASS' if fail == 0 else 'FAILED'} | {n} 项，失败 {fail}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--spec")
    ap.add_argument("--conduit")
    ap.add_argument("--fire", action="store_true")
    ap.add_argument("--model", default="")
    a = ap.parse_args()
    if a.self_test:
        _self_test()
        return
    if not a.spec:
        ap.error("需 --spec，或使用 --self-test")
    res = conduit_check(a.spec, a.conduit, model=a.model, fire=a.fire if a.fire else None)
    import json
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
