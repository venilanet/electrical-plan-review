#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""19DX101-1 结构化数据表：完整性与单调性校验 + 自测（阶段4）

用途：
  python validate_19dx101_tables.py            # 校验 references/data/19DX101-1，写 校验结果.json
  python validate_19dx101_tables.py --self-test
规则来源：《阶段4-计算依据补充指令》第二节：截面↑载流量↑、温度↑载流量↓、根数↑载流量↓、铜>铝；
穿管表展开后 截面↑/根数↑ 管径不减。
"""
from __future__ import annotations
import csv, json, sys, argparse
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "references" / "data" / "19DX101-1"
TABLES = {
    "BV": "表6.1-BV电线持续载流量.csv",
    "YJV3": "表6-9-YJV三芯电缆持续载流量.csv",
    "DERATE": "表6.27-多回路降低系数.csv",
    "KD": "表6.2-住宅需要系数.csv",
    "M72": "表7.2-电动机直接启动.csv",
    "M73": "表7.3-电机YΔ启动.csv",
    "WIRE_OD": "表6-39-电线外径与总截面积.csv",
    "CABLE_OD": "表6.56-电力电缆外径与截面积.csv",
    "SC": "表6.43-电力电缆穿SC管最小管径.csv",
    "PC": "表6.44-电力电缆穿PC管最小管径.csv",
    "WDZ_CONDUIT": "表9.3-16-电线穿管载流量及管径.csv",
}


def num(v):
    try:
        return float(str(v).strip())
    except Exception:
        return None


def load_data(data_dir: Path = DATA_DIR) -> dict:
    data = {}
    for key, fn in TABLES.items():
        p = Path(data_dir) / fn
        with p.open(encoding="utf-8-sig") as f:
            data[key] = list(csv.DictReader(f))
    return data


def _issues_series(rows, keys, val_field, x_field, want="nondecreasing", skip=("—", "")):
    """按 keys 分组，按 x_field 数值升序，检查 val_field 单调性。"""
    out = []
    groups = {}
    for r in rows:
        v = str(r.get(val_field, "")).strip()
        x = num(r.get(x_field))
        if x is None or v in skip:
            continue
        k = tuple(r.get(kk, "") for kk in keys)
        groups.setdefault(k, []).append((x, num(v), v))
    for k, items in groups.items():
        items.sort(key=lambda t: t[0])
        for (x1, v1, s1), (x2, v2, s2) in zip(items, items[1:]):
            if v1 is None or v2 is None:
                continue
            bad = v2 < v1 if want == "nondecreasing" else v2 > v1
            if bad:
                out.append({"group": k, "x1": x1, "v1": s1, "x2": x2, "v2": s2, "want": want, "field": val_field})
    return out


def check_bv(rows):
    """截面↑载流量↑；温度↑载流量↓；根数↑载流量↓。"""
    a = _issues_series(rows, ("环境温度_℃", "带负荷根数"), "载流量_A", "截面_mm2", "nondecreasing")
    b = _issues_series(rows, ("截面_mm2", "带负荷根数"), "载流量_A", "环境温度_℃", "nonincreasing")
    c = _issues_series(rows, ("截面_mm2", "环境温度_℃"), "载流量_A", "带负荷根数", "nonincreasing")
    return a + b + c


def check_yjv(rows):
    """截面↑↑；温度↑↓；空气中≥明敷导管内≥隔热墙导管内；铜>铝。"""
    out = []
    out += _issues_series(rows, ("敷设方式", "环境温度_℃", "导体材质"), "载流量_A", "截面_mm2", "nondecreasing")
    out += _issues_series(rows, ("截面_mm2", "敷设方式", "导体材质"), "载流量_A", "环境温度_℃", "nonincreasing")
    idx = {(r["截面_mm2"], float(r["环境温度_℃"]), r["导体材质"], r["敷设方式"]): num(r["载流量_A"]) for r in rows}
    for (sec, t, mat, lay), v in list(idx.items()):
        if lay == "明敷的导管内":
            wall = idx.get((sec, t, mat, "隔热墙中的导管内"))
            if wall is not None and v is not None and v < wall:
                out.append({"group": (sec, t, mat), "detail": "明敷导管内 < 隔热墙导管内", "v1": wall, "v2": v})
        if lay == "空气中":
            duct = idx.get((sec, t, mat, "明敷的导管内"))
            if duct is not None and v is not None and v < duct:
                out.append({"group": (sec, t, mat), "detail": "空气中 < 明敷导管内", "v1": duct, "v2": v})
        if mat == "铜芯":
            al = idx.get((sec, t, "铝芯", lay))
            if al is not None and v is not None and v <= al:
                out.append({"group": (sec, t, lay), "detail": "铜芯 <= 铝芯", "v1": al, "v2": v})
    return out


def check_derate(rows):
    return _issues_series(rows, ("排列方式",), "降低系数", "回路数", "nonincreasing")


def check_kd(rows):
    out = []
    prev_hi = None
    for r in rows:
        rng = r["需要系数"].split("~")
        lo, hi = num(rng[0]), num(rng[-1])
        if prev_hi is not None and hi is not None and hi > prev_hi + 1e-9:
            out.append({"group": r["单相基本户数"], "detail": "需要系数不随户数档递减", "v1": prev_hi, "v2": hi})
        prev_hi = hi
        s = [num(x) for x in r["单相基本户数"].split("~")]
        t = [num(x) for x in r["三相基本户数"].split("~")]
        if s[0] is not None and t[0] is not None and abs(t[0] - s[0] * 3) > 1e-9:
            out.append({"group": r["单相基本户数"], "detail": "三相下限≠单相下限×3", "v1": s[0], "v2": t[0]})
        if s[-1] is not None and t[-1] is not None and abs(t[-1] - s[-1] * 3) > 1e-9:
            out.append({"group": r["单相基本户数"], "detail": "三相上限≠单相上限×3", "v1": s[-1], "v2": t[-1]})
    return out


def check_motor(rows, fields):
    out = []
    for f in fields:
        out += _issues_series(rows, (), f, "额定功率_kW", "nondecreasing")
    # 热继电器范围上下限
    for side in (0, 1):
        tmp = [dict(r, _th=str(r["热继电器整定范围_A"]).split("~")[min(side, len(str(r["热继电器整定范围_A"]).split("~")) - 1)]) for r in rows]
        bad = _issues_series(tmp, (), "_th", "额定功率_kW", "nondecreasing")
        out += [dict(b, field=f"热继电器{'下限' if side == 0 else '上限'}") for b in bad]
    return out


def check_wire_od(rows):
    out = []
    out += _issues_series(rows, ("根数",), "总截面积_mm2", "截面_mm2", "nondecreasing")
    out += _issues_series(rows, ("截面_mm2",), "总截面积_mm2", "根数", "nondecreasing")
    out += _issues_series(rows, ("根数",), "参考外径_mm", "截面_mm2", "nondecreasing")
    return out


def check_cable_od(rows):
    out = []
    out += _issues_series(rows, ("型号分组",), "参考外径_mm", "截面_mm2", "nondecreasing")
    out += _issues_series(rows, ("型号分组",), "电缆截面积_mm2", "截面_mm2", "nondecreasing")
    return out


def check_conduit(rows):
    out = []
    out += _issues_series(rows, ("电缆型号分组", "穿管条件"), "最小管径_mm", "截面_mm2", "nondecreasing")
    out += _issues_series(rows, ("电缆型号分组", "截面_mm2"), "最小管径_mm", "穿管条件", "nondecreasing")
    return out


def _plain_num(v):
    """把 "(51)" 这类括号标注按 51 取数（原表 MT 最大规格标注）。"""
    s = str(v).strip()
    if s.startswith("(") and s.endswith(")"):
        s = s[1:-1].strip()
    return num(s)


def check_wdz_conduit(rows):
    """表9.3-16：截面↑载流量↑；温度↑载流量↓；根数↑载流量↓（二线≥三线≥四线）；
    管径随截面不减（空白跳过，(51) 取 51）。"""
    out = []
    temps = ["载流量_25_A", "载流量_30_A", "载流量_35_A", "载流量_40_A"]
    # 1) 截面↑载流量↑（按 根数×温度列）
    for f in temps:
        out += _issues_series(rows, ("每管根数",), f, "截面_mm2", "nondecreasing")
    # 2) 温度↑载流量↓（逐行）
    for r in rows:
        vals = [(_plain_num(r[f]), f, r[f]) for f in temps]
        vals = [v for v in vals if v[0] is not None]
        for (v1, f1, s1), (v2, f2, s2) in zip(vals, vals[1:]):
            if v2 > v1:
                out.append({"group": (r["每管根数"], r["截面_mm2"]), "field": "载流量_温度",
                            "x1": f1, "v1": s1, "x2": f2, "v2": s2, "want": "nonincreasing"})
    # 3) 根数↑载流量↓：每管二线 ≥ 三线 ≥ 四线（同截面同温度）
    order = ["每管二线靠墙", "每管三线靠墙", "每管四线靠墙"]
    idx = {(r["每管根数"], r["截面_mm2"], f): _plain_num(r[f]) for r in rows for f in temps}
    for sec in {r["截面_mm2"] for r in rows}:
        for f in temps:
            prev = None
            for g in order:
                v = idx.get((g, sec, f))
                if v is None:
                    continue
                if prev is not None and v > prev[1]:
                    out.append({"group": (sec, f), "field": "载流量_根数", "x1": prev[0], "v1": prev[1],
                                "x2": g, "v2": v, "want": "nonincreasing"})
                prev = (g, v)
    # 4) 管径随截面不减
    for col in ("管径1_SC_mm", "管径1_MT_mm", "管径2_SC_mm", "管径2_MT_mm"):
        for g in ("每管二线靠墙", "每管三线靠墙", "每管四线靠墙", "每管五线靠墙或埋墙"):
            sub = [r for r in rows if r["每管根数"] == g]
            vals = [(_plain_num(r["截面_mm2"]), _plain_num(r[col]), str(r[col]).strip()) for r in sub]
            vals = [v for v in vals if v[1] is not None and v[0] is not None]
            vals.sort(key=lambda t: t[0])
            for (x1, v1, s1), (x2, v2, s2) in zip(vals, vals[1:]):
                if v2 < v1:
                    out.append({"group": (g, col), "field": col, "x1": x1, "v1": s1, "x2": x2, "v2": s2,
                                "want": "nondecreasing"})
    # 5) 原表只有 (51) 一种括号标注
    for r in rows:
        for col in ("管径1_SC_mm", "管径1_MT_mm", "管径2_SC_mm", "管径2_MT_mm"):
            v = str(r[col]).strip()
            if "(" in v and v != "(51)":
                out.append({"group": (r["每管根数"], r["截面_mm2"]), "field": col,
                            "x1": "括号标注", "v1": "", "x2": v, "v2": v, "want": "only_(51)"})
    return out


def grid_completeness(data):
    """每表应有格数/行数（对照截图维度）。"""
    exp = {
        "BV": (16 * 4 * 4, len(data["BV"])),
        "YJV3": (16 * 3 * 4 * 2, len(data["YJV3"])),
        "DERATE": (12 + 9 * 4, len(data["DERATE"])),
        "KD": (7, len(data["KD"])),
        "M72": (24, len(data["M72"])),
        "M73": (17, len(data["M73"])),
        "WIRE_OD": (16 * 8, len(data["WIRE_OD"])),
        "CABLE_OD": (14 * 4, len(data["CABLE_OD"])),
        "SC": (2 * 3 * 14, len(data["SC"])),
        "PC": (2 * 3 * 7, len(data["PC"])),
        "WDZ_CONDUIT": (4 * 16, len(data["WDZ_CONDUIT"])),
    }
    return {k: {"expected": e[0], "actual": e[1], "ok": e[0] == e[1]} for k, e in exp.items()}


# 回看截图确认「原表如此」的非单调格（非转录错误）：如实保留并单列，不计入未解释异常
KNOWN_ORIGINAL_ANOMALIES = {
    ("M72", "启动电流_A", 22.0, 30.0): "表7.2 原表：22kW=387A、30kW=382A（非单调，已回看 05/01 截图确认，按原表如实保留）",
    ("M73", "启动电流_A", 22.0, 30.0): "表7.3 原表：22kW=387A、30kW=382A（非单调，已回看 02/03 截图确认）",
    ("M73", "接触器_主电路_A", 250.0, 315.0): "表7.3 原表：250kW=500A、315kW=400A（非单调，已回看 03 截图确认）",
}


def _split_known(key, anomalies):
    kept, known = [], []
    for a in anomalies:
        k = (key, a.get("field"), a.get("x1"), a.get("x2"))
        if k in KNOWN_ORIGINAL_ANOMALIES:
            known.append(dict(a, 截图复核=KNOWN_ORIGINAL_ANOMALIES[k]))
        else:
            kept.append(a)
    return kept, known


def validate(data):
    checks = {
        "BV_单调性": check_bv(data["BV"]),
        "YJV_单调性": check_yjv(data["YJV3"]),
        "DERATE_单调性": check_derate(data["DERATE"]),
        "KD_分档": check_kd(data["KD"]),
        "M72_单调性": check_motor(data["M72"], ["额定电流_A", "启动电流_A", "断路器_长延时_A", "断路器_瞬时_A", "接触器额定电流_A"]),
        "M73_单调性": check_motor(data["M73"], ["额定电流_A", "启动电流_A", "断路器_长延时_A", "断路器_瞬时_A", "接触器_主电路_A"]),
        "WIRE_OD_单调性": check_wire_od(data["WIRE_OD"]),
        "CABLE_OD_单调性": check_cable_od(data["CABLE_OD"]),
        "SC_单调性": check_conduit(data["SC"]),
        "PC_单调性": check_conduit(data["PC"]),
        "WDZ_CONDUIT_单调性": check_wdz_conduit(data["WDZ_CONDUIT"]),
    }
    grid = grid_completeness(data)
    known_all = []
    for table_key, field_key in (("M72", "M72_单调性"), ("M73", "M73_单调性")):
        kept, known = _split_known(table_key, checks[field_key])
        checks[field_key] = kept
        known_all += known
    report = {
        "tables": {k: len(v) for k, v in data.items()},
        "grid": grid,
        "checks": {k: {"passed": len(v) == 0, "anomalies": len(v), "detail": v[:10]} for k, v in checks.items()},
        "all_passed": all(len(v) == 0 for v in checks.values()) and all(g["ok"] for g in grid.values()),
        "total_anomalies": sum(len(v) for v in checks.values()),
        "known_original_anomalies": known_all,
    }
    return report


def self_test():
    ok = True
    # 正例：合法递减序列
    rows = [{"排列方式": "A", "回路数": str(i), "降低系数": f"{1 - i * 0.05:.2f}"} for i in range(1, 6)]
    r = check_derate(rows)
    if r:
        ok = False; print("[FAIL] 正例被误报", r)
    else:
        print("[PASS] 正例：递减序列无误报")
    # 负例：注入回升
    rows.append({"排列方式": "A", "回路数": "6", "降低系数": "0.90"})
    r = check_derate(rows)
    if len(r) != 1:
        ok = False; print("[FAIL] 负例未检出回升", r)
    else:
        print("[PASS] 负例：回路数↑系数回升被检出")
    # BV 负例：温度升高反而变大
    bv = [
        {"环境温度_℃": "25", "带负荷根数": "3", "截面_mm2": "4", "载流量_A": "30"},
        {"环境温度_℃": "30", "带负荷根数": "3", "截面_mm2": "4", "载流量_A": "32"},
    ]
    r = check_bv(bv)
    if not any(x["field"] == "载流量_A" for x in r):
        ok = False; print("[FAIL] BV 温度负例未检出", r)
    else:
        print("[PASS] 负例：温度↑载流量↑ 被检出")
    # BV 负例：截面增大载流量下降
    bv2 = [
        {"环境温度_℃": "25", "带负荷根数": "3", "截面_mm2": "4", "载流量_A": "30"},
        {"环境温度_℃": "25", "带负荷根数": "3", "截面_mm2": "6", "载流量_A": "29"},
    ]
    r = check_bv(bv2)
    if not r:
        ok = False; print("[FAIL] BV 截面负例未检出")
    else:
        print("[PASS] 负例：截面↑载流量↓ 被检出")
    # 穿管负例：截面↑管径↓
    pc = [
        {"电缆型号分组": "G", "穿管条件": "直通", "截面_mm2": "10", "最小管径_mm": "40"},
        {"电缆型号分组": "G", "穿管条件": "直通", "截面_mm2": "16", "最小管径_mm": "32"},
    ]
    r = check_conduit(pc)
    if not r:
        ok = False; print("[FAIL] 穿管截面负例未检出")
    else:
        print("[PASS] 负例：穿管 截面↑管径↓ 被检出")
    # 铜>铝 负例
    yjv = []
    for lay in ("隔热墙中的导管内", "明敷的导管内", "空气中"):
        for mat, v in (("铜芯", 30), ("铝芯", 31)):
            yjv.append({"截面_mm2": "4", "环境温度_℃": "35", "导体材质": mat, "敷设方式": lay, "载流量_A": str(v)})
    r = check_yjv(yjv)
    if not any("铜芯 <= 铝芯" in x.get("detail", "") for x in r):
        ok = False; print("[FAIL] 铜>铝 负例未检出")
    else:
        print("[PASS] 负例：铜芯≤铝芯 被检出")
    # 表9.3-16 负例：温度↑载流量↑ + 根数↑载流量↑ + 管径随截面↓
    w = []
    for sec, amp in (("16", 96), ("25", 95)):
        w.append({"每管根数": "每管二线靠墙", "截面_mm2": sec, "载流量_25_A": str(amp - 5),
                  "载流量_30_A": str(amp), "载流量_35_A": str(amp - 2), "载流量_40_A": str(amp - 1),
                  "管径1_SC_mm": "25", "管径1_MT_mm": "32", "管径2_SC_mm": "20", "管径2_MT_mm": "25"})
    r = check_wdz_conduit(w)
    if not any(x["field"] == "载流量_温度" for x in r):
        ok = False; print("[FAIL] 表9.3-16 温度负例未检出")
    else:
        print("[PASS] 负例：表9.3-16 温度↑载流量↑ 被检出")
    r = check_wdz_conduit([
        {"每管根数": "每管二线靠墙", "截面_mm2": "16", "载流量_25_A": "80", "载流量_30_A": "78",
         "载流量_35_A": "76", "载流量_40_A": "74", "管径1_SC_mm": "32", "管径1_MT_mm": "38",
         "管径2_SC_mm": "25", "管径2_MT_mm": "32"},
        {"每管根数": "每管二线靠墙", "截面_mm2": "25", "载流量_25_A": "120", "载流量_30_A": "118",
         "载流量_35_A": "116", "载流量_40_A": "114", "管径1_SC_mm": "25", "管径1_MT_mm": "38",
         "管径2_SC_mm": "25", "管径2_MT_mm": "32"},
    ])
    if not any(x["field"] == "管径1_SC_mm" for x in r):
        ok = False; print("[FAIL] 表9.3-16 管径负例未检出")
    else:
        print("[PASS] 负例：表9.3-16 截面↑管径↓ 被检出")
    print("self-test:", "ALL PASS" if ok else "FAILED")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=str(DATA_DIR))
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        sys.exit(self_test())
    data = load_data(Path(a.data_dir))
    rep = validate(data)
    _root = DATA_DIR.parent.parent.parent
    try:
        rep["data_dir"] = Path(a.data_dir).resolve().relative_to(_root).as_posix()
    except ValueError:
        rep["data_dir"] = a.data_dir.name
    if a.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print("表行数：", rep["tables"])
        for k, g in rep["grid"].items():
            print(("  [OK] " if g["ok"] else "  [FAIL] ") + f"{k}: {g['actual']}/{g['expected']}")
        for k, c in rep["checks"].items():
            print(("  [OK] " if c["passed"] else "  [FAIL] ") + f"{k}: 异常 {c['anomalies']}")
            for d in c["detail"][:3]:
                print("      ", d)
        for d in rep.get("known_original_anomalies", []):
            print("  [KNOWN] 原表非单调（已回看截图）:", d.get("field"), d.get("x1"), d.get("v1"), "->", d.get("x2"), d.get("v2"), "|", d.get("截图复核"))
        print("总异常:", rep["total_anomalies"], "原表已知异常:", len(rep.get("known_original_anomalies", [])), "结论:", "ALL PASS" if rep["all_passed"] else "HAS ANOMALY")
    out = Path(a.data_dir) / "校验结果.json"
    out.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    sys.exit(0 if rep["all_passed"] else 1)


if __name__ == "__main__":
    main()
