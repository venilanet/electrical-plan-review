#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""19DX101-1 查表与默认口径引擎（阶段4）

数据：references/data/19DX101-1/*.csv（逐格转录自使用者提供的表页截图）
规则：阶段4-计算依据补充指令 §三 默认口径
  - 环境温度默认 35℃（图纸另有规定以图纸为准并留痕）
  - YJY 按 YJV 表（YJLY 按 YJLV 表）
  - 多回路降低系数未注明回路数/排列时默认 0.72
  - 载流量校核链 Ib ≤ In ≤ Iz，Iz = 表载流量 × 多回路降低系数（表载流量已按环境温度列取值）
  - 表外/无表 → BLOCKED，不猜数

用法：
  python lookup_19dx101.py --self-test
  python lookup_19dx101.py bv --section 16 --temp 35 --conductors 3
  python lookup_19dx101.py yjv --section 95 --laying 空气中 --temp 35 --material 铜芯 --model YJY
  python lookup_19dx101.py derate --arrangement 单层直接固定在天花板下 --circuits 6
  python lookup_19dx101.py check --section 16 --In 63 --Ib 45 --model YJV --cores 3 --laying 空气中
  python lookup_19dx101.py motor --kw 30 [--yd]
  python lookup_19dx101.py conduit --group YJV --section 120 --pipe SC --bends 2
  python lookup_19dx101.py kd --households 100 --phase 三相
"""
from __future__ import annotations
import argparse, csv, json, sys
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "references" / "data" / "19DX101-1"
ATLAS = "19DX101-1"
DEFAULTS = {"ambient_temp_C": 35, "yjy_maps_to_yjv": True, "multicircuit_derate": 0.72}
TEMPS = (25, 30, 35, 40)
LAYINGS = ("空气中", "明敷的导管内", "隔热墙中的导管内")
LAYING_ALIAS = {"空气": "空气中", "空气中": "空气中", "明敷": "明敷的导管内", "明敷导管": "明敷的导管内", "明敷的导管内": "明敷的导管内",
                "隔热墙": "隔热墙中的导管内", "隔热墙导管": "隔热墙中的导管内", "隔热墙中的导管内": "隔热墙中的导管内"}
MATERIAL_ALIAS = {"铜": "铜芯", "铜芯": "铜芯", "Cu": "铜芯", "cu": "铜芯", "铝": "铝芯", "铝芯": "铝芯", "Al": "铝芯", "al": "铝芯"}
DERATE_ARR = ("成束敷设在空气中、沿墙、嵌入或封闭式敷设", "单层敷设在墙上、地板或无孔托盘上", "单层直接固定在天花板下",
              "单层敷设在水平或垂直的有孔托盘上", "单层敷设在梯架或线夹上")
DERATE_ALIAS = {"成束空气中": DERATE_ARR[0], "成束": DERATE_ARR[0], "墙上": DERATE_ARR[1], "无孔托盘": DERATE_ARR[1],
                "天花下": DERATE_ARR[2], "天花板下": DERATE_ARR[2], "有孔托盘": DERATE_ARR[3], "梯架": DERATE_ARR[4], "线夹": DERATE_ARR[4]}
CABLE_GROUPS = {
    "A": "YJV-YJLV、ZR-YJV、WDZ-YJ(F)E",
    "B": "VV-VLV、NH-YJV、WDZN-YJ(F)E",
    "C": "YJV22、YJLV22",
    "D": "VV22、VLV22",
}
SC_GROUP_NAMES = {0: "YJV-YJLV、ZR-YJV、WDZ-YJ(F)E", 1: "W.VLV、NH-YJV、WDZN-YJ(F)E"}


def _read(name):
    with (DATA_DIR / name).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def _num(v):
    try:
        return float(str(v).strip())
    except Exception:
        return None


def _fmt_sec(s):
    f = _num(s)
    return str(int(f)) if f is not None and f == int(f) else str(s).strip()


_TABLES = None


def tables():
    global _TABLES
    if _TABLES is None:
        _TABLES = {
            "BV": _read("表6.1-BV电线持续载流量.csv"),
            "YJV3": _read("表6-9-YJV三芯电缆持续载流量.csv"),
            "DERATE": _read("表6.27-多回路降低系数.csv"),
            "KD": _read("表6.2-住宅需要系数.csv"),
            "M72": _read("表7.2-电动机直接启动.csv"),
            "M73": _read("表7.3-电机YΔ启动.csv"),
            "WIRE_OD": _read("表6-39-电线外径与总截面积.csv"),
            "CABLE_OD": _read("表6.56-电力电缆外径与截面积.csv"),
            "SC": _read("表6.43-电力电缆穿SC管最小管径.csv"),
            "PC": _read("表6.44-电力电缆穿PC管最小管径.csv"),
            "WDZ_CONDUIT": _read("表9.3-16-电线穿管载流量及管径.csv"),
        }
    return _TABLES


def _blocked(msg, inputs=None, notes=None):
    return {"status": "BLOCKED", "reason": msg, "inputs": inputs or {}, "notes": notes or []}


def _temp_int(temp, inp):
    """温度列须为表内整数℃；禁止 35.5→35 静默截断。"""
    if temp is None:
        return DEFAULTS["ambient_temp_C"], None
    try:
        v = float(temp)
    except Exception:
        return None, _blocked(f"环境温度「{temp}」非数值", inp)
    if v != int(v):
        return None, _blocked(f"环境温度 {v}℃ 非表中整数列（25/30/35/40℃），禁止小数静默截断；按 GB/T 16895.6 校正公式另算或给定整数列", inp)
    return int(v), None


def _ok(value, unit, coord, inputs, notes=None, source=""):
    return {"status": "OK", "value": value, "unit": unit, "coord": coord, "inputs": inputs,
            "notes": notes or [], "source": source}


# ---------------- 表6.1 BV ----------------
def bv_ampacity(section, temp=None, conductors=3):
    inp = {"section": str(section), "temp": temp, "conductors": str(conductors), "temp_source": "默认35℃" if temp is None else "调用方给定"}
    t, bad = _temp_int(temp, inp)
    if bad:
        return bad
    n = str(conductors).strip().replace("5,6", "5~6")
    if n in ("5", "6"):
        n = "5~6"
    if t not in TEMPS:
        return _blocked(f"环境温度 {t}℃ 不在表6.1列（25/30/35/40℃）；需按 GB/T 16895.6 校正公式另算或补列", inp)
    if n not in ("2", "3", "4", "5~6"):
        return _blocked(f"带负荷根数 {n} 超出表6.1范围（2/3/4/5~6）", inp)
    if _num(section) is None:
        return _blocked("截面非数值", inp)
    for r in tables()["BV"]:
        if _num(r["截面_mm2"]) == _num(section) and int(r["环境温度_℃"]) == t and r["带负荷根数"] == n:
            return _ok(_num(r["载流量_A"]), "A",
                       f"表6.1 页6-1 截面{_fmt_sec(section)}mm² 环境{t}℃ 根数{n}",
                       inp,
                       ["BV 70℃；根数指带负荷导线根数，不是穿管总根数",
                        "WDZ-BYJ 为 90℃绝缘，不得与 BV 70℃ 表混查"],
                       f"{ATLAS} 表6.1 页6-1")
    return _blocked(f"表6.1 无此组合：截面{section}mm² / {t}℃ / 根数{n}", inp)


# ---------------- 6-9 YJV 三芯 ----------------
def yjv3_ampacity(section, laying="空气中", temp=None, material="铜芯", model="YJV", cores=3):
    inp = {"section": str(section), "laying": laying, "temp": temp, "material": material, "model": model, "cores": cores,
           "temp_source": "默认35℃" if temp is None else "调用方给定"}
    t, bad = _temp_int(temp, inp)
    if bad:
        return bad
    notes = []
    import re as _re
    m_raw = str(model).upper().replace(" ", "").replace("-B1", "")
    mineral = any(tok in m_raw for tok in ("YTTW", "BTTZ", "BBTRZ", "BTTQ", "BTTV"))
    mm = _re.search(r"(YJLY|YJLV|YJY|YJV)$", m_raw)
    if mm:
        m = mm.group(1)
    elif mineral:
        # 使用者 2026-12-24 批复：矿物绝缘电缆按 YJV 表查（留痕，不编造矿物绝缘专用表）
        m = "YJV"
        notes.append(f"矿物绝缘电缆 {model} 按 YJV 表查（使用者 2026-12-24 批复口径，非矿物绝缘专用载流量表）")
    else:
        m = m_raw
    if m in ("YJY", "YJLY"):
        notes.append("YJY 按 YJV 表（默认口径）" if m == "YJY" else "YJLY 按 YJLV 表（默认口径）")
        m = "YJV" if m == "YJY" else "YJLV"
    elif m not in ("YJV", "YJLV"):
        return _blocked(f"型号 {model} 不在表6-9口径（YJV/YJLV/YJY/YJLY、WDZ/ZR/NH 前缀型及矿物绝缘 YTTW/BTTZ/BBTRZ 按 YJV 表）；其它型号需另行给定口径", inp)
    elif m_raw != m and not mineral:
        notes.append(f"型号 {model} 按 {m} 表（前缀 WDZ/ZR/NH 等不改变表6-9口径）")
    ck = cores
    ck_s = str(ck).strip().replace("芯", "")
    if ck_s in ("4+1", "4x+1", "4+1芯"):
        ck_s = "4+1"
    if ck_s == "3":
        pass
    elif ck_s in ("4", "5", "4+1"):
        notes.append(f"{ck_s} 芯按三芯表（使用者 2026-12-24 口径：4/5/4+1 芯电缆直接查表6-9 三芯同截面值）")
    else:
        return _blocked(f"表6-9 口径支持 3 芯及 4/5/4+1 芯按三芯表（使用者口径）；{cores} 芯（含单芯/2芯/3+1）不予套用", inp, notes)
    if t not in TEMPS:
        return _blocked(f"环境温度 {t}℃ 不在表6-9列（25/30/35/40℃）", inp, notes)
    lay = LAYING_ALIAS.get(str(laying).strip())
    if lay is None:
        return _blocked(f"敷设方式「{laying}」未列（表6-9：空气中 / 明敷的导管内 / 隔热墙中的导管内）", inp, notes)
    mat = MATERIAL_ALIAS.get(str(material).strip())
    if mat is None:
        return _blocked(f"导体材质「{material}」未列（铜芯/铝芯）", inp, notes)
    if not mineral:
        model_mat = "铝芯" if m == "YJLV" else "铜芯"
        if mat != model_mat:
            return _blocked(f"型号 {model}（{model_mat}）与材质参数「{material}」矛盾，不得跨导体材质查表", inp, notes)
    mat_lookup = "铜芯" if mat == "铜芯" else "铝芯"
    for r in tables()["YJV3"]:
        if (_num(r["截面_mm2"]) == _num(section) and r["敷设方式"] == lay and int(r["环境温度_℃"]) == t
                and r["导体材质"] == mat_lookup and r["型号"] == "YJV、YJLV"):
            # 型号列只有 YJV/YJLV 共用表，铝芯对应 YJLV
            if mat == "铝芯" and m == "YJV":
                notes.append("YJV 表铜/铝同表：铝芯按原表铝芯列")
            val = r["载流量_A"]
            if str(val).strip() == "":
                return _blocked(f"表6-9 该格为 —（截面{section}mm²/{mat}/{lay}），无数据", inp, notes)
            notes += ["表6-9 仅三芯；导体90℃", "原表土壤热阻系数列为—"]
            coord = f"{ATLAS} 页6-9"
            if mineral:
                coord += f"（{model} 按 YJV 表）"
            elif "YJY" in str(model).upper():
                coord += "（YJY→YJV）"
            return _ok(_num(val), "A",
                       f"{r['表号']} 页6-9 截面{_fmt_sec(section)}mm² {lay} {t}℃ {mat}"
                       + (f"（{model} 按 YJV 表）" if mineral else ("(YJY→YJV)" if "YJY" in str(model).upper() else "")),
                       inp, notes, coord)
    return _blocked(f"表6-9 无此组合：截面{section}mm² / {lay} / {t}℃ / {mat}", inp, notes)


# ---------------- 表6.27 降低系数 ----------------
def derate_factor(arrangement=None, circuits=None, conduit=None, outgoing_count=None):
    """多回路降低系数（使用者 2026-12-24 补充口径）。

    优先级：① 图纸注明排列方式+回路数 → 查表6.27；
            ② 标注管敷设（JDG/PC/SC/MT）→ 1.0（按使用者口径）；
            ③ 该电箱仅 1 个出线回路 → 1.0（单回路出线不降容）；
            ④ 其余未标管 → 默认 0.72。
    """
    inp = {"arrangement": arrangement, "circuits": circuits, "conduit": conduit, "outgoing_count": outgoing_count}
    if arrangement is None or circuits is None or str(arrangement).strip() == "":
        # conduit 严格枚举：只有明确标注穿管（True 或 JDG/PC/SC/MT/KBG/RC）才取 1.0；
        # 「无/未标管/否/空」按未标管处理；无法识别的填写不得静默取 1.0。
        conduit_true = {"JDG", "PC", "SC", "MT", "KBG", "RC", "镀锌钢管", "焊接钢管", "紧定式导管", "扣压式导管"}
        conduit_false = {"", "无", "未标管", "未标注", "未标", "不明", "否", "NONE", "N/A", "-", "—"}
        if conduit is True:
            marked_conduit = True
        elif conduit is False or conduit is None:
            marked_conduit = False
        else:
            import re as _re
            cv = str(conduit).strip()
            tokens = [x.strip() for x in _re.split(r"[、/,/，]", cv) if x.strip()] or [cv]
            if any(t.upper() in conduit_true or t in conduit_true for t in tokens):
                marked_conduit = True
            elif all(t.upper() in conduit_false or t in conduit_false for t in tokens):
                marked_conduit = False
            else:
                return _blocked(f"管敷设标注「{conduit}」无法识别（明确管敷设 JDG/PC/SC/MT 等取 1.0；未标管默认 0.72）", inp)
        if marked_conduit:
            return _ok(1.0, "系数", "管敷设按1（使用者 2026-12-24 口径：标注管敷设不降容）", inp,
                       ["回路标注穿管敷设（JDG/PC/SC/MT）：按使用者口径取 1.0", "未标管敷设的多回路默认 0.72"], "使用者口径-管敷设按1")
        if outgoing_count is not None:
            try:
                oc = int(outgoing_count)
            except Exception:
                oc = None
            if oc == 1:
                return _ok(1.0, "系数", "单回路出线不降容（出线数量=1，使用者 2026-12-24 口径）", inp,
                           ["该电箱仅 1 个出线回路：不构成多回路成束，取 1.0"], "使用者口径-单回路出线")
        return _ok(DEFAULTS["multicircuit_derate"], "系数", "默认口径（未注明回路数/排列方式、未标管敷设）", inp,
                   ["未注明回路数与排列方式且未标管敷设：按使用者默认口径取 0.72", "图纸注明回路数/排列时按表6.27查实际值"], "默认口径")
    arr = DERATE_ALIAS.get(str(arrangement).strip(), str(arrangement).strip())
    if arr not in DERATE_ARR:
        return _blocked(f"排列方式「{arrangement}」未列（表6.27 五种排列）", inp, ["可选：" + " / ".join(DERATE_ARR)])
    try:
        c = int(circuits)
    except Exception:
        return _blocked("回路数非整数", inp)
    if c < 1:
        return _blocked("回路数须≥1", inp)
    rows = [r for r in tables()["DERATE"] if r["排列方式"] == arr]
    avail = sorted(int(r["回路数"]) for r in rows)
    notes = ["表6.27 注：系数适用于尺寸和负荷相同的线缆束；多层相互接触不适用"]
    if c in avail:
        r = [x for x in rows if int(x["回路数"]) == c][0]
        return _ok(_num(r["降低系数"]), "系数", f"表6.27 排列[{arr}] 回路数{c}", inp, notes, f"{ATLAS} 表6.27相关")
    if arr != DERATE_ARR[0] and c > 9:
        r = [x for x in rows if int(x["回路数"]) == 9][0]
        notes.append("原表合并注：多于9个回路或9根多芯电缆不再减小降低系数（按9回路取值）")
        return _ok(_num(r["降低系数"]), "系数", f"表6.27 排列[{arr}] 回路数>9→按9", inp, notes, f"{ATLAS} 表6.27相关")
    return _blocked(f"回路数 {c} 超出表6.27范围（成束空气中 1~20；其余 1~9）", inp, notes)


# ---------------- 校核链 Ib ≤ In ≤ Iz ----------------
def ampacity_check(section, In, Ib=None, model="YJV", cores=3, material="铜芯", laying="空气中",
                   temp=None, ambient_source=None, arrangement=None, circuits=None,
                   conduit=None, outgoing_count=None):
    """Iz = 表载流量(按环境温度列) × 多回路降低系数；判定 Ib ≤ In ≤ Iz。"""
    inputs = {"section": section, "In": In, "Ib": Ib, "model": model, "cores": cores, "material": material,
              "laying": laying, "temp": temp, "arrangement": arrangement, "circuits": circuits,
              "conduit": conduit, "outgoing_count": outgoing_count}
    steps = []
    r1 = yjv3_ampacity(section, laying=laying, temp=temp, material=material, model=model, cores=cores)
    if r1["status"] != "OK":
        return {"status": "BLOCKED", "stage": "查表载流量", "reason": r1["reason"], "inputs": inputs,
                "steps": [{"step": 1, "name": "查表载流量", "status": "BLOCKED", "reason": r1["reason"]}], "notes": r1.get("notes", [])}
    t, bad_t = _temp_int(temp, inputs)
    if bad_t:
        return {"status": "BLOCKED", "stage": "环境温度", "reason": bad_t["reason"], "inputs": inputs, "steps": []}
    steps.append({"step": 1, "name": "查表载流量", "input": {"截面": section, "敷设": laying, "环境温度": t, "材质": material, "型号": model, "芯数": cores},
                  "coord": r1["coord"], "value": r1["value"], "unit": "A",
                  "notes": [f"环境温度来源：{ambient_source or ('默认35℃' if temp is None else '调用方给定')}"] + r1["notes"]})
    r2 = derate_factor(arrangement, circuits, conduit=conduit, outgoing_count=outgoing_count)
    if r2["status"] != "OK":
        return {"status": "BLOCKED", "stage": "多回路降低系数", "reason": r2["reason"], "inputs": inputs, "steps": steps + [{"step": 2, "name": "多回路降低系数", "status": "BLOCKED", "reason": r2["reason"]}]}
    k = r2["value"]
    steps.append({"step": 2, "name": "多回路降低系数", "input": {"排列方式": arrangement, "回路数": circuits, "管敷设": conduit, "出线数量": outgoing_count},
                  "coord": r2["coord"], "value": k, "unit": "系数", "notes": r2["notes"]})
    iz = round(r1["value"] * k, 2)
    steps.append({"step": 3, "name": "校正后载流量", "formula": f"Iz = {r1['value']} × {k}", "value": iz, "unit": "A"})
    try:
        In_v = float(In)
    except Exception:
        return {"status": "BLOCKED", "stage": "整定电流", "reason": "In 非数值", "inputs": inputs, "steps": steps}
    ok_in = In_v <= iz
    steps.append({"step": 4, "name": "In ≤ Iz", "formula": f"{In_v} ≤ {iz}", "result": "PASS" if ok_in else "FAIL"})
    verdict = "PASS" if ok_in else "FAIL"
    if Ib is not None:
        try:
            Ib_v = float(Ib)
        except Exception:
            return {"status": "BLOCKED", "stage": "计算电流", "reason": "Ib 非数值", "inputs": inputs, "steps": steps}
        ok_ib = Ib_v <= In_v
        steps.append({"step": 5, "name": "Ib ≤ In", "formula": f"{Ib_v} ≤ {In_v}", "result": "PASS" if ok_ib else "FAIL"})
        if not ok_ib:
            verdict = "FAIL"
    else:
        steps.append({"step": 5, "name": "Ib ≤ In", "result": "BLOCKED", "reason": "未提供 Ib（计算电流），本条未验算"})
        if verdict == "PASS":
            verdict = "PASS(仅 In≤Iz，Ib 未验算)"
    status = "PARTIAL" if "Ib 未验算" in verdict else (
        "BLOCKED" if "BLOCKED" in verdict else ("OK" if verdict.startswith("PASS") else "FAIL"))
    return {"status": status,
            "verdict": verdict, "Iz": iz, "In": In_v, "Ib": Ib, "steps": steps, "inputs": inputs,
            "notes": ["载流量表已按环境温度列取值；修正链：Iz = 表载流量 × 多回路降低系数（0.72 默认或查表值）"]}


# ---------------- 表9.3-16 WDZ-BYJ 90℃ 穿管载流量（敷设方式 B1） ----------------
WDZ_CORE_GROUP = {3: "每管二线靠墙", 4: "每管三线靠墙", 5: "每管四线靠墙"}


def _wdz_row(section, group):
    for r in tables()["WDZ_CONDUIT"]:
        if r["每管根数"] == group and _num(r["截面_mm2"]) == _num(section):
            return r
    return None


def wdz_byj_ampacity(section, cores=3, temp=None):
    """WDZ-BYJ（90℃交联聚乙烯绝缘电线）穿管载流量（表9.3-16 / B1）。

    映射（使用者 2026-12-24 口径）：3 芯线按「每管二线」、5 芯线按「每管四线」查；
    4 芯按「每管三线」（同原则：保护线不计带负荷根数）。每管五线原表无载流量列。
    默认环境温度 35℃。
    """
    inp = {"section": str(section), "cores": str(cores), "temp": temp,
           "temp_source": "默认35℃" if temp is None else "调用方给定"}
    t, bad = _temp_int(temp, inp)
    if bad:
        return bad
    try:
        c = int(str(cores).replace("芯", "").strip())
    except Exception:
        return _blocked(f"芯数「{cores}」非整数；表9.3-16 仅提供 3/4/5 芯（有效负荷线）映射", inp)
    group = WDZ_CORE_GROUP.get(c)
    if group is None:
        return _blocked(f"表9.3-16 每管根数映射仅有 3芯→每管二线 / 4芯→每管三线 / 5芯→每管四线（保护线不计）；{c} 芯不套用", inp)
    if t not in TEMPS:
        return _blocked(f"环境温度 {t}℃ 不在表9.3-16列（25/30/35/40℃）", inp)
    if _num(section) is None:
        return _blocked("截面非数值", inp)
    r = _wdz_row(section, group)
    if r is None:
        return _blocked(f"表9.3-16 无此组合：{group} / 截面{section}mm²（表列 1.5~300mm²）", inp)
    v = str(r[f"载流量_{t}_A"]).strip()
    if v == "":
        return _blocked(f"表9.3-16 原表空白：{group} / {section}mm² / {t}℃（四线列150mm²及以上、五线列无载流量）", inp)
    notes = [f"映射：{c} 芯线按「{group}」查（保护线不计带负荷根数，使用者 2026-12-24 口径）",
             "交联聚乙烯绝缘 90℃；敷设方式 B1；不得与 BV 70℃ 表6.1 混查",
             "表号 表9.3-16；图集/页码待使用者确认（截图未完整显示）"]
    coord = f"表9.3-16 {group} 截面{_fmt_sec(section)}mm² {t}℃"
    return _ok(_num(v), "A", coord, inp, notes, f"表9.3-16（图集/页码待确认）")


def wdz_byj_check(section, In, Ib=None, cores=3, temp=None, arrangement=None, circuits=None,
                  conduit=None, outgoing_count=None):
    """WDZ-BYJ 穿管载流量校核链：Iz = 表9.3-16 载流量 × 多回路降低系数；Ib ≤ In ≤ Iz。"""
    inputs = {"section": section, "In": In, "Ib": Ib, "cores": cores, "temp": temp,
              "arrangement": arrangement, "circuits": circuits,
              "conduit": conduit, "outgoing_count": outgoing_count}
    steps = []
    r1 = wdz_byj_ampacity(section, cores=cores, temp=temp)
    if r1["status"] != "OK":
        return {"status": "BLOCKED", "stage": "查表载流量", "reason": r1["reason"], "inputs": inputs,
                "steps": [{"step": 1, "name": "查表载流量", "status": "BLOCKED", "reason": r1["reason"]}],
                "notes": r1.get("notes", [])}
    t, bad_t = _temp_int(temp, inputs)
    if bad_t:
        return {"status": "BLOCKED", "stage": "环境温度", "reason": bad_t["reason"], "inputs": inputs, "steps": []}
    steps.append({"step": 1, "name": "查表载流量", "input": {"截面": section, "芯数": cores, "环境温度": t},
                  "coord": r1["coord"], "value": r1["value"], "unit": "A", "notes": r1["notes"]})
    r2 = derate_factor(arrangement, circuits, conduit=conduit, outgoing_count=outgoing_count)
    if r2["status"] != "OK":
        return {"status": "BLOCKED", "stage": "多回路降低系数", "reason": r2["reason"], "inputs": inputs, "steps": steps}
    k = r2["value"]
    steps.append({"step": 2, "name": "多回路降低系数", "input": {"排列方式": arrangement, "回路数": circuits, "管敷设": conduit, "出线数量": outgoing_count},
                  "coord": r2["coord"], "value": k, "unit": "系数", "notes": r2["notes"]})
    iz = round(r1["value"] * k, 2)
    steps.append({"step": 3, "name": "校正后载流量", "formula": f"Iz = {r1['value']} × {k}", "value": iz, "unit": "A"})
    try:
        In_v = float(In)
    except Exception:
        return {"status": "BLOCKED", "stage": "整定电流", "reason": "In 非数值", "inputs": inputs, "steps": steps}
    ok_in = In_v <= iz
    steps.append({"step": 4, "name": "In ≤ Iz", "formula": f"{In_v} ≤ {iz}", "result": "PASS" if ok_in else "FAIL"})
    verdict = "PASS" if ok_in else "FAIL"
    if Ib is not None:
        try:
            Ib_v = float(Ib)
        except Exception:
            return {"status": "BLOCKED", "stage": "计算电流", "reason": "Ib 非数值", "inputs": inputs, "steps": steps}
        ok_ib = Ib_v <= In_v
        steps.append({"step": 5, "name": "Ib ≤ In", "formula": f"{Ib_v} ≤ {In_v}", "result": "PASS" if ok_ib else "FAIL"})
        if not ok_ib:
            verdict = "FAIL"
    else:
        steps.append({"step": 5, "name": "Ib ≤ In", "result": "BLOCKED", "reason": "未提供 Ib（计算电流），本条未验算"})
        if verdict == "PASS":
            verdict = "PASS(仅 In≤Iz，Ib 未验算)"
    status = "PARTIAL" if "Ib 未验算" in verdict else (
        "BLOCKED" if "BLOCKED" in verdict else ("OK" if verdict.startswith("PASS") else "FAIL"))
    return {"status": status,
            "verdict": verdict, "Iz": iz, "In": In_v, "Ib": Ib, "steps": steps, "inputs": inputs,
            "notes": ["表9.3-16 已按环境温度列取值；修正链：Iz = 穿管载流量 × 多回路降低系数（0.72 默认或查表值）"]}


# ---------------- 表6.2 住宅需要系数 ----------------
def residential_kd(households, phase="三相", pick=None, reason=None):
    inp = {"households": households, "phase": phase, "pick": pick}
    ph = "单相" if str(phase).startswith("单") else "三相"
    col = "单相基本户数" if ph == "单相" else "三相基本户数"
    try:
        h = int(households)
    except Exception:
        return _blocked("户数非整数", inp)
    for r in tables()["KD"]:
        a, b = [int(x) for x in r[col].split("~")]
        if a <= h <= b:
            lo_s, hi_s = r["需要系数"].split("~")
            lo, hi = float(lo_s), float(hi_s)
            base = {"range": [lo, hi], "range_text": r["需要系数"], "coord": f"表6.2 按{ph}配电 基本户数 {r[col]}",
                    "inputs": inp, "source": f"{ATLAS} 表6.2（摘自 GB/T 36040-2018）"}
            if pick is None:
                return dict(base, status="NEED_PICK", value=None,
                            notes=["档内取值须注明取上/中/下限及理由，不得默认取下限压负荷"])
            if str(pick) not in ("上", "中", "下", "上限", "下限", "中值"):
                return _blocked("pick 只能是 上/中/下", inp)
            if not reason or not str(reason).strip():
                return dict(base, status="NEED_PICK", value=None, notes=["档内取值须注明理由（reason）"])
            v = {"上": hi, "上限": hi, "下": lo, "下限": lo, "中": round((lo + hi) / 2, 3), "中值": round((lo + hi) / 2, 3)}[str(pick)]
            return dict(base, status="OK", value=v, notes=[f"取{pick}：{reason}", "住宅公用照明/公用电力需要系数可取0.8"])
    return _blocked(f"{ph}基本户数 {h} 超出表6.2范围（单相1~300 / 三相3~900）", inp)


def public_kd():
    return {"status": "OK", "value": 0.8, "unit": "需要系数", "coord": "表6.2 注2", "notes": ["住宅的公用照明和公用电力负荷需要系数可取0.8"], "source": f"{ATLAS} 表6.2"}


# ---------------- 电机表 ----------------
def _motor(table_key, kw, extra_notes):
    t = tables()[table_key]
    for r in t:
        if _num(r["额定功率_kW"]) == _num(kw):
            return {"status": "OK", "row": r, "coord": f"{r['表号']} 页{r['页码']} {_fmt_sec(kw)}kW",
                    "notes": extra_notes + ["WDZ-BYJ 90℃/环境35℃，不得与 BV 70℃ 混查"], "source": f"{ATLAS} {r['表号']}"}
    return _blocked(f"{table_key} 无 {kw}kW 档（表7.2：0.37~200kW；表7.3：7.5~315kW）", {"kw": kw})


def motor_direct(kw):
    return _motor("M72", kw, ["按4极三相鼠笼式异步电动机采集；其他结构形式电机须设计人校核",
                               "熔断器 aM 局部保护 / gG 一般用途；断路器单磁（电磁）保护，双磁时长延时整定可参照本表"])


def motor_wye_delta(kw):
    return _motor("M73", kw, ["适用于正常运行Δ接线的三相异步电动机",
                               "电源回路/启动转换回路导线分别取值；loop1=电源回路、loop2=启动转换回路"])


# ---------------- 6-39 / 表6.56 / 6.43 / 6.44 ----------------
def _group(x):
    s = str(x).upper().replace(" ", "")
    if s in CABLE_GROUPS:
        return CABLE_GROUPS[s]
    if "22" in s and "YJV" in s:
        return CABLE_GROUPS["C"]
    if "22" in s and ("VV" in s or "VLV" in s):
        return CABLE_GROUPS["D"]
    if "YJV" in s or "ZR" in s:
        return CABLE_GROUPS["A"]
    if "VV" in s or "VLV" in s or "NH" in s or "WDZN" in s:
        return CABLE_GROUPS["B"]
    return None


def cable_od(model, section):
    inp = {"model": model, "section": section}
    g = _group(model)
    if g is None:
        return _blocked(f"型号「{model}」未列入表6.56四组", inp, ["四组：" + "；".join(CABLE_GROUPS.values())])
    for r in tables()["CABLE_OD"]:
        if r["型号分组"] == g and _num(r["截面_mm2"]) == _num(section):
            if str(r["参考外径_mm"]).strip() == "":
                return _blocked(f"表6.56 该格为 —（{model} {section}mm²）", inp)
            return _ok({"od_mm": _num(r["参考外径_mm"]), "area_mm2": _num(r["电缆截面积_mm2"]), "cores": r["芯数"]},
                       "外径mm/截面积mm²", f"表6.56 页6-39 {g} {_fmt_sec(section)}mm² 芯数{r['芯数']}", inp,
                       ["表中电缆外径为产品数据中相对较大者"], f"{ATLAS} 表6.56 页6-39")
    return _blocked(f"表6.56 无 {g} {section}mm²", inp)


def cable_conduit(model, section, pipe="SC", bends=0, length_m=None):
    inp = {"model": model, "section": section, "pipe": pipe, "bends": bends, "length_m": length_m}
    p = str(pipe).upper().strip()
    if p not in ("SC", "PC"):
        return _blocked(f"管材 {pipe} 不属表6.43/6.44（仅 SC 焊接钢管、PC 硬质电线管）；JDG/FPC 为电线穿管表6.34/6.35（本批缺表）", inp)
    if length_m is not None and float(length_m) > 30:
        return _blocked("穿管长度超30m，表6.43/6.44不适用；应按管内径≥外径倍数（直通1.5/一弯2/两弯2.5）复算", inp)
    g = _group(model)
    if g is None:
        return _blocked(f"型号「{model}」未列入表6.43/6.44分组", inp)
    cond = {0: "直通", 1: "一个弯曲", 2: "两个弯曲"}.get(int(bends))
    if cond is None:
        return _blocked("弯曲数超2个，超出表范围（30m及以下/不超过两个弯曲）", inp)
    table_key = "SC" if p == "SC" else "PC"
    groups = {0: SC_GROUP_NAMES[0], 1: SC_GROUP_NAMES[1]}
    # 分组映射：A→组0，B→组1；C/D 无对应（22型与普通型分组按原表只有两组）
    gi = {CABLE_GROUPS["A"]: 0, CABLE_GROUPS["B"]: 1}.get(g)
    if gi is None:
        return _blocked(f"表6.43/6.44 仅列 {SC_GROUP_NAMES[0]} 与 {SC_GROUP_NAMES[1]} 两组；{model} 无对应分组", inp)
    for r in tables()[table_key]:
        if r["电缆型号分组"] == groups[gi] and r["穿管条件"] == cond and _num(r["截面_mm2"]) == _num(section):
            if str(r["最小管径_mm"]).strip() in ("—", ""):
                return _blocked(f"{r['表号']} {groups[gi]} {section}mm² {cond} 为 —（原表无此组合数据，不得按趋势推算）", inp)
            return _ok(_num(r["最小管径_mm"]), "mm", f"{r['表号']} 页6-34 {groups[gi]} {_fmt_sec(section)}mm² {cond}",
                       inp, ["穿管长度30m及以下；标注管径<最小值判FAIL，≥最小值PASS，放大一级不判错"], f"{ATLAS} {r['表号']} 页6-34")
    return _blocked(f"{table_key} 无此组合：{groups[gi]} {section}mm² {cond}", inp)


def wire_conduit(*args, **kwargs):
    return _blocked("表6.34/表6.35（电线穿JDG/PC/FPC最小管径，页6-29）本批截图未提供，未入库；电线穿管校核标 BLOCKED",
                    {"args": list(args), "kwargs": kwargs}, ["需补 6-29 页截图后入库"])


def defaults():
    return dict(DEFAULTS, note="图纸/说明另有规定时以图纸为准并在留痕中注明来源")


# ---------------- 自测 ----------------
def self_test():
    ok = True

    def chk(name, cond, extra=""):
        nonlocal ok
        if cond:
            print("[PASS]", name, extra)
        else:
            ok = False
            print("[FAIL]", name, extra)

    # 1. 35℃ 默认 + 表6.1
    r = bv_ampacity(16, conductors=3)
    chk("BV 16mm² 3根 默认35℃ = 63A", r["status"] == "OK" and r["value"] == 63 and "35℃" in r["coord"], r.get("coord", r.get("reason")))
    r = bv_ampacity(16, temp=40, conductors=3)
    chk("BV 40℃ 覆盖默认 = 59A", r["status"] == "OK" and r["value"] == 59, r.get("coord", ""))
    r = bv_ampacity(16, temp=45, conductors=3)
    chk("BV 45℃ 超表 BLOCKED", r["status"] == "BLOCKED")
    # 2. YJY 映射
    r = yjv3_ampacity(95, laying="空气中", material="铜芯", model="YJY")
    chk("YJY 95mm² 空气中 35℃ → 286A 且留痕", r["status"] == "OK" and r["value"] == 286 and any("YJY 按 YJV 表" in n for n in r["notes"]),
        f"{r.get('value')} {r.get('coord')}")
    # 3. 4/5/4+1 芯按三芯表（使用者 2026-12-24 口径）
    r = yjv3_ampacity(120, laying="空气中", material="铜芯", model="YJY", cores=4)
    chk("四芯 YJY 120mm² 按三芯表 = 332A 且留痕", r["status"] == "OK" and r["value"] == 332 and any("4 芯按三芯表" in n for n in r["notes"]), f"{r.get('value')} {r.get('notes')}")
    r = yjv3_ampacity(120, laying="空气中", material="铜芯", model="WDZC-YJY", cores="4+1")
    chk("WDZC-YJY 4+1 芯 120mm² → 按三芯表 332A（前缀/4+1 留痕）", r["status"] == "OK" and r["value"] == 332 and any("4+1 芯按三芯表" in n for n in r["notes"]), str(r.get("notes")))
    r = yjv3_ampacity(16, laying="空气中", material="铜芯", model="YJY", cores=5)
    chk("五芯 YJY 16mm² 按三芯表 = 96A", r["status"] == "OK" and r["value"] == 96)
    r = yjv3_ampacity(16, laying="空气中", material="铜芯", model="YJY", cores=2)
    chk("2 芯不在口径 → BLOCKED", r["status"] == "BLOCKED")
    # 4. WBZ-BYJ 不得套 BV
    r = bv_ampacity(4, conductors=3)
    chk("BV 表可查且提示 WDZ-BYJ 不得混查", r["status"] == "OK" and any("WDZ-BYJ" in n for n in r["notes"]))
    # 5. 降低系数默认 0.72 / 查表 / 覆盖
    r = derate_factor()
    chk("多回路默认 0.72", r["status"] == "OK" and r["value"] == 0.72 and "默认" in r["coord"])
    r = derate_factor("单层直接固定在天花板下", 6)
    chk("天花下 6回路 = 0.64", r["status"] == "OK" and r["value"] == 0.64, r.get("coord", ""))
    r = derate_factor("单层敷设在墙上、地板或无孔托盘上", 12)
    chk("单层墙 12回路 → 按9回路 0.70 留痕", r["status"] == "OK" and r["value"] == 0.70 and any("不再减小" in n for n in r["notes"]))
    r = derate_factor("成束空气中", 16)
    chk("成束空气中 16回路 = 0.41", r["status"] == "OK" and r["value"] == 0.41)
    r = derate_factor("成束空气中", 25)
    chk("成束空气中 25回路 BLOCKED", r["status"] == "BLOCKED")
    # 5b. 使用者 2026-12-24 补充口径：管敷设按1 / 单回路出线按1 / 未标管默认0.72
    r = derate_factor(conduit=True)
    chk("管敷设 → 系数 1.0", r["status"] == "OK" and r["value"] == 1.0 and "管敷设" in r["coord"], str(r.get("coord")))
    r = derate_factor(outgoing_count=1)
    chk("单回路出线 → 系数 1.0", r["status"] == "OK" and r["value"] == 1.0 and "单回路" in r["coord"], str(r.get("coord")))
    r = derate_factor(outgoing_count=4, conduit=False)
    chk("未标管多回路出线 → 默认 0.72", r["status"] == "OK" and r["value"] == 0.72, str(r.get("value")))
    r = derate_factor("单层直接固定在天花板下", 6, conduit=True)
    chk("图纸注明排列/回路数优先于管敷设规则（6回路天花下=0.64）", r["status"] == "OK" and r["value"] == 0.64, str(r.get("value")))
    # 6. 校核链 PASS / FAIL
    r = ampacity_check(16, In=63, Ib=45, model="YJV", cores=3, laying="空气中", material="铜芯")
    # 表：16mm² 空气中 35℃ 铜芯 = 96A × 0.72 = 69.12 → 63 ≤ 69.12 PASS
    chk("校核链 PASS（96×0.72=69.12）", r["verdict"].startswith("PASS") and r["Iz"] == 69.12, str(r.get("verdict")) + " Iz=" + str(r.get("Iz")))
    r = ampacity_check(16, In=80, Ib=70, model="YJV", cores=3, laying="空气中", material="铜芯")
    chk("校核链 FAIL（In 80 > Iz 69.12）", r["verdict"] == "FAIL")
    r = ampacity_check(16, In=63, Ib=70, model="YJV", cores=3, laying="空气中", material="铜芯")
    chk("校核链 FAIL（Ib 70 > In 63）", r["verdict"] == "FAIL")
    r = ampacity_check(16, In=63, Ib=45, model="YJV", cores=3, laying="空气中", material="铜芯", arrangement="单层直接固定在天花板下", circuits=3)
    chk("图纸注明排列/回路数时覆盖默认（0.72→0.72?）", r["Iz"] == round(96 * 0.72, 2), str(r["Iz"]))
    r = ampacity_check(120, In=200, Ib=150, model="WDZC-YJY", cores="4+1", laying="空气中", material="铜芯")
    chk("校核链 4+1 芯 WDZC-YJY 120：Iz=332×0.72=239.04 PASS", r.get("verdict", "").startswith("PASS") and r["Iz"] == 239.04, str(r.get("verdict")) + " Iz=" + str(r.get("Iz")))
    # WDZ-BYJ 表9.3-16
    r = wdz_byj_ampacity(16, cores=3)
    chk("WDZ-BYJ 3芯 16mm² 默认35℃ = 96A（每管二线）", r["status"] == "OK" and r["value"] == 96 and "每管二线" in r["coord"], r.get("coord", r.get("reason")))
    r = wdz_byj_ampacity(16, cores=5)
    chk("WDZ-BYJ 5芯 16mm² → 每管四线 = 76A", r["status"] == "OK" and r["value"] == 76 and "每管四线" in r["coord"], r.get("coord", r.get("reason")))
    r = wdz_byj_ampacity(2.5, cores=3, temp=40)
    chk("WDZ-BYJ 3芯 2.5mm² 40℃覆盖 = 28A", r["status"] == "OK" and r["value"] == 28, r.get("coord", r.get("reason")))
    r = wdz_byj_ampacity(16, cores=3, temp=45)
    chk("WDZ-BYJ 45℃ 超表 BLOCKED", r["status"] == "BLOCKED")
    r = wdz_byj_ampacity(150, cores=5)
    chk("WDZ-BYJ 5芯 150mm² 原表空白 BLOCKED", r["status"] == "BLOCKED" and "空白" in r["reason"], r.get("reason", ""))
    r = wdz_byj_ampacity(16, cores=2)
    chk("WDZ-BYJ 2芯 无映射 BLOCKED", r["status"] == "BLOCKED")
    r = wdz_byj_check(16, In=63, Ib=45, cores=3)
    chk("WDZ-BYJ 校核链 96×0.72=69.12 → PASS(仅In≤Iz)", r["verdict"] == "PASS(仅 In≤Iz，Ib 未验算)" or r["verdict"].startswith("PASS") and r["Iz"] == 69.12, f"{r.get('verdict')} Iz={r.get('Iz')}")
    r = wdz_byj_check(16, In=80, Ib=45, cores=3)
    chk("WDZ-BYJ 校核链 In 80 > 69.12 → FAIL", r["verdict"] == "FAIL")
    r = wdz_byj_check(2.5, In=25, cores=3)
    chk("WDZ-BYJ 2.5mm² In25 > 30×0.72=21.6 → FAIL", r["verdict"] == "FAIL" and r["Iz"] == 21.6)
    r = wdz_byj_check(16, In=63, Ib=45, cores=5, conduit=True)
    chk("WDZ-BYJ 5芯16 管敷设 → 系数1.0：Iz=76 ≥ In63 PASS", r.get("verdict", "").startswith("PASS") and r["Iz"] == 76.0, f"{r.get('verdict')} Iz={r.get('Iz')} steps2={r.get('steps',[{}])[1].get('value')}")
    r = wdz_byj_check(16, In=63, Ib=45, cores=5, outgoing_count=1)
    chk("WDZ-BYJ 5芯16 单回路出线 → 系数1.0：Iz=76 PASS", r.get("verdict", "").startswith("PASS") and r["Iz"] == 76.0, f"{r.get('verdict')} Iz={r.get('Iz')}")
    r = wdz_byj_check(6, In=32, cores=5, conduit=True)
    chk("WDZ-BYJ 5芯6 管敷设 → 系数1.0：Iz=41 ≥ In32 PASS", r.get("verdict", "").startswith("PASS") and r["Iz"] == 41.0, f"{r.get('verdict')} Iz={r.get('Iz')}")
    # 5c. 矿物绝缘电缆按 YJV 表查（使用者 2026-12-24 批复口径）
    r = yjv3_ampacity(10, model="NW-YTTW-BT", cores=5)
    chk("矿物绝缘 NW-YTTW-BT 5芯10mm² 按 YJV 表 = 72A", r["status"] == "OK" and r["value"] == 72
        and any("矿物绝缘" in n and "按 YJV 表" in n for n in r["notes"]), str(r.get("value")))
    r = ampacity_check(10, In=32, model="NW-YTTW-BT", cores="5芯", conduit=True)
    chk("矿物绝缘 NW-YTTW-BT 校核链 5芯10 In32 管敷设 → Iz=72 PASS", r.get("verdict", "").startswith("PASS") and r["Iz"] == 72.0
        and "按 YJV 表" in r["steps"][0]["coord"], f"{r.get('verdict')} Iz={r.get('Iz')} coord={r['steps'][0]['coord']}")
    r = yjv3_ampacity(10, model="BTTZ", cores=3)
    chk("矿物绝缘 BTTZ 3芯10mm² 按 YJV 表 = 72A", r["status"] == "OK" and r["value"] == 72)
    r = ampacity_check(400, In=100, model="YJV", cores=3, laying="空气中")
    chk("截面超表 BLOCKED", r["status"] == "BLOCKED")
    # 7. 住宅需要系数
    r = residential_kd(100, "三相")
    chk("需要系数 三相100户 → 档 0.4~0.45 需取值", r["status"] == "NEED_PICK" and r["range"] == [0.4, 0.45])
    r = residential_kd(100, "三相", pick="下", reason="测试")
    chk("需要系数 取 下=0.40 需理由", r["status"] == "OK" and r["value"] == 0.40)
    r = residential_kd(100, "三相", pick="下")
    chk("需要系数 缺理由 → NEED_PICK", r["status"] == "NEED_PICK")
    r = residential_kd(1000, "三相")
    chk("需要系数 超表 BLOCKED", r["status"] == "BLOCKED")
    chk("公用照明/电力 0.8", public_kd()["value"] == 0.8)
    # 8. 电机表
    r = motor_direct(30)
    chk("表7.2 30kW → Ie 58.8 / 启动 382 / 3x25+1x16 SC40", r["status"] == "OK" and r["row"]["额定电流_A"] == "58.8"
        and r["row"]["启动电流_A"] == "382" and r["row"]["管径_SC"] == "SC40", str(r.get("row", {}).get("管径_SC")))
    r = motor_direct(5)
    chk("表7.2 5kW 无档 BLOCKED", r["status"] == "BLOCKED")
    r = motor_wye_delta(110)
    chk("表7.3 110kW → 185/95/185 3x120+2x70/7x70 线槽200x100", r["status"] == "OK" and r["row"]["接触器_主电路_A"] == "185"
        and r["row"]["线槽规格"] == "200x100")
    r = motor_wye_delta(200)
    chk("表7.3 200kW 母线槽500A/250A", r["status"] == "OK" and r["row"]["导线_电源回路_mm2"] == "母线槽500A")
    # 9. 外径与穿管
    r = cable_od("YJV", 120)
    chk("表6.56 YJV 120mm² 外径 49.5 / 截面积 1924", r["status"] == "OK" and r["value"]["od_mm"] == 49.5 and r["value"]["area_mm2"] == 1924)
    r = cable_conduit("YJV", 120, "SC", bends=2)
    chk("表6.43 YJV 120 SC 两弯 = 125", r["status"] == "OK" and r["value"] == 125, r.get("coord", r.get("reason")))
    r = cable_conduit("YJV", 120, "SC", bends=0)
    chk("表6.43 YJV 120 SC 直通 = 80", r["status"] == "OK" and r["value"] == 80, str(r.get("value")))
    r = cable_conduit("YJV", 120, "PC", bends=0)
    chk("表6.44 YJV 120 PC 为— → BLOCKED", r["status"] == "BLOCKED")
    r = cable_conduit("YJV", 35, "PC", bends=0, length_m=45)
    chk("穿管长度>30m → BLOCKED", r["status"] == "BLOCKED")
    r = cable_conduit("YJV", 35, "SC", bends=3)
    chk("弯曲>2 → BLOCKED", r["status"] == "BLOCKED")
    r = wire_conduit()
    chk("电线穿管表6.34/6.35 缺失 → BLOCKED", r["status"] == "BLOCKED" and "6.34" in r["reason"])
    # 10. BV 表内部抽检
    r = bv_ampacity(240, temp=25, conductors="5~6")
    chk("BV 240mm² 25℃ 5~6根 = 296", r["status"] == "OK" and r["value"] == 296)
    # 11. MUSE 审查阻断/重要项回归
    r = ampacity_check(16, In=63, model="YJV", cores=3)
    chk("缺Ib顶层status=PARTIAL（不得误作完整OK）", r["status"] == "PARTIAL" and "Ib 未验算" in r["verdict"])
    r = wdz_byj_check(16, In=63, cores=3)
    chk("WDZ-BYJ缺Ib顶层status=PARTIAL", r["status"] == "PARTIAL" and "Ib 未验算" in r["verdict"])
    r = ampacity_check(16, In=63, Ib=45, model="YJV", cores=3, temp=35.5)
    chk("小数温度不静默截断 → BLOCKED", r["status"] == "BLOCKED" and "小数" in r["reason"])
    r = derate_factor(conduit="无/未标管")
    chk("「无/未标管」不得静默取1.0 → 默认0.72", r["status"] == "OK" and r["value"] == 0.72)
    r = derate_factor(conduit="未知敷设")
    chk("无法识别管敷设标注 → BLOCKED", r["status"] == "BLOCKED")
    r = yjv3_ampacity(120, material="铜芯", model="YJLY")
    chk("YJLY铝芯型号与铜芯材质矛盾 → BLOCKED", r["status"] == "BLOCKED" and "矛盾" in r["reason"])
    r = yjv3_ampacity(120, material="铝芯", model="YJLV")
    chk("YJLV铝芯型号与铝芯材质一致 → OK", r["status"] == "OK")
    chk("CLI --cores 4+1 可解析", _cores_arg("4+1") == "4+1")
    print("self-test:", "ALL PASS" if ok else "FAILED")
    return 0 if ok else 1


def _cores_arg(v):
    """CLI 芯数支持 3/4/5/4+1/5芯 等写法；不再被 type=int 截断。"""
    s = str(v).strip().replace("芯", "")
    if s in ("3", "4", "5", "4+1"):
        return s
    raise argparse.ArgumentTypeError(f"芯数「{v}」不在表6-9口径（3/4/5/4+1）")


def main():
    ap = argparse.ArgumentParser(description="19DX101-1 查表引擎")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("defaults")
    p = sub.add_parser("bv"); p.add_argument("--section", required=True); p.add_argument("--temp", type=float); p.add_argument("--conductors", default="3")
    p = sub.add_parser("yjv"); p.add_argument("--section", required=True); p.add_argument("--laying", default="空气中"); p.add_argument("--temp", type=float)
    p.add_argument("--material", default="铜芯"); p.add_argument("--model", default="YJV"); p.add_argument("--cores", type=_cores_arg, default="3")
    p = sub.add_parser("derate"); p.add_argument("--arrangement"); p.add_argument("--circuits", type=int)
    p.add_argument("--conduit", action="store_true"); p.add_argument("--outgoing-count", type=int)
    p = sub.add_parser("check"); p.add_argument("--section", required=True); p.add_argument("--In", required=True, type=float)
    p.add_argument("--Ib", type=float); p.add_argument("--model", default="YJV"); p.add_argument("--cores", type=_cores_arg, default="3")
    p.add_argument("--laying", default="空气中"); p.add_argument("--temp", type=float); p.add_argument("--material", default="铜芯")
    p.add_argument("--arrangement"); p.add_argument("--circuits", type=int)
    p.add_argument("--conduit", action="store_true"); p.add_argument("--outgoing-count", type=int)
    p = sub.add_parser("motor"); p.add_argument("--kw", required=True, type=float); p.add_argument("--yd", action="store_true")
    p = sub.add_parser("conduit"); p.add_argument("--group", required=True); p.add_argument("--section", required=True)
    p.add_argument("--pipe", default="SC"); p.add_argument("--bends", type=int, default=0); p.add_argument("--length", type=float)
    p = sub.add_parser("kd"); p.add_argument("--households", required=True, type=int); p.add_argument("--phase", default="三相")
    p.add_argument("--pick"); p.add_argument("--reason")
    p = sub.add_parser("od"); p.add_argument("--model", required=True); p.add_argument("--section", required=True)
    p = sub.add_parser("wire-conduit")
    p = sub.add_parser("wdz"); p.add_argument("--section", required=True); p.add_argument("--cores", type=_cores_arg, default=3); p.add_argument("--temp", type=float)
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        sys.exit(self_test())
    if a.cmd == "defaults":
        res = defaults()
    elif a.cmd == "bv":
        res = bv_ampacity(a.section, a.temp, a.conductors)
    elif a.cmd == "yjv":
        res = yjv3_ampacity(a.section, a.laying, a.temp, a.material, a.model, a.cores)
    elif a.cmd == "derate":
        res = derate_factor(a.arrangement, a.circuits, conduit=a.conduit, outgoing_count=a.outgoing_count)
    elif a.cmd == "check":
        res = ampacity_check(a.section, a.In, a.Ib, a.model, a.cores, a.material, a.laying, a.temp, None, a.arrangement, a.circuits,
                             conduit=a.conduit, outgoing_count=a.outgoing_count)
    elif a.cmd == "motor":
        res = motor_wye_delta(a.kw) if a.yd else motor_direct(a.kw)
    elif a.cmd == "conduit":
        res = cable_conduit(a.group, a.section, a.pipe, a.bends, a.length)
    elif a.cmd == "kd":
        res = residential_kd(a.households, a.phase, a.pick, a.reason)
    elif a.cmd == "od":
        res = cable_od(a.model, a.section)
    elif a.cmd == "wire-conduit":
        res = wire_conduit()
    elif a.cmd == "wdz":
        res = wdz_byj_ampacity(a.section, a.cores, a.temp)
    else:
        ap.print_help(); sys.exit(0)
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
