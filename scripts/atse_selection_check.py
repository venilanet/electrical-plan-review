#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""配电箱深度审查 · ATSE 选型检查（AT01~AT05）。

定位：在既有「配电箱深度审查」模块内扩展，不新建 Skill、不改架构、不重复已有功能。
输入以 3c-2 已核实的 26 列回路清单为主，可选接入补充参数、计算电流来源表、
ATSE 参数表、三处图纸出处表；结果逐箱逐回路留痕，确认的设计问题进问题记录，
资料不足一律 BLOCKED 并写明缺什么，不猜测、不把资料缺失当设计错误。

规范依据（前置核实见 references/配电箱深度审查/06-ATSE选型检查.md）：
- GB 51348-2019 第 7.5.4 条第 3 款：PC 级 ATSE 额定电流 ≥ 1.25×回路计算电流
  （1.25 系数由使用者 2026-12-24 核定定稿；本地规范库 OCR 作「125」，数字/符号失真）
- GB 51348-2019 第 7.5.4 条第 4 款：CB 级消防负荷 ATSE 应具有短路保护和过负荷报警功能，
  保护选择性应与上下级保护电器相配合
- GB 51348-2019 第 7.5.4 条第 5 款：CB 级应急照明负荷 ATSE 保护选择性应与上下级配合
- GB 51348-2019 第 7.6.1 条第 2 款：上下级保护电器动作宜具有选择性，各级之间应能协调配合

硬纪律：
- 不以开关整定 In 代替 ATSE 额定 Ie；不以负荷电流/回路 Ib 代替负荷计算电流 Ic。
- 型号中的壳架与额定电流按使用者核定口径区分：明确标壳架时按对照表核验（AT06）；图未标壳架时型号单数字默认为额定电流 Ie（不用 `整定In_A` 列代替 Ie）。
- 不估算回路预期短路电流；图纸无 Ikp 或无 ATSE 耐受参数一律 BLOCKED。
- 级别未标注时标 BLOCKED，不默认 PC 或 CB；CB 级不套用 1.25 公式。
- 识别不到 ATSE 的箱子在记录中标「未识别 ATSE」，计入覆盖数，不静默跳过。
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

SIX_STATES = ("PASS", "FAIL", "BLOCKED", "UNREADABLE", "N/A", "NOT_RUN")

# 判定规则编号 → 检查项名称
AT_RULES = {
    "AT01": "PC级电流校核（Ie ≥ 1.25×Ic）",
    "AT02": "PC级短路耐受校核（Icm ≥ 预期短路峰值Ikp；Icw仅留痕有效值，不直比峰值）",
    "AT03": "CB级消防/应急照明负荷检查（短路保护/过负荷报警/上下级配合）",
    "AT04": "图纸一致性（系统图/设备选型表/设计说明三处型号·级别·Ie·极数）",
    "AT05": "ATSE 识别与双电源箱清单先行",
    "AT06": "壳架—额定电流匹配（使用者2026-12-25核定对照表）",
}

BASIS = {
    "AT01": "GB 51348-2019 第7.5.4条第3款（PC级，1.25系数经使用者2026-12-24核定）",
    "AT01_NA": "GB 51348-2019 第7.5.4条第3款（仅适用PC级，CB级不适用1.25公式）",
    "AT02": "GB 51348-2019 第7.5.4条第3款（PC级应能耐受回路预期短路电流）",
    "AT03": "GB 51348-2019 第7.5.4条第4/5款 + 第7.6.1条第2款（CB级消防/应急照明负荷）",
    "AT03_FIRE": "GB 51348-2019 第7.5.4条第4款 + 第7.6.1条第2款（CB级消防负荷）",
    "AT03_EMERG": "GB 51348-2019 第7.5.4条第5款 + 第7.6.1条第2款（CB级应急照明负荷）",
    "AT04": "GB 51348-2019 第7.5.4条（选型一致性）；图纸三源比对",
    "AT05": "图纸识别与覆盖（系统图文字/块属性 + 双电源箱筛查）",
    "AT06": "使用者2026-12-25核定「ATSE 同一壳架下可选用的额定电流」对照表（references/data/ATSE-壳架额定电流对照.csv；产品选型参数口径，非强条）；图未标壳架时型号单数字默认为额定电流Ie",
}

RECORD_COLS = [
    "箱号", "电箱名称", "图号", "回路", "规则编号", "检查项",
    "ATSE型号", "ATSE级别", "ATSE壳架_A", "ATSE_Ie_A", "ATSE极数",
    "Ic_A", "Ic来源", "1.25×Ic_A",
    "预期短路电流Ikp_kA", "ATSE耐受Icw_kA", "ATSE接通Icm_kA",
    "判定", "缺项说明", "判定依据/条文出处", "证据来源通道",
    "三处出处", "备注",
]

LIST_COLS = [
    "箱号", "电箱名称", "图号", "进线行数", "筛查信号", "ATSE识别状态",
    "ATSE型号", "ATSE级别", "ATSE壳架_A", "ATSE_Ie_A", "ATSE极数", "识别来源通道", "备注",
]

PROBLEM_COLS = [
    "问题编号", "问题等级", "图纸名称及编号", "配电箱编号", "回路编号",
    "原设计参数", "复核计算结果", "问题描述", "规范依据", "整改建议",
    "证据位置", "可信程度", "判断状态", "规则编号", "计算明细行号",
]

THREE_SOURCES = ("系统图", "设备选型表", "设计说明")
THREE_FIELDS = ("型号", "级别", "Ie_A", "极数")

# 双电源箱先行筛查信号（进线两路 / 母联 / ATS 字样）
DUAL_SIGNALS = ("ATSE", "ATS", "双电源", "切换", "母联", "互投", "两路进线")

# 壳架—额定电流对照表（使用者 2026-12-25 核定；产品选型参数口径，非强条）
FRAME_TABLE_PATH = Path(__file__).resolve().parent.parent / "references/data/ATSE-壳架额定电流对照.csv"


def load_frame_table() -> tuple[dict[int, list[float]], dict[int, str]]:
    """返回 ({壳架: [可选Ie数值]}, {壳架: 可选Ie原始标签})；文件缺失即显式报错，不内猜。"""
    numeric: dict[int, list[float]] = {}
    labels: dict[int, str] = {}
    for r in load_csv(FRAME_TABLE_PATH):
        f = num(r.get("壳架_A"))
        if f is None:
            continue
        key = int(f)
        raw = [x.strip() for x in re.split(r"[;；,，、]", str(r.get("可选额定电流_A") or "")) if x.strip()]
        vals = [v for x in raw if (v := num(x)) is not None]
        if vals:
            numeric[key] = vals
            labels[key] = "/".join(raw)
    if not numeric:
        raise RuntimeError(f"壳架—额定电流对照表为空或不可读：{FRAME_TABLE_PATH}")
    return numeric, labels


def load_csv(path: Path | None) -> list[dict]:
    if not path or not path.is_file():
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, cols: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in cols})


def fmt(v: float | None, nd: int = 2) -> str:
    if v is None:
        return ""
    if nd == 0:  # 整数档位（壳架号）不得 rstrip 末尾 0，否则 160→16
        return str(int(round(v)))
    s = f"{v:.{nd}f}".rstrip("0").rstrip(".")
    return s or "0"


def num(s) -> float | None:
    if s is None:
        return None
    t = str(s).strip().replace(" ", "")
    if not t or t in ("—", "-", "/", "无", "不适用", "资料不足", "N/A", "未标注"):
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", t)
    return float(m.group(0)) if m else None


FRAME_IES, FRAME_LABELS = load_frame_table()
FRAMES = set(FRAME_IES)
ALL_IES = {v for vals in FRAME_IES.values() for v in vals}
FRAME_OF_IE = {v: sorted(f for f, vals in FRAME_IES.items() if v in vals) for v in ALL_IES}


def norm(s) -> str:
    return re.sub(r"\s+", "", str(s or "")).upper().replace("Ａ", "A").replace("级", "级")


def parse_atse_text(text: str) -> dict:
    """提取型号、壳架、级别、Ie、极数。明确标壳架时按壳架/额定电流区分；未标壳架时单数字默认为 Ie；不回退到整定 In。"""
    t = str(text or "").strip()
    out = {"型号": "", "级别": "", "壳架_A": None, "Ie_A": None, "极数": "", "解析留痕": ""}
    if not re.search(r"ATSE|ATS|双电源", t, re.I):
        return out
    out["型号"] = t
    m = re.search(r"(PC|CB)\s*级", t, re.I)
    if m:
        out["级别"] = m.group(1).upper() + "级"
    m = re.search(r"(\d+)\s*P\b", t, re.I)
    if m:
        out["极数"] = m.group(1) + "P"

    # 1) 显式成对写法：壳架/额定电流（ATSE-160/100b-4P、WATSN-100/63A、壳架160 额定电流100A）
    for pm in re.finditer(
        r"(?:壳架\s*(?:电流)?\s*)?(\d{2,4})\s*(?:壳架|A)?\s*(?:[/\-－—、,，]|\s+)\s*"
        r"(?:额定电流\s*|Ie\s*[=:]?\s*)?(\d{2,4})\s*(b|B)?\s*A?", t, re.I):
        f, ie = int(pm.group(1)), float(pm.group(2))
        if f in FRAMES:
            out["壳架_A"], out["Ie_A"] = f, ie
            out["解析留痕"] = f"壳架/额定电流成对写法：{pm.group(0).strip()}"
            return out

    # 2) 显式标注 Ie / 额定电流 / 壳架
    ml = re.search(r"(?:Ie|额定电流)\s*[=:：]?\s*(\d{2,4})\s*(b|B)?\s*A?", t, re.I)
    if ml:
        out["Ie_A"] = float(ml.group(1))
        out["解析留痕"] = f"显式标注额定电流：{ml.group(0).strip()}"
    mf = re.search(r"壳架\s*(?:电流)?\s*[=:：]?\s*(\d{2,4})", t, re.I)
    if mf and int(mf.group(1)) in FRAMES:
        out["壳架_A"] = int(mf.group(1))
        out["解析留痕"] = (out["解析留痕"] + "；" if out["解析留痕"] else "") + f"显式标注壳架：{mf.group(0).strip()}"
    if out["Ie_A"] is not None or out["壳架_A"] is not None:
        return out

    # 3) 带 b 后缀的额定电流写法（ATSE-100b-4P）
    mb = re.search(r"(?:ATSE|ATS)[^\d]{0,4}(\d{2,4})\s*b\b", t, re.I)
    if mb:
        out["Ie_A"] = float(mb.group(1))
        out["解析留痕"] = f"b后缀额定电流：{mb.group(0).strip()}"
        return out

    # 4) 单数字兜底：使用者2026-12-25核定「图未标壳架，就默认为是整定电流」→ 按额定电流 Ie 采纳
    m = re.search(r"(?:ATSE|ATS)[^\d]{0,4}(\d+(?:\.\d+)?)\s*A?(?=[-//\s]|$)", t, re.I)
    if not m:
        m = re.search(r"(\d+(?:\.\d+)?)\s*A", t, re.I)
    if m:
        v = float(m.group(1))
        out["Ie_A"] = v
        out["解析留痕"] = f"图未标壳架，单数字{v:g}A按额定电流Ie采纳（使用者2026-12-25核定）"
    return out


def is_dual_box(box_id: str, box_name: str, rows: list[dict]) -> tuple[bool, str, int]:
    """双电源箱清单先行：进线两路 / 母联 / ATS 字样筛查。"""
    texts = [box_id, box_name]
    for r in rows:
        for k in ("开关", "回路用途", "电箱名称", "证据说明"):
            texts.append(str(r.get(k) or ""))
    joined = " ".join(texts)
    sig = [s for s in DUAL_SIGNALS if s.lower() in joined.lower()]
    in_count = sum(1 for r in rows if (r.get("回路编号") or "").strip() == "进线")
    if in_count >= 2:
        sig.append("进线两路")
    return (bool(sig), "；".join(dict.fromkeys(sig)), in_count)


def extract_boxes(circuits: list[dict]) -> list[dict]:
    """按 (图号, 电箱编号) 聚箱，返回双电源箱清单及逐箱原始行。"""
    buckets: dict[tuple[str, str], list[dict]] = {}
    for r in circuits:
        k = ((r.get("图号") or "").strip(), (r.get("电箱编号") or "").strip())
        buckets.setdefault(k, []).append(r)
    boxes = []
    for (dwg, box), rows in sorted(buckets.items()):
        name = (rows[0].get("电箱名称") or "").strip()
        hit, sig, in_count = is_dual_box(box, name, rows)
        if not hit:
            continue
        # 识别 ATSE：优先进线行，其次全箱文字
        parsed = None
        src_channel = ""
        for r in rows:
            if (r.get("回路编号") or "").strip() == "进线":
                p = parse_atse_text(r.get("开关") or "")
                if p["型号"]:
                    parsed = p
                    src_channel = f"系统图进线开关文字（图号{dwg} 箱{box}）"
                    break
        if parsed is None:
            for r in rows:
                p = parse_atse_text(" ".join(str(r.get(k) or "") for k in ("开关", "回路用途", "证据说明")))
                if p["型号"]:
                    parsed = p
                    src_channel = f"系统图文字/块属性（图号{dwg} 箱{box}）"
                    break
        boxes.append({
            "图号": dwg, "箱号": box, "电箱名称": name, "rows": rows,
            "进线行数": in_count, "筛查信号": sig,
            "atse": parsed or {"型号": "", "级别": "", "壳架_A": None, "Ie_A": None, "极数": "", "解析留痕": ""},
            "识别状态": "已识别" if parsed else "未识别 ATSE",
            "识别来源通道": src_channel,
        })
    return boxes


def build_calc_index(calc_rows: list[dict], box_map: dict[tuple[str, str], dict]) -> dict[tuple[str, str], dict]:
    """Ic 来源：显式 Ic_A 优先，其次 Pn/Kd/cosφ 推导；绝不取回路 Ib 或开关整定。"""
    idx: dict[tuple[str, str], dict] = {}
    for r in calc_rows:
        box = (r.get("箱号") or "").strip()
        dwg = (r.get("图号") or "").strip()
        if not dwg:
            dwg = next((k[0] for k in box_map if k[1] == box), "")
        k = (dwg, box)
        ic = num(r.get("Ic_A"))
        pn, kd, cosphi = num(r.get("Pn_kW")), num(r.get("Kd")), num(r.get("cosφ") or r.get("cosPhi"))
        src = (r.get("来源通道") or "").strip()
        basis = (r.get("依据说明") or "").strip()
        if ic is not None:
            if not src:
                continue  # 缺来源不采信
            idx[k] = {"Ic_A": ic, "来源": f"Ic={fmt(ic)}A（{src}{('；' + basis) if basis else ''}）"}
        elif all(v is not None for v in (pn, kd, cosphi)) and src:
            # 相别按完整键（图号, 箱号）查；仅当该键缺失且箱号在全套唯一时回退，绝不默认三相掩盖单相
            info = box_map.get(k)
            if info is None:
                same = [v for kk, v in box_map.items() if kk[1] == box]
                info = same[0] if len(same) == 1 else {}
            phase = (info.get("相别") or "").strip()
            if not phase:
                idx[k] = {"Ic_A": None, "来源": "缺相别（不以默认三相推导，防单相Ic偏小假PASS）"}
                continue
            u = 0.38 if phase.count("L") >= 2 else 0.22
            denom = (math.sqrt(3) * u * cosphi) if u == 0.38 else (u * cosphi)
            ic = (pn * kd) / denom  # kW / kV = A，无需再乘1000
            formula = f"Pn×Kd/(√3×0.38×cosφ)" if u == 0.38 else "Pn×Kd/(0.22×cosφ)"
            idx[k] = {"Ic_A": ic,
                      "来源": f"{formula}：Pn={fmt(pn)}kW,Kd={fmt(kd)},cosφ={fmt(cosphi)}（{src}）"}
    return idx


def build_param_index(param_rows: list[dict], three_rows: list[dict]) -> tuple[dict, dict]:
    pidx = {}
    for r in param_rows:
        k = ((r.get("图号") or "").strip(), (r.get("箱号") or "").strip())
        pidx[k] = r
    tidx: dict[tuple[str, str], dict[str, dict]] = {}
    for r in three_rows:
        k = ((r.get("图号") or "").strip(), (r.get("箱号") or "").strip())
        ch = (r.get("来源通道") or "").strip()
        if ch in THREE_SOURCES:
            tidx.setdefault(k, {})[ch] = r
    return pidx, tidx


def norm_three_val(field: str, val: str) -> str:
    v = norm(val)
    if field == "Ie_A":
        n = num(val)
        return fmt(n) if n is not None else ""
    return v


def check_three_source(k: tuple[str, str], tsrc: dict, atse: dict,
                       src_channel: str) -> tuple[str, str, str]:
    """AT04：三处型号/级别/Ie/极数比对；缺源或级别未标 → BLOCKED；冲突 → FAIL。"""
    src = dict(tsrc)
    if THREE_SOURCES[0] not in src and atse.get("型号"):
        src[THREE_SOURCES[0]] = {
            "型号": atse["型号"], "级别": atse["级别"],
            "Ie_A": fmt(atse["Ie_A"]) if atse["Ie_A"] is not None else "",
            "极数": atse["极数"], "出处": src_channel,
        }
    missing = [c for c in THREE_SOURCES if c not in src]
    if missing:
        return ("BLOCKED", f"缺三处来源：{'、'.join(missing)}（不默认一致）", "")
    places = []
    diffs = []
    for ch in THREE_SOURCES:
        r = src[ch]
        place = f"{ch}:{r.get('出处') or '出处未注明'}"
        places.append(place)
        for f in THREE_FIELDS:
            v = norm_three_val(f, r.get(f))
            if not v:
                diffs.append(f"{ch}缺{f}")
            for ch2 in THREE_SOURCES:
                if ch2 <= ch:
                    continue
                v2 = norm_three_val(f, src[ch2].get(f))
                if v and v2 and v != v2:
                    diffs.append(f"{f}不一致（{ch}={r.get(f)} / {ch2}={src[ch2].get(f)}）")
    # 级别未标注不默认 PC/CB
    for ch in THREE_SOURCES:
        if not norm_three_val("级别", src[ch].get("级别")):
            diffs.append(f"{ch}级别未标注（不默认PC/CB）")
    uniq = list(dict.fromkeys(diffs))
    if any("不一致" in d for d in uniq):
        return ("FAIL", "；".join(uniq), "；".join(places))
    if uniq:
        return ("BLOCKED", "；".join(uniq), "；".join(places))
    return ("PASS", "", "；".join(places))


def check_fire_emergency(box: dict) -> str:
    joined = " ".join([box["电箱名称"]] + [str(r.get("回路用途") or "") for r in box["rows"]])
    if "消防" in joined or "应急照明" in joined:
        return "消防负荷" if "消防" in joined else "应急照明负荷"
    if any((r.get("是否消防回路") or "").strip() == "是" for r in box["rows"]):
        return "消防负荷"
    return ""


def blank_record(box: dict, rule: str, circuit: str = "进线") -> dict:
    return {
        "箱号": box["箱号"], "电箱名称": box["电箱名称"], "图号": box["图号"],
        "回路": circuit, "规则编号": rule, "检查项": AT_RULES[rule],
        "ATSE型号": box["atse"]["型号"], "ATSE级别": box["atse"]["级别"],
        "ATSE壳架_A": fmt(box["atse"].get("壳架_A"), 0),
        "ATSE_Ie_A": fmt(box["atse"]["Ie_A"]), "ATSE极数": box["atse"]["极数"],
        "Ic_A": "", "Ic来源": "", "1.25×Ic_A": "",
        "预期短路电流Ikp_kA": "", "ATSE耐受Icw_kA": "", "ATSE接通Icm_kA": "",
        "判定": "BLOCKED", "缺项说明": "", "判定依据/条文出处": BASIS[rule],
        "证据来源通道": box["识别来源通道"] or "系统图筛查（未提取到ATSE）",
        "三处出处": "", "备注": "",
    }


def evaluate(box: dict, calc_idx: dict, param_idx: dict, three_idx: dict,
             extra_idx: dict) -> list[dict]:
    k = (box["图号"], box["箱号"])
    p = param_idx.get(k, {})
    atse = dict(box["atse"])
    # 参数表有更完整的提取值时补齐（不覆盖系统图识别的型号文字）
    if not atse["型号"] and p.get("型号"):
        atse["型号"] = p["型号"]
        box["识别状态"] = "已识别"
        box["识别来源通道"] = f"ATSE参数表（{p.get('参数来源通道') or '未注明'}）"
    for f in ("级别", "极数"):
        if not atse.get(f) and p.get(f):
            atse[f] = p[f]
    if atse.get("壳架_A") is None and num(p.get("壳架_A")) is not None:
        atse["壳架_A"] = int(num(p["壳架_A"]))
    if atse["Ie_A"] is None and num(p.get("Ie_A")) is not None:
        atse["Ie_A"] = num(p["Ie_A"])
    box["atse"] = atse

    recs: list[dict] = []
    lv = atse["级别"].upper().replace("级", "")
    ie = atse["Ie_A"]
    ic_info = calc_idx.get(k)

    # AT05 识别与覆盖留痕
    r5 = blank_record(box, "AT05")
    if box["识别状态"] == "未识别 ATSE":
        r5["判定"] = "BLOCKED"
        r5["缺项说明"] = "未识别 ATSE：系统图文字/块属性未提取到型号、Ie、级别、极数，不计静默跳过"
        r5["备注"] = f"筛查信号={box['筛查信号']}；进线行数={box['进线行数']}"
    else:
        miss_id = [f for f in ("型号", "级别", "Ie_A", "极数") if not (atse[f] if f != "Ie_A" else atse[f] is not None)]
        r5["判定"] = "PASS" if not miss_id else "BLOCKED"
        r5["缺项说明"] = "识别字段缺：" + "、".join(miss_id) if miss_id else ""
        r5["备注"] = f"筛查信号={box['筛查信号']}；进线行数={box['进线行数']}"
    r5["判定依据/条文出处"] = BASIS["AT05"]
    recs.append(r5)

    # AT01 PC 级电流校核
    r1 = blank_record(box, "AT01")
    if box["识别状态"] == "未识别 ATSE":
        r1["缺项说明"] = "未识别 ATSE（缺型号/级别/Ie/极数），无法校核"
    elif lv == "CB":
        r1["判定"] = "N/A"
        r1["判定依据/条文出处"] = BASIS["AT01_NA"]
        r1["备注"] = "CB级不套用1.25公式"
    elif lv != "PC":
        r1["判定"] = "BLOCKED"
        r1["缺项说明"] = "ATSE级别未标注或不是PC/CB（不默认PC或CB）"
    else:
        need = []
        if ic_info is None or ic_info.get("Ic_A") is None:
            need.append("回路计算电流Ic（须来自负荷计算并注明Pn/Kd/cosφ来源；不以负荷电流或开关整定代替）")
        if ie is None:
            need.append("ATSE额定电流Ie（不以开关整定In代替）")
        if need:
            r1["缺项说明"] = "缺：" + "；".join(need)
            if ic_info and ic_info.get("来源"):
                r1["Ic来源"] = ic_info["来源"]
        else:
            ic = ic_info["Ic_A"]
            r1["Ic_A"] = fmt(ic)
            r1["Ic来源"] = ic_info["来源"]
            r1["1.25×Ic_A"] = fmt(1.25 * ic)
            r1["判定"] = "PASS" if ie + 1e-9 >= 1.25 * ic else "FAIL"
            if r1["判定"] == "FAIL":
                r1["缺项说明"] = f"Ie={fmt(ie)}A < 1.25×Ic={fmt(1.25*ic)}A，差{fmt(1.25*ic-ie)}A"
            r1["备注"] = "1.25系数经使用者2026-12-24核定"
    recs.append(r1)

    # AT02 PC 级短路耐受校核
    r2 = blank_record(box, "AT02")
    if box["识别状态"] == "未识别 ATSE":
        r2["缺项说明"] = "未识别 ATSE，无法校核短路耐受"
    elif lv == "CB":
        r2["判定"] = "N/A"
        r2["备注"] = "AT02仅适用PC级（CB级按AT03检查保护与配合）"
    elif lv != "PC":
        r2["判定"] = "BLOCKED"
        r2["缺项说明"] = "ATSE级别未标注（不默认PC或CB）"
    else:
        ikp = num(extra_idx.get((k[0], k[1], "进线"), {}).get("预期短路电流Ikp_kA")
                  or p.get("预期短路电流Ikp_kA"))
        icw = num(p.get("额定短时耐受Icw_kA"))
        icm = num(p.get("短路接通能力Icm_kA"))
        r2["预期短路电流Ikp_kA"] = fmt(ikp)
        r2["ATSE耐受Icw_kA"] = fmt(icw)
        r2["ATSE接通Icm_kA"] = fmt(icm)
        need = []
        if ikp is None:
            need.append("回路预期短路电流Ikp（不估算，须注明峰值/有效值口径）")
        if icm is None:
            need.append("ATSE额定短路接通能力Icm（峰值口径；仅有效值Icw不得与峰值Ikp直比判PASS，分断能力Icu不可替代）")
        if need:
            r2["缺项说明"] = "缺：" + "；".join(need)
        else:
            r2["判定"] = "PASS" if icm + 1e-9 >= ikp else "FAIL"
            if r2["判定"] == "FAIL":
                r2["缺项说明"] = f"短路接通能力Icm={fmt(icm)}kA < 预期短路峰值Ikp={fmt(ikp)}kA"
            if icw is not None:
                r2["备注"] = f"额定短时耐受Icw={fmt(icw)}kA（有效值，仅留痕不与峰值直比）"
    recs.append(r2)

    # AT03 CB 级消防 / 应急照明负荷检查
    load_kind = check_fire_emergency(box)
    r3 = blank_record(box, "AT03")
    if lv == "PC":
        r3["判定"] = "N/A"
        r3["备注"] = "AT03仅适用CB级" + ("" if not load_kind else f"；本箱属{load_kind}")
    elif lv != "CB":
        r3["判定"] = "BLOCKED"
        r3["缺项说明"] = "ATSE级别未标注或不是PC/CB（不默认PC或CB，不得记N/A）"
    elif not load_kind:
        r3["判定"] = "N/A"
        r3["备注"] = "CB级但非消防/应急照明负荷，AT03不适用"
        r3["判定依据/条文出处"] = BASIS["AT03_FIRE"]
    else:
        r3["判定依据/条文出处"] = BASIS["AT03_FIRE"] if load_kind == "消防负荷" else BASIS["AT03_EMERG"]
        sc = norm(p.get("短路保护"))
        oa = norm(p.get("过负荷保护动作") or p.get("过负荷报警"))
        coord = norm(p.get("上下级配合"))
        r3["备注"] = f"负荷类型={load_kind}；短路保护={p.get('短路保护') or '未注'}；过负荷={p.get('过负荷保护动作') or p.get('过负荷报警') or '未注'}；上下级配合={p.get('上下级配合') or '未注'}"
        need = []
        if not sc or sc in ("无", "否", "NONE", "不明确"):
            need.append("短路保护配置")
        if not oa or oa in ("无", "否", "NONE", "不明确"):
            need.append("过负荷报警配置（消防负荷只报警不跳闸口径以原文为准）")
        elif load_kind == "消防负荷" and any(w in oa for w in ("跳闸", "断电")) and "报警" not in oa:
            need.append("消防负荷过负荷应作用于报警而非跳闸（与7.5.4第4款冲突）")
        if not coord or coord in ("无", "否", "NONE", "不明确"):
            need.append("上下级保护配合说明（含上级保护电器）")
        bad = [x for x in need if "冲突" in x]
        missing_cfg = [x for x in need if "冲突" not in x]
        if bad:
            r3["判定"] = "FAIL"
            r3["缺项说明"] = "；".join(bad + missing_cfg)
        elif missing_cfg:
            r3["判定"] = "BLOCKED"
            r3["缺项说明"] = "缺：" + "；".join(missing_cfg)
        else:
            r3["判定"] = "PASS"
    recs.append(r3)

    # AT04 三处图纸一致性
    r4 = blank_record(box, "AT04")
    if box["识别状态"] == "未识别 ATSE":
        r4["判定"] = "BLOCKED"
        r4["缺项说明"] = "未识别 ATSE，无法做三处一致性比对"
    else:
        st, miss, places = check_three_source(k, three_idx.get(k, {}), atse, box["识别来源通道"])
        r4["判定"], r4["缺项说明"], r4["三处出处"] = st, miss, places
    recs.append(r4)

    # AT06 壳架—额定电流匹配（使用者2026-12-25核定对照表）
    r6 = blank_record(box, "AT06")
    frame = atse.get("壳架_A")
    if box["识别状态"] == "未识别 ATSE":
        r6["缺项说明"] = "未识别 ATSE，无法核壳架—额定电流匹配"
    elif frame is None and ie is None:
        r6["缺项说明"] = "缺额定电流Ie（型号未标壳架，亦未标电流值）"
    elif frame is None:
        frames_for_ie = FRAME_OF_IE.get(ie, [])
        if not frames_for_ie:
            r6["判定"] = "FAIL"
            r6["缺项说明"] = f"Ie={fmt(ie)}A 不在核定壳架—额定电流对照表任一档内，且型号未标壳架号"
        else:
            r6["判定"] = "PASS"
            r6["备注"] = (f"图未标壳架，按使用者2026-12-25核定口径型号电流视为Ie={fmt(ie)}A；"
                          f"Ie在核定表内（对应壳架 {'/'.join(map(str, frames_for_ie))}），壳架未核")
    elif frame not in FRAME_IES:
        r6["缺项说明"] = (f"壳架{frame}不在核定对照表（{'/'.join(map(str, sorted(FRAMES)))}），无法核验")
    elif ie is None:
        r6["缺项说明"] = (f"缺额定电流Ie（壳架{frame}可选：{FRAME_LABELS[frame]}；"
                          "不以壳架号代替Ie）")
    elif ie in FRAME_IES[frame]:
        r6["判定"] = "PASS"
        r6["备注"] = f"壳架{frame} / Ie={fmt(ie)}A 在核定可选清单内（{FRAME_LABELS[frame]}）"
    else:
        r6["判定"] = "FAIL"
        r6["缺项说明"] = (f"壳架{frame}可选额定电流仅 {FRAME_LABELS[frame]}，"
                          f"实际Ie={fmt(ie)}A 不匹配（壳架号可能被误作Ie，须核型号与参数表）")
    if atse.get("解析留痕") and "图未标壳架" not in r6["备注"]:
        r6["备注"] = (r6["备注"] + "；" if r6["备注"] else "") + atse["解析留痕"]
    recs.append(r6)
    return recs


def build_problems(recs: list[dict]) -> list[dict]:
    out = []
    for r in recs:
        if r["判定"] != "FAIL":
            continue
        out.append({
            "问题编号": f"AT-{len(out)+1:03d}",
            "问题等级": "B" if r["规则编号"] in ("AT01", "AT02", "AT03") else "C",
            "图纸名称及编号": r["图号"],
            "配电箱编号": r["箱号"],
            "回路编号": r["回路"],
            "原设计参数": f"ATSE={r['ATSE型号'] or '未识别'}，级别={r['ATSE级别'] or '未注'}，Ie={r['ATSE_Ie_A'] or '未注'}A，Ic={r['Ic_A'] or '未注'}A",
            "复核计算结果": f"{r['1.25×Ic_A'] and '1.25×Ic=' + r['1.25×Ic_A'] + 'A；' or ''}{r['缺项说明']}",
            "问题描述": r["检查项"] + "：" + r["缺项说明"],
            "规范依据": r["判定依据/条文出处"],
            "整改建议": "按核实条文复核并调整ATSE选型/图纸标注",
            "证据位置": r["三处出处"] or r["证据来源通道"],
            "可信程度": "高", "判断状态": "确定错误",
            "规则编号": r["规则编号"], "计算明细行号": "",
        })
    return out


def coverage_report(boxes: list[dict], recs: list[dict]) -> dict:
    by_rule = {}
    for rule in AT_RULES:
        rs = [r for r in recs if r["规则编号"] == rule]
        by_rule[rule] = dict(Counter(r["判定"] for r in rs))
    reasons = Counter()
    for r in recs:
        if r["判定"] == "BLOCKED" and r["缺项说明"]:
            txt = r["缺项说明"]
            key = txt.split("；")[0]
            if len(key) > 90:
                key = key[:90] + "…"
            reasons[f"{r['规则编号']} · {key}"] += 1
    return {
        "双电源箱总数": len(boxes),
        "已查数": sum(1 for b in boxes if b["识别状态"] == "已识别"),
        "未识别ATSE箱数": sum(1 for b in boxes if b["识别状态"] != "已识别"),
        "判定分布(逐检查项)": by_rule,
        "判定合计": dict(Counter(r["判定"] for r in recs)),
        "BLOCKED原因分布": dict(reasons),
        "规则集": AT_RULES,
        "依据": BASIS,
    }


def run(circuits: Path, out_dir: Path, extra: Path | None = None,
        calc: Path | None = None, params: Path | None = None,
        three_source: Path | None = None) -> dict:
    circ_rows = load_csv(circuits)
    extra_rows = load_csv(extra)
    calc_rows = load_csv(calc)
    param_rows = load_csv(params)
    three_rows = load_csv(three_source)
    boxes = extract_boxes(circ_rows)
    box_map = {(b["图号"], b["箱号"]): {"相别": next(
        (r.get("相别") or "" for r in b["rows"] if (r.get("回路编号") or "").strip() == "进线"),
        "")} for b in boxes}
    calc_idx = build_calc_index(calc_rows, box_map)
    param_idx, three_idx = build_param_index(param_rows, three_rows)
    extra_idx = {(r.get("图号", "").strip(), r.get("电箱编号", "").strip(),
                  r.get("回路编号", "").strip()): r for r in extra_rows}

    list_rows = []
    recs = []
    for b in boxes:
        list_rows.append({
            "箱号": b["箱号"], "电箱名称": b["电箱名称"], "图号": b["图号"],
            "进线行数": b["进线行数"], "筛查信号": b["筛查信号"],
            "ATSE识别状态": b["识别状态"],
            "ATSE型号": b["atse"]["型号"], "ATSE级别": b["atse"]["级别"],
            "ATSE壳架_A": fmt(b["atse"].get("壳架_A"), 0),
            "ATSE_Ie_A": fmt(b["atse"]["Ie_A"]), "ATSE极数": b["atse"]["极数"],
            "识别来源通道": b["识别来源通道"],
            "备注": "进线回路不静默跳过" if b["识别状态"] != "已识别" else "",
        })
        recs.extend(evaluate(b, calc_idx, param_idx, three_idx, extra_idx))

    out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(out_dir / "ATSE-双电源箱清单.csv", LIST_COLS, list_rows)
    write_csv(out_dir / "ATSE-逐箱逐回路检查记录.csv", RECORD_COLS, recs)
    problems = build_problems(recs)
    write_csv(out_dir / "ATSE-问题记录.csv", PROBLEM_COLS, problems)
    cov = coverage_report(boxes, recs)
    (out_dir / "ATSE-覆盖回报.json").write_text(json.dumps(cov, ensure_ascii=False, indent=2), encoding="utf-8")
    md = [
        "# ATSE 选型检查覆盖回报",
        "",
        f"- 双电源箱总数：{cov['双电源箱总数']}；已查数：{cov['已查数']}；未识别 ATSE：{cov['未识别ATSE箱数']}",
        f"- 逐检查项判定合计：{cov['判定合计']}",
        "- 缺项一律 BLOCKED，写明缺什么；不估算短路电流、不默认 PC/CB、不以整定 In 代替 Ie、不以负荷电流代替 Ic；AT06 按使用者2026-12-25核定口径：明确标壳架时按壳架—额定电流对照表核验，图未标壳架时型号单数字默认为额定电流 Ie。",
        "",
        "| 规则 | 检查项 | PASS | FAIL | BLOCKED | N/A |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for rule, name in AT_RULES.items():
        d = by_rule_counts(recs, rule)
        md.append(f"| {rule} | {name} | {d['PASS']} | {d['FAIL']} | {d['BLOCKED']} | {d['N/A']} |")
    md += ["", "## BLOCKED 原因分布", ""]
    for k, v in sorted(cov["BLOCKED原因分布"].items(), key=lambda x: -x[1]):
        md.append(f"- {k}：{v}")
    (out_dir / "ATSE-覆盖回报.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return cov


def by_rule_counts(recs: list[dict], rule: str) -> Counter:
    return Counter(r["判定"] for r in recs if r["规则编号"] == rule)


def write_fixture(d: Path, circuits: list[dict], calc: list[dict],
                  params: list[dict] | None = None, three: list[dict] | None = None,
                  extra: list[dict] | None = None) -> None:
    write_csv(d / "circuits.csv",
              ["图号", "图框", "电箱编号", "电箱名称", "回路编号", "回路用途", "相别", "开关",
               "整定In_A", "极数", "线缆规格", "线缆截面_mm2", "敷设方式", "负荷Pe_kW",
               "计算电流Ib_A", "修正后载流量Iz_A", "上级开关In_A", "是否消防回路", "证据说明"],
              circuits)
    write_csv(d / "calc.csv",
              ["图号", "箱号", "回路编号", "Pn_kW", "Kd", "cosφ", "Ic_A", "来源通道", "依据说明"],
              calc)
    write_csv(d / "params.csv",
              ["图号", "箱号", "型号", "级别", "壳架_A", "Ie_A", "极数", "额定短时耐受Icw_kA",
               "短路接通能力Icm_kA", "短路保护", "过负荷保护动作", "上下级配合",
               "上级保护电器", "参数来源通道"],
              params or [])
    write_csv(d / "three.csv",
              ["图号", "箱号", "来源通道", "型号", "级别", "Ie_A", "极数", "出处"],
              three or [])
    write_csv(d / "extra.csv",
              ["图号", "电箱编号", "回路编号", "预期短路电流Ikp_kA", "开关分断能力Icu_kA"],
              extra or [])


def _c(dwg, box, name, ck, sw, extra=None) -> dict:
    r = {"图号": dwg, "图框": dwg, "电箱编号": box, "电箱名称": name,
         "回路编号": ck, "回路用途": "进线" if ck == "进线" else "照明",
         "相别": "L1L2L3", "开关": sw, "整定In_A": "100" if ck == "进线" else "16",
         "极数": "4P" if ck == "进线" else "3P", "负荷Pe_kW": "", "证据说明": f"{dwg} {box} {ck}"}
    if extra:
        r.update(extra)
    return r


def _base(d: Path) -> None:
    """干净基线：PC 级壳架160 / Ie=100b，Ic=60A（1.25×60=75≤100），Ikp=20kA/Icw=30kA，三源一致。"""
    circuits = [
        _c("S-01", "AT1", "双电源切换箱", "进线", "ATSE-160/100b-4P/PC级"),
        _c("S-01", "AT1", "双电源切换箱", "W1", "MCB-C16A/3P", {"负荷Pe_kW": "20"}),
    ]
    calc = [{"图号": "S-01", "箱号": "AT1", "回路编号": "进线", "Ic_A": "60",
             "来源通道": "负荷计算书P12", "依据说明": "Pn=90kW/Kd=0.9/cosφ=0.85"}]
    params = [{"图号": "S-01", "箱号": "AT1", "型号": "ATSE-160/100b-4P/PC级", "级别": "PC级",
               "壳架_A": "160", "Ie_A": "100", "极数": "4P", "额定短时耐受Icw_kA": "30",
               "短路接通能力Icm_kA": "50", "参数来源通道": "设计说明4.16条"}]
    three = [{"图号": "S-01", "箱号": "AT1", "来源通道": ch,
              "型号": "ATSE-160/100b-4P/PC级", "级别": "PC级", "Ie_A": "100", "极数": "4P",
              "出处": f"{ch}-示例行"} for ch in THREE_SOURCES]
    extra = [{"图号": "S-01", "电箱编号": "AT1", "回路编号": "进线", "预期短路电流Ikp_kA": "20"}]
    write_fixture(d, circuits, calc, params, three, extra)


def injection_test() -> int:
    """多组注入（含壳架—额定电流匹配）+ 基线误报 0。返回 0 通过，1 失败。"""
    checks = []

    with tempfile.TemporaryDirectory(prefix="atse_test_") as td:
        root = Path(td)
        # 基线
        d = root / "base"
        d.mkdir()
        _base(d)
        cov = run(d / "circuits.csv", d / "out", d / "extra.csv", d / "calc.csv",
                  d / "params.csv", d / "three.csv")
        recs = load_csv(d / "out/ATSE-逐箱逐回路检查记录.csv")
        base_fail = sum(1 for r in recs if r["判定"] == "FAIL")
        base_at06 = next(r for r in recs if r["规则编号"] == "AT06")
        checks.append(("基线误报0（含AT06壳架160/100b通过）",
                       base_fail == 0 and cov["双电源箱总数"] == 1 and base_at06["判定"] == "PASS"
                       and base_at06["ATSE壳架_A"] == "160" and base_at06["ATSE_Ie_A"] == "100",
                       f"FAIL={base_fail}, 箱数={cov['双电源箱总数']}, AT06={base_at06['判定']}"))

        # 例1 Ie 不足：Ic=80 → 1.25×80=100，但把 Ic 改 81 → 101.25>100
        d1 = root / "c1"
        d1.mkdir()
        _base(d1)
        calc = load_csv(d1 / "calc.csv")
        calc[0]["Ic_A"] = "81"
        write_csv(d1 / "calc.csv", list(calc[0]), calc)
        run(d1 / "circuits.csv", d1 / "out", d1 / "extra.csv", d1 / "calc.csv",
            d1 / "params.csv", d1 / "three.csv")
        r1 = next(r for r in load_csv(d1 / "out/ATSE-逐箱逐回路检查记录.csv") if r["规则编号"] == "AT01")
        checks.append(("例1 Ie不足判FAIL", r1["判定"] == "FAIL" and r1["1.25×Ic_A"] == "101.25",
                       f"判定={r1['判定']}, 1.25Ic={r1['1.25×Ic_A']}"))

        # 例2 缺 Ic
        d2 = root / "c2"
        d2.mkdir()
        _base(d2)
        (d2 / "calc.csv").unlink()
        run(d2 / "circuits.csv", d2 / "out", d2 / "extra.csv", d2 / "calc.csv",
            d2 / "params.csv", d2 / "three.csv")
        r2 = next(r for r in load_csv(d2 / "out/ATSE-逐箱逐回路检查记录.csv") if r["规则编号"] == "AT01")
        checks.append(("例2 缺Ic判BLOCKED", r2["判定"] == "BLOCKED" and "Ic" in r2["缺项说明"],
                       f"判定={r2['判定']}, 缺项={r2['缺项说明']}"))

        # 例3 CB 级误套公式 → AT01 N/A；CB 消防负荷保护三项齐全 → AT03 PASS
        d3 = root / "c3"
        d3.mkdir()
        _base(d3)
        circuits = load_csv(d3 / "circuits.csv")
        circuits[0]["开关"] = "ATSE-100A-4P/CB级"
        circuits[0]["电箱名称"] = "消防双电源切换箱"
        write_csv(d3 / "circuits.csv", list(circuits[0]), circuits)
        params = load_csv(d3 / "params.csv")
        params[0].update({"级别": "CB级", "短路保护": "有", "过负荷保护动作": "仅报警",
                          "上下级配合": "已配合", "上级保护电器": "MCCB-250A"})
        write_csv(d3 / "params.csv", list(params[0]), params)
        three = load_csv(d3 / "three.csv")
        for r in three:
            r["型号"] = "ATSE-100A-4P/CB级"
            r["级别"] = "CB级"
        write_csv(d3 / "three.csv", list(three[0]), three)
        calc = load_csv(d3 / "calc.csv")
        calc[0]["Ic_A"] = "200"  # 即使 Ic 远大于 1.25 反算也不得套公式
        write_csv(d3 / "calc.csv", list(calc[0]), calc)
        run(d3 / "circuits.csv", d3 / "out", d3 / "extra.csv", d3 / "calc.csv",
            d3 / "params.csv", d3 / "three.csv")
        recs3 = load_csv(d3 / "out/ATSE-逐箱逐回路检查记录.csv")
        a1 = next(r for r in recs3 if r["规则编号"] == "AT01")
        a3 = next(r for r in recs3 if r["规则编号"] == "AT03")
        checks.append(("例3 CB级不套1.25公式", a1["判定"] == "N/A" and a3["判定"] == "PASS",
                       f"AT01={a1['判定']}, AT03={a3['判定']}"))

        # 例4 三处型号不一致
        d4 = root / "c4"
        d4.mkdir()
        _base(d4)
        three = load_csv(d4 / "three.csv")
        three[1]["型号"] = "ATSE-80A-4P/PC级"
        three[1]["出处"] = "设备选型表-第12行（不一致注入）"
        write_csv(d4 / "three.csv", list(three[0]), three)
        run(d4 / "circuits.csv", d4 / "out", d4 / "extra.csv", d4 / "calc.csv",
            d4 / "params.csv", d4 / "three.csv")
        r4 = next(r for r in load_csv(d4 / "out/ATSE-逐箱逐回路检查记录.csv") if r["规则编号"] == "AT04")
        checks.append(("例4 三处型号不一致判FAIL带出处",
                       r4["判定"] == "FAIL" and "型号不一致" in r4["缺项说明"]
                       and r4["三处出处"].count("系统图:") == 1
                       and r4["三处出处"].count("设备选型表:") == 1
                       and r4["三处出处"].count("设计说明:") == 1,
                       f"判定={r4['判定']}, 出处={r4['三处出处']}"))

        def mkcase(tag: str) -> tuple[Path, list[dict]]:
            dd = root / tag
            dd.mkdir()
            _base(dd)
            return dd, load_csv(dd / "circuits.csv")

        def go(dd: Path) -> list[dict]:
            run(dd / "circuits.csv", dd / "out", dd / "extra.csv", dd / "calc.csv",
                dd / "params.csv", dd / "three.csv")
            return load_csv(dd / "out/ATSE-逐箱逐回路检查记录.csv")

        # 例5 单相 Ic 推导（完整键查相别）：Pn=20kW/Kd=0.9/cosφ=0.9，单相 220V → Ic=90.91A，1.25Ic=113.64>Ie=100 判 FAIL
        d5, c5 = mkcase("c5_single_phase")
        c5[0]["相别"] = "L1"
        write_csv(d5 / "circuits.csv", list(c5[0]), c5)
        calc = load_csv(d5 / "calc.csv")
        calc[0].update({"Ic_A": "", "Pn_kW": "20", "Kd": "0.9", "cosφ": "0.9"})
        write_csv(d5 / "calc.csv", list(calc[0]), calc)
        r5 = next(r for r in go(d5) if r["规则编号"] == "AT01")
        checks.append(("例5 单相Ic推导（不默认三相假PASS）",
                       r5["判定"] == "FAIL" and r5["Ic_A"] == "90.91" and r5["1.25×Ic_A"] == "113.64",
                       f"判定={r5['判定']}, Ic={r5['Ic_A']}, 1.25Ic={r5['1.25×Ic_A']}"))
        # 例5b 缺相别不得默认三相
        d5b, c5b = mkcase("c5b_no_phase")
        c5b[0]["相别"] = ""
        write_csv(d5b / "circuits.csv", list(c5b[0]), c5b)
        calc = load_csv(d5b / "calc.csv")
        calc[0].update({"Ic_A": "", "Pn_kW": "20", "Kd": "0.9", "cosφ": "0.9"})
        write_csv(d5b / "calc.csv", list(calc[0]), calc)
        r5b = next(r for r in go(d5b) if r["规则编号"] == "AT01")
        checks.append(("例5b 缺相别不默认三相",
                       r5b["判定"] == "BLOCKED" and "相别" in r5b["Ic来源"],
                       f"判定={r5b['判定']}, Ic来源={r5b['Ic来源']}"))

        # 例6 AT02 短路接通峰值口径：Icm<Ikp 判 FAIL；仅 Icw（有效值）不直比峰值，判 BLOCKED
        d6, _ = mkcase("c6_at02_fail")
        params = load_csv(d6 / "params.csv")
        params[0]["短路接通能力Icm_kA"] = "10"
        write_csv(d6 / "params.csv", list(params[0]), params)
        r6 = next(r for r in go(d6) if r["规则编号"] == "AT02")
        checks.append(("例6 AT02 Icm<Ikp判FAIL", r6["判定"] == "FAIL" and "Icm" in r6["缺项说明"],
                       f"判定={r6['判定']}, 缺项={r6['缺项说明']}"))
        d6b, _ = mkcase("c6b_at02_icw_only")
        params = load_csv(d6b / "params.csv")
        params[0]["短路接通能力Icm_kA"] = ""
        write_csv(d6b / "params.csv", list(params[0]), params)
        r6b = next(r for r in go(d6b) if r["规则编号"] == "AT02")
        checks.append(("例6b 仅Icw有效值不直比峰值", r6b["判定"] == "BLOCKED" and "Icm" in r6b["缺项说明"],
                       f"判定={r6b['判定']}, 缺项={r6b['缺项说明']}"))

        # 例7 CB 消防负荷缺配置 → AT03 BLOCKED（不是 FAIL/N/A）
        d7, c7 = mkcase("c7_at03_missing")
        c7[0]["开关"] = "ATSE-100A-4P/CB级"; c7[0]["电箱名称"] = "消防双电源切换箱"
        write_csv(d7 / "circuits.csv", list(c7[0]), c7)
        params = load_csv(d7 / "params.csv")
        params[0]["级别"] = "CB级"
        write_csv(d7 / "params.csv", list(params[0]), params)
        three = load_csv(d7 / "three.csv")
        for r in three:
            r["级别"] = "CB级"
        write_csv(d7 / "three.csv", list(three[0]), three)
        r7 = next(r for r in go(d7) if r["规则编号"] == "AT03")
        checks.append(("例7 AT03缺保护配置判BLOCKED", r7["判定"] == "BLOCKED" and "缺：" in r7["缺项说明"],
                       f"判定={r7['判定']}, 缺项={r7['缺项说明'][:60]}"))

        # 例8 AT04 缺设计说明来源 → BLOCKED
        d8, _ = mkcase("c8_at04_missing")
        three = [r for r in load_csv(d8 / "three.csv") if r["来源通道"] != "设计说明"]
        write_csv(d8 / "three.csv", list(three[0]) if three else
                  ["图号", "箱号", "来源通道", "型号", "级别", "Ie_A", "极数", "出处"], three)
        r8 = next(r for r in go(d8) if r["规则编号"] == "AT04")
        checks.append(("例8 AT04缺源判BLOCKED", r8["判定"] == "BLOCKED" and "设计说明" in r8["缺项说明"],
                       f"判定={r8['判定']}, 缺项={r8['缺项说明']}"))

        # 例9 未识别 ATSE（AT05 BLOCKED）与级别未知（AT01/02/03 不记 N/A）
        d9, c9 = mkcase("c9_unknown_level")
        c9[0]["开关"] = "ATSE-100A-4P"
        write_csv(d9 / "circuits.csv", list(c9[0]), c9)
        params = load_csv(d9 / "params.csv")
        params[0]["级别"] = ""
        write_csv(d9 / "params.csv", list(params[0]), params)
        three = load_csv(d9 / "three.csv")
        for r in three:
            r["级别"] = ""
        write_csv(d9 / "three.csv", list(three[0]), three)
        r9 = {r["规则编号"]: r["判定"] for r in go(d9)}
        checks.append(("例9 级别未知不得记N/A",
                       all(r9.get(k) == "BLOCKED" for k in ("AT01", "AT02", "AT03")),
                       f"AT01/02/03={r9.get('AT01')}/{r9.get('AT02')}/{r9.get('AT03')}"))
        d9b, c9b = mkcase("c9b_unrecognized")
        c9b[0]["开关"] = "MCB-100A/4P"
        write_csv(d9b / "circuits.csv", list(c9b[0]), c9b)
        params = load_csv(d9b / "params.csv")
        params[0].update({"型号": "", "级别": "", "Ie_A": "", "极数": ""})
        write_csv(d9b / "params.csv", list(params[0]), params)
        r9b = next(r for r in go(d9b) if r["规则编号"] == "AT05")
        checks.append(("例9b 未识别ATSE判BLOCKED", r9b["判定"] == "BLOCKED" and "未识别 ATSE" in r9b["缺项说明"],
                       f"判定={r9b['判定']}, 缺项={r9b['缺项说明'][:40]}"))

        # 例10 FAIL 问题编号连续（不跳号）
        d10, _ = mkcase("c10_numbering")
        calc = load_csv(d10 / "calc.csv"); calc[0]["Ic_A"] = "81"
        write_csv(d10 / "calc.csv", list(calc[0]), calc)
        params = load_csv(d10 / "params.csv"); params[0]["短路接通能力Icm_kA"] = "10"
        write_csv(d10 / "params.csv", list(params[0]), params)
        run(d10 / "circuits.csv", d10 / "out", d10 / "extra.csv", d10 / "calc.csv",
            d10 / "params.csv", d10 / "three.csv")
        probs = build_problems(load_csv(d10 / "out/ATSE-逐箱逐回路检查记录.csv"))
        checks.append(("例10 FAIL问题编号连续",
                       len(probs) == 2 and [p["问题编号"] for p in probs] == ["AT-001", "AT-002"],
                       f"编号={[p['问题编号'] for p in probs]}"))

        # 例11 壳架/额定电流成对写法：ATSE-100/63A 取 Ie=63 而非壳架100（Ic=60→1.25Ic=75>63 判 FAIL）
        d11, c11 = mkcase("c11_frame_pair")
        c11[0]["开关"] = "ATSE-100/63A-4P/PC级"
        write_csv(d11 / "circuits.csv", list(c11[0]), c11)
        params = load_csv(d11 / "params.csv")
        params[0].update({"型号": "ATSE-100/63A-4P/PC级", "壳架_A": "100", "Ie_A": "63"})
        write_csv(d11 / "params.csv", list(params[0]), params)
        three = load_csv(d11 / "three.csv")
        for r in three:
            r["型号"] = "ATSE-100/63A-4P/PC级"; r["Ie_A"] = "63"
        write_csv(d11 / "three.csv", list(three[0]), three)
        r11 = {r["规则编号"]: r for r in go(d11)}
        checks.append(("例11 壳架100/63成对写法不把壳架当Ie",
                       r11["AT01"]["判定"] == "FAIL" and r11["AT01"]["ATSE_Ie_A"] == "63"
                       and r11["AT06"]["判定"] == "PASS",
                       f"AT01={r11['AT01']['判定']}(Ie={r11['AT01']['ATSE_Ie_A']}), AT06={r11['AT06']['判定']}"))

        # 例12 明确标壳架100 配 Ie=100 → AT06 FAIL（壳架100仅16~63）
        d12, c12 = mkcase("c12_frame_mismatch")
        c12[0]["开关"] = "ATSE-100/100A-4P/PC级"
        write_csv(d12 / "circuits.csv", list(c12[0]), c12)
        params = load_csv(d12 / "params.csv")
        params[0].update({"型号": "ATSE-100/100A-4P/PC级", "壳架_A": "100", "Ie_A": "100"})
        write_csv(d12 / "params.csv", list(params[0]), params)
        r12 = next(r for r in go(d12) if r["规则编号"] == "AT06")
        checks.append(("例12 明确壳架100配Ie100判FAIL",
                       r12["判定"] == "FAIL" and "16/20/25/32/40/50/63" in r12["缺项说明"],
                       f"判定={r12['判定']}, 缺项={r12['缺项说明'][:80]}"))

        # 例13 壳架250 配 Ie=160 判 FAIL；配 Ie=200 判 PASS
        d13, c13 = mkcase("c13_frame250_bad")
        c13[0]["开关"] = "ATSE-250/160A-4P/PC级"
        write_csv(d13 / "circuits.csv", list(c13[0]), c13)
        params = load_csv(d13 / "params.csv")
        params[0].update({"型号": "ATSE-250/160A-4P/PC级", "壳架_A": "250", "Ie_A": "160"})
        write_csv(d13 / "params.csv", list(params[0]), params)
        r13 = next(r for r in go(d13) if r["规则编号"] == "AT06")
        d13b, c13b = mkcase("c13b_frame250_ok")
        c13b[0]["开关"] = "ATSE-250/200A-4P/PC级"
        write_csv(d13b / "circuits.csv", list(c13b[0]), c13b)
        params = load_csv(d13b / "params.csv")
        params[0].update({"型号": "ATSE-250/200A-4P/PC级", "壳架_A": "250", "Ie_A": "200"})
        write_csv(d13b / "params.csv", list(params[0]), params)
        r13b = next(r for r in go(d13b) if r["规则编号"] == "AT06")
        checks.append(("例13 壳架250电流档位校验",
                       r13["判定"] == "FAIL" and "200/250" in r13["缺项说明"]
                       and r13b["判定"] == "PASS",
                       f"160A={r13['判定']}, 200A={r13b['判定']}"))

        # 例14 图未标壳架 → 型号单数字默认为 Ie（使用者2026-12-25核定），AT01/AT06 均 PASS
        d14, c14 = mkcase("c14_no_frame_default_ie")
        c14[0]["开关"] = "ATSE-100A-4P/PC级"
        write_csv(d14 / "circuits.csv", list(c14[0]), c14)
        params = load_csv(d14 / "params.csv")
        params[0].update({"型号": "ATSE-100A-4P/PC级", "壳架_A": "", "Ie_A": ""})
        write_csv(d14 / "params.csv", list(params[0]), params)
        r14 = {r["规则编号"]: r for r in go(d14)}
        checks.append(("例14 未标壳架单数字默认Ie",
                       r14["AT01"]["判定"] == "PASS" and r14["AT01"]["ATSE_Ie_A"] == "100"
                       and r14["AT06"]["判定"] == "PASS" and "对应壳架 160" in r14["AT06"]["备注"],
                       f"AT01={r14['AT01']['判定']}(Ie={r14['AT01']['ATSE_Ie_A']}), AT06={r14['AT06']['判定']}"))

        # 例15 未标壳架但 Ie 不在核定表任一档 → AT06 FAIL
        d15, c15 = mkcase("c15_no_frame_ie_out_of_table")
        c15[0]["开关"] = "ATSE-75A-4P/PC级"
        write_csv(d15 / "circuits.csv", list(c15[0]), c15)
        params = load_csv(d15 / "params.csv")
        params[0].update({"型号": "ATSE-75A-4P/PC级", "壳架_A": "", "Ie_A": ""})
        write_csv(d15 / "params.csv", list(params[0]), params)
        r15 = next(r for r in go(d15) if r["规则编号"] == "AT06")
        checks.append(("例15 未标壳架但Ie不在全表判FAIL",
                       r15["判定"] == "FAIL" and "不在核定壳架—额定电流对照表任一档" in r15["缺项说明"],
                       f"判定={r15['判定']}, 缺项={r15['缺项说明']}"))

    ok = all(c[1] for c in checks)
    for name, passed, info in checks:
        print(f"[{'PASS' if passed else 'FAIL'}] {name} :: {info}")
    print("ATSE 注入测试：", "全部通过" if ok else "存在失败")
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="配电箱深度审查 · ATSE 选型检查（AT01~AT05）")
    ap.add_argument("--circuits", help="26列电箱回路清单 CSV（主输入）")
    ap.add_argument("--extra", help="补充参数 CSV（含预期短路电流Ikp_kA等）")
    ap.add_argument("--calc", help="回路计算电流来源 CSV（Ic_A 或 Pn/Kd/cosφ + 来源通道）")
    ap.add_argument("--params", help="ATSE 参数 CSV（型号/级别/Ie/极数/耐受/保护/配合）")
    ap.add_argument("--three-source", help="系统图/设备选型表/设计说明三处出处 CSV")
    ap.add_argument("--out-dir", help="输出目录")
    ap.add_argument("--self-test", "--injection-test", action="store_true", help="注入测试（含壳架—额定电流匹配）+ 基线误报0")
    a = ap.parse_args(argv)
    if a.self_test:
        return injection_test()
    if not a.circuits or not a.out_dir:
        ap.error("--circuits 与 --out-dir 为必填（或使用 --self-test）")
    cov = run(Path(a.circuits), Path(a.out_dir), Path(a.extra) if a.extra else None,
              Path(a.calc) if a.calc else None, Path(a.params) if a.params else None,
              Path(a.three_source) if a.three_source else None)
    print(json.dumps(cov, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
