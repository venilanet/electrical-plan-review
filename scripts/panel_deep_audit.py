#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""配电箱系统深度审查引擎（3c-4）。

以 3c-2 已核实的 26 列回路清单为主输入，可选接入补充参数与跨图纸关联表，
独立复算负荷/电流/载流量/电压损失/N-PE 截面/短路分断，生成 12 字段问题记录、
逐行计算明细、跨图纸关联结果、汇总 JSON 与人读报告。

硬纪律（与 references/配电箱深度审查/00-模块总览.md 一致）：
- 不编造图纸参数；缺敷设/温度/长度/Kd/Ikp 一律「资料不足」，不假设、不判错。
- 不编造规范条号；依据只写主库真实标准号 +「条文号待核原书」。
- 清单每行都在计算明细中留一行；备用/预留行标 N/A，不删行。
- 需核实=是的候选行不出确定错误，只出疑似问题/资料不足。
- 不改动 3c-2 清单与 check_panel_circuits.py 的判定列。
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

CIRCUIT_COLS = [
    "图号", "图框", "电箱编号", "电箱名称", "回路编号", "回路用途", "相别",
    "开关", "整定In_A", "极数", "线缆规格", "线缆截面_mm2", "敷设方式",
    "负荷Pe_kW", "计算电流Ib_A", "修正后载流量Iz_A", "上级开关In_A",
    "电能表额定最大电流_A", "是否消防回路", "过负荷保护动作", "RCD_mA",
    "判定", "判定说明", "关联意见", "证据说明", "需核实",
]

EXTRA_COLS = [
    "图号", "电箱编号", "回路编号", "需要系数Kd", "同时系数Kt", "功率因数cosφ",
    "线路长度_m", "环境温度_C", "敷设修正系数", "成组修正系数",
    "电缆基准载流量Iz0_A", "载流量依据", "预期短路电流Ikp_kA", "开关分断能力Icu_kA",
    "上级脱扣曲线", "本级脱扣曲线", "N线截面_mm2", "PE线截面_mm2",
    "电压损失系数C", "电压损失允许值_pct", "接地系统形式", "SPD配置",
    "箱体尺寸_mm", "元器件数量", "防护等级IP", "安装高度_m", "检修空间", "备注",
]

CROSS_COLS = [
    "关联编号", "关联图纸A", "关联图纸B", "关联对象类型", "电箱编号", "回路编号",
    "字段", "来源A值", "来源B值", "是否一致", "差异说明", "证据位置", "需核实",
]

PROBLEM_COLS = [
    "问题编号", "问题等级", "图纸名称及编号", "配电箱编号", "回路编号",
    "原设计参数", "复核计算结果", "问题描述", "规范依据", "整改建议",
    "证据位置", "可信程度", "判断状态", "规则编号", "计算明细行号",
]

CALC_COLS = [
    "问题编号", "图号", "电箱编号", "回路编号", "计算项", "公式",
    "参数与单位", "计算条件", "假设条件", "复算结果", "图面值", "偏差",
    "判定", "判断状态", "规范依据", "可信程度",
]

BASIS = {
    "电气通规": "GB 55024-2022（条文号待核原书）",
    "防火通规": "GB 55037-2022（条文号待核原书）",
    "消防通规": "GB 55036-2022（条文号待核原书）",
    "低压配电": "GB 50054-2011（条文号待核原书）",
    "供配电": "GB 50052-2009（条文号待核原书）",
    "民建电气": "GB 51348-2019（条文号待核原书）",
    "照明": "GB/T 50034-2024（条文号待核原书）",
    "电缆": "GB 50217-2018（条文号待核原书）",
    "布线": "GB/T 16895.6-2017（条文号待核原书）",
    "接地": "GB/T 16895.3-2017（条文号待核原书）",
    "过流": "GB/T 16895.5-2012（条文号待核原书）",
    "防雷": "GB 50057-2010（条文号待核原书）",
}

# X 规则 → 等级（X01~X12 见 references/配电箱深度审查/03-跨图纸关联.md）
X_LEVEL = {"X04": "B", "X05": "B", "X06": "B", "X07": "B", "X08": "B", "X11": "B"}
LEVEL_ORDER = {"A": 0, "B": 1, "C": 2, "D": 3}
STATE_ORDER = {"确定错误": 0, "疑似问题": 1, "资料不足": 2}

# 本工具识别舍入的工程容差（非规范条文）
ROUND_TOL_REL = 0.02
ROUND_TOL_ABS = 0.5


def num(s) -> float | None:
    if s is None:
        return None
    s = str(s).strip().replace("A", "").replace("a", "").replace("V", "").replace("kW", "")
    if not s or s in ("—", "-", "无", "不适用"):
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    return float(m.group(0)) if m else None


def fmt(x: float | None, suffix: str = "") -> str:
    return "资料不足" if x is None else f"{x:.2f}{suffix}".rstrip("0").rstrip(".") + suffix


def key_of(r: dict) -> tuple[str, str, str]:
    return ((r.get("图号") or "").strip(),
            (r.get("电箱编号") or "").strip(),
            (r.get("回路编号") or "").strip())


def extra_key(r: dict) -> tuple[str, str, str]:
    return ((r.get("图号") or "").strip(),
            (r.get("电箱编号") or "").strip(),
            (r.get("回路编号") or "").strip())


def is_spare(r: dict) -> bool:
    yn = (r.get("回路用途") or "")
    return ("备用" in yn) or ("进线候选" in yn)


def source_ref(r: dict) -> str:
    """证据位置：图号 + 图框 + 原始证据说明（坐标/文字），不编造。"""
    parts = [f"图号{(r.get('图号') or '').strip()}"]
    if (r.get("图框") or "").strip():
        parts.append(f"图框{(r.get('图框') or '').strip()}")
    ev = (r.get("证据说明") or "").strip()
    if ev:
        parts.append(ev[:120])
    return " ".join(parts)


def confidence(r: dict, calc_complete: bool = True) -> str:
    if (r.get("需核实") or "").strip() != "否":
        return "低"
    return "高" if calc_complete else "中"


class Auditor:
    def __init__(self):
        self.problems: list[dict] = []
        self.calcs: list[dict] = []
        self.cross_results: list[dict] = []
        self.n_problem = 0
        self.n_calc = 0
        self.missing: list[dict] = []

    def calc(self, r: dict, item: str, formula: str, params: str, cond: str,
             result: str, drawing: str, diff: str, judge: str, state: str,
             basis: str, conf: str, assumption: str = "无", pid: str = "无") -> int:
        self.n_calc += 1
        self.calcs.append({
            "问题编号": pid, "图号": r.get("图号", ""), "电箱编号": r.get("电箱编号", ""),
            "回路编号": r.get("回路编号", ""), "计算项": item, "公式": formula,
            "参数与单位": params, "计算条件": cond, "假设条件": assumption,
            "复算结果": result, "图面值": drawing, "偏差": diff, "判定": judge,
            "判断状态": state, "规范依据": basis, "可信程度": conf,
        })
        return self.n_calc

    def add_problem(self, r: dict, level: str, state: str, rule: str,
                    desc: str, orig: str, recomputed: str, basis: str,
                    advice: str, conf: str, calc_line: int = 0) -> dict:
        self.n_problem += 1
        p = {
            "问题编号": f"PD-{self.n_problem:04d}",
            "问题等级": level,
            "图纸名称及编号": f"{(r.get('图号') or '').strip()} 配电箱系统图",
            "配电箱编号": (r.get("电箱编号") or "").strip(),
            "回路编号": (r.get("回路编号") or "").strip() or "进线",
            "原设计参数": orig or "未标注",
            "复核计算结果": recomputed or "不适用",
            "问题描述": desc,
            "规范依据": basis,
            "整改建议": advice,
            "证据位置": source_ref(r),
            "可信程度": conf,
            "判断状态": state,
            "规则编号": rule,
            "计算明细行号": str(calc_line) if calc_line else "不适用",
        }
        self.problems.append(p)
        if state == "资料不足":
            self.missing.append({
                "图号": p["图纸名称及编号"], "电箱编号": p["配电箱编号"],
                "回路编号": p["回路编号"], "缺什么": advice,
                "影响校核": rule, "证据位置": p["证据位置"],
            })
        return p

    def state_for(self, r: dict) -> str:
        """候选行未核实 → 疑似问题；已核实 → 确定错误。"""
        return "疑似问题" if (r.get("需核实") or "").strip() != "否" else "确定错误"

    def sort_problems(self) -> None:
        self.problems.sort(key=lambda p: (
            LEVEL_ORDER.get(p["问题等级"], 9),
            STATE_ORDER.get(p["判断状态"], 9),
            p["图纸名称及编号"], p["配电箱编号"], p["回路编号"], p["规则编号"],
        ))
        for i, p in enumerate(self.problems, 1):
            p["问题编号"] = f"PD-{i:04d}"

    def calc_with_link(self, r: dict, *args, **kwargs) -> int:
        line = self.calc(r, *args, **kwargs)
        self.calcs[-1]["_line"] = line
        return line


def parse_cable(cable: str) -> tuple[int | None, float | None]:
    """解析线缆规格芯数与截面，如 ZC-YJV-5×4 / BV-3×2.5 / WDZN-YJY-4x16。"""
    s = (cable or "").replace("×", "x").replace("X", "x")
    m = re.search(r"(\d+)\s*x\s*(\d+(?:\.\d+)?)", s)
    if not m:
        return None, None
    return int(m.group(1)), float(m.group(2))


def load_csv(path: Path, cols: list[str] | None = None) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fp:
        rows = list(csv.DictReader(fp))
    if cols:
        miss = [c for c in cols if c not in (rows[0] if rows else {})]
        if miss:
            raise ValueError(f"{path.name} 缺必需列：{miss}")
    return rows


def evaluate(rows: list[dict], extras: list[dict], crosses: list[dict]) -> Auditor:
    au = Auditor()
    ex_map = {extra_key(e): e for e in extras}

    def emit_calc_and_problem(r, e, level, state, rule, desc, orig, recomputed,
                              basis, advice, conf, item, formula, params, cond,
                              result, drawing, diff, judge, assumption="无") -> None:
        line = au.calc_with_link(r, item, formula, params, cond, result, drawing,
                                 diff, judge, state, basis, conf, assumption)
        au.add_problem(r, level, state, rule, desc, orig, recomputed,
                       basis, advice, conf, line)

    # ---- 逐行全量处理（不遗漏任何回路） ----
    for r in rows:
        k = key_of(r)
        e = ex_map.get(k, {})
        conf = confidence(r)

        if is_spare(r):
            au.calc_with_link(r, "备用/预留回路", "N/A", "回路用途=" + (r.get("回路用途") or ""),
                              "3c-2 R01 口径：保留行不参与出线校核", "N/A", "N/A", "N/A",
                              "N/A", "N/A", "不适用", conf)
            continue

        pe = num(r.get("负荷Pe_kW", ""))
        ib_draw = num(r.get("计算电流Ib_A", ""))
        inn = num(r.get("整定In_A", ""))
        iz_draw = num(r.get("修正后载流量Iz_A", ""))
        kd = num(e.get("需要系数Kd", ""))
        kt = num(e.get("同时系数Kt", ""))
        cosphi = num(e.get("功率因数cosφ", ""))
        phase = (r.get("相别") or "").strip().upper()
        is_three = "L1L2L3" in phase or (not phase and "3P" in (r.get("极数") or "").upper())
        u = 380.0 if is_three else 220.0
        cond_u = "三相线电压按380V" if is_three else "单相相电压按220V"
        if not phase:
            cond_u += "；图面未给相别，须核"

        # C02 独立复算 Ib（不引用图面 Ib）
        ib_calc = None
        if pe is not None and cosphi is not None and cosphi > 0 and (kd is not None or kt is not None):
            coeff = kd if kd is not None else kt
            pc = pe * coeff
            sc = pc / cosphi
            ib_calc = sc * 1000.0 / (math.sqrt(3) * u) if is_three else sc * 1000.0 / u
            rel = abs(ib_calc - ib_draw) / ib_draw if ib_draw and ib_draw > 0 else None
            diff_s = (f"{ib_calc - ib_draw:+.2f}A（{rel*100:.1f}%）" if rel is not None
                      else "图面未给Ib")
            round_diff = rel is not None and rel <= ROUND_TOL_REL and abs(ib_calc - ib_draw) <= ROUND_TOL_ABS
            judge = "一致" if round_diff else ("计算差异" if rel is not None else "待核")
            c02_formula = ("Ib=Kd×Pe/cosφ×1000/(√3×U)" if is_three
                           else "Ib=Kd×Pe/cosφ×1000/Uph")
            c02_params = f"Pe={pe:g}kW;Kd/Kt={coeff:g};cosφ={cosphi:g};U={u:g}V"
            c02_cond = cond_u + "；参数取自补充参数表，未引用图面计算结果"
            if judge == "计算差异":
                emit_calc_and_problem(
                    r, e, "B", au.state_for(r), "C02",
                    f"独立复算Ib={ib_calc:.2f}A与图面Ib={ib_draw:.2f}A不符（偏差{rel*100:.1f}%），须核负荷计算书",
                    f"Pe={pe:g}kW;图面Ib={ib_draw:g}A",
                    f"复算Ib={ib_calc:.2f}A（Kd/Kt={coeff:g},cosφ={cosphi:g}）",
                    BASIS["低压配电"], "核对该回路负荷参数与计算书，修正计算电流",
                    conf, "C02 计算电流Ib复算", c02_formula, c02_params, c02_cond,
                    f"{ib_calc:.2f}A", fmt(ib_draw, "A"), diff_s, judge)
            else:
                au.calc_with_link(
                    r, "C02 计算电流Ib复算", c02_formula, c02_params, c02_cond,
                    f"{ib_calc:.2f}A", fmt(ib_draw, "A"), diff_s, judge,
                    "确定错误" if judge != "一致" else "确定错误",
                    BASIS["低压配电"], conf)
        else:
            au.calc_with_link(
                r, "C02 计算电流Ib复算",
                "Ib=Kd×Pe/cosφ×1000/(√3×U)" if is_three else "Ib=Kd×Pe/cosφ×1000/Uph",
                f"Pe={fmt(pe,'kW')};Kd={e.get('需要系数Kd') or '缺'};cosφ={e.get('功率因数cosφ') or '缺'}",
                cond_u, "资料不足：缺Kd/Kt或cosφ", fmt(ib_draw, "A"), "N/A",
                "资料不足", "资料不足", BASIS["低压配电"], "低")

        # C05 Ib ≤ In ≤ Iz（用复算 Ib；无复算则标引自图面不得判 PASS）
        ib_use = ib_calc if ib_calc is not None else ib_draw
        ib_src = "独立复算Ib" if ib_calc is not None else "图面Ib（未独立复算）"
        iz0 = num(e.get("电缆基准载流量Iz0_A", ""))
        k_t = num(e.get("敷设修正系数", ""))
        k_g = num(e.get("成组修正系数", ""))
        iz_calc = None
        if iz0 is not None and k_t is not None and k_g is not None:
            iz_calc = iz0 * k_t * k_g
        # 清单「修正后载流量Iz_A」是3c-2已核实值，优先于补充参数复算值
        iz_use = iz_draw if iz_draw is not None else iz_calc
        if ib_use is not None and inn is not None and ib_use > inn:
            lvl = "A" if (r.get("是否消防回路") or "").strip() == "是" else "B"
            emit_calc_and_problem(
                r, e, lvl, au.state_for(r), "C05",
                f"{ib_src}={ib_use:.2f}A > 开关整定In={inn:g}A，保护电器无法承载计算负荷",
                f"In={inn:g}A;图面Ib={fmt(ib_draw,'A')}",
                f"{ib_src}={ib_use:.2f}A", BASIS["低压配电"],
                "复核负荷并重新选择开关整定值（并同步核导线载流量）", conf,
                "C05 Ib≤In", "Ib≤In", f"Ib={ib_use:.2f}A;In={inn:g}A",
                cond_u + f"；Ib来源={ib_src}", f"Ib={ib_use:.2f}A>In={inn:g}A",
                fmt(ib_draw, "A"), f"+{ib_use - inn:.2f}A", "FAIL", "FAIL")
        elif ib_use is not None and inn is not None:
            au.calc_with_link(r, "C05 Ib≤In", "Ib≤In",
                              f"Ib={ib_use:.2f}A;In={inn:g}A", cond_u + f"；Ib来源={ib_src}",
                              "满足", fmt(ib_draw, "A"), "N/A", "PASS", "确定错误", BASIS["低压配电"], conf)

        if inn is not None and iz_use is not None and inn > iz_use:
            emit_calc_and_problem(
                r, e, "A", au.state_for(r), "C05",
                f"开关整定In={inn:g}A > 修正后载流量Iz={iz_use:.2f}A，导线可能过热，存在安全隐患",
                f"In={inn:g}A;图面Iz={fmt(iz_draw,'A')};Iz0={e.get('电缆基准载流量Iz0_A') or '未给'}",
                f"Iz={iz_use:.2f}A" + (f"（Iz0={iz0:g}×kt={k_t:g}×kg={k_g:g}）" if iz_calc else "（引已核原表）"),
                BASIS["电气通规"] + "；" + BASIS["低压配电"],
                "增大导线截面或降低开关整定，并复核敷设与成组修正条件", conf,
                "C05 In≤Iz", "In≤Iz≤In校验", f"In={inn:g}A;Iz={iz_use:.2f}A",
                "载流量基准与修正系数须核原表", f"In>Inz 差{inn - iz_use:.2f}A",
                fmt(iz_draw, "A"), f"+{inn - iz_use:.2f}A", "FAIL", "FAIL")
        elif inn is not None and iz_use is None:
            au.calc_with_link(r, "C05 In≤Iz", "In≤Iz",
                              f"In={inn:g}A;Iz=缺", "须核原表并计入环境/成组/敷设修正",
                              "资料不足：缺修正后载流量Iz", fmt(iz_draw, "A"), "N/A",
                              "资料不足", "资料不足", BASIS["布线"], "低")

        # C06 载流量修正留痕与交叉核对
        if iz_calc is not None and iz_draw is not None:
            rel_iz = abs(iz_calc - iz_draw) / iz_draw if iz_draw > 0 else 1
            if rel_iz > 0.10:
                emit_calc_and_problem(
                    r, e, "C", "疑似问题", "C06",
                    f"载流量修正复算Iz={iz_calc:.2f}A与清单已核Iz={iz_draw:.2f}A偏差{rel_iz*100:.1f}%，须核原表与修正条件",
                    f"清单Iz={iz_draw:g}A;Iz0={iz0:g}A;kt={k_t:g};kg={k_g:g}",
                    f"复算Iz={iz_calc:.2f}A", BASIS["布线"],
                    "核对载流量原表、环境温度与成组修正系数", "中",
                    "C06 载流量修正", "Iz=Iz0×kt×kg",
                    f"Iz0={iz0:g}A;kt={k_t:g};kg={k_g:g}", "系数与基准值须核原表",
                    f"{iz_calc:.2f}A", fmt(iz_draw, "A"), f"{iz_calc-iz_draw:+.2f}A", "计算差异")
            else:
                au.calc_with_link(r, "C06 载流量修正", "Iz=Iz0×kt×kg",
                                  f"Iz0={iz0:g}A;kt={k_t:g};kg={k_g:g}", "系数与基准值须核原表",
                                  f"{iz_calc:.2f}A", fmt(iz_draw, "A"), "N/A", "PASS",
                                  "确定错误", BASIS["布线"], conf)
        elif iz0 is not None and (k_t is None or k_g is None):
            au.calc_with_link(r, "C06 载流量修正", "Iz=Iz0×kt×kg",
                              f"Iz0={iz0:g}A;kt={e.get('敷设修正系数') or '缺'};kg={e.get('成组修正系数') or '缺'}",
                              "系数与基准值须核原表；不得内置经验值",
                              "资料不足：缺环境/敷设或成组修正系数", "N/A", "N/A",
                              "资料不足", "资料不足", BASIS["布线"], "低")

        # C07 I2≤1.45Iz
        if iz_use is not None:
            au.calc_with_link(r, "C07 I2≤1.45Iz", "I2≤1.45×Iz",
                              f"Iz={iz_use:.2f}A;I2=缺（脱扣曲线未给）",
                              "须按断路器脱扣特性曲线确定I2",
                              f"资料不足：缺I2（1.45Iz={1.45*iz_use:.2f}A）", "N/A", "N/A",
                              "资料不足", "资料不足", BASIS["过流"], "低")

        # C08 电压损失 ΔU%
        length = num(e.get("线路长度_m", ""))
        c_val = num(e.get("电压损失系数C", ""))
        s_mm = num(r.get("线缆截面_mm2", "")) or parse_cable(r.get("线缆规格", ""))[1]
        p_calc = (pe * (kd if kd is not None else kt)) if (pe is not None and (kd is not None or kt is not None)) else None
        if length is not None:
            if c_val is not None and s_mm and s_mm > 0 and p_calc is not None:
                du = p_calc * length / (c_val * s_mm)
                allow = num(e.get("电压损失允许值_pct", ""))
                judge = "待核允许值" if allow is None else ("PASS" if du <= allow else "FAIL")
                c08_params = f"P={p_calc:.2f}kW;L={length:g}m;C={c_val:g};S={s_mm:g}mm²"
                c08_cond = cond_u + "；C值须核现行设计手册/原表"
                if allow is not None and du > allow:
                    emit_calc_and_problem(
                        r, e, "B", au.state_for(r), "C08",
                        f"电压损失复算{du:.2f}%超过允许值{allow:g}%，长距离回路截面可能偏小",
                        f"S={s_mm:g}mm²;L={length:g}m;允许{allow:g}%", f"ΔU%={du:.2f}%",
                        BASIS["供配电"] + "；" + BASIS["照明"],
                        "增大导线/电缆截面或调整供电点，复算电压损失", conf,
                        "C08 电压损失ΔU%", "ΔU%=P×L/(C×S)", c08_params, c08_cond,
                        f"{du:.2f}%", fmt(allow, "%"), f"{du - allow:+.2f}%", "FAIL")
                else:
                    au.calc_with_link(
                        r, "C08 电压损失ΔU%", "ΔU%=P×L/(C×S)", c08_params, c08_cond,
                        f"{du:.2f}%", fmt(allow, "%"), "N/A", judge,
                        "确定错误" if judge == "PASS" and conf != "低" else "资料不足",
                        BASIS["供配电"], conf)
            else:
                au.calc_with_link(r, "C08 电压损失ΔU%", "ΔU%=P×L/(C×S)",
                                  f"L={length:g}m;P={fmt(p_calc,'kW')};C={e.get('电压损失系数C') or '缺'};S={fmt(s_mm,'mm²')}",
                                  "缺P/C/S任一无法按简化式复算", "资料不足", "N/A", "N/A",
                                  "资料不足", "资料不足", BASIS["供配电"], "低")
        else:
            au.calc_with_link(r, "C08 电压损失ΔU%", "ΔU%=P×L/(C×S)",
                              "线路长度_m=缺", "不得擅自假设供电距离", "资料不足：缺线路长度",
                              "N/A", "N/A", "资料不足", "资料不足", BASIS["供配电"], "低")

        # C08-PE N/PE 截面
        pe_n = num(e.get("N线截面_mm2", ""))
        pe_g = num(e.get("PE线截面_mm2", ""))
        if s_mm and pe_g is not None:
            need = s_mm if s_mm <= 16 else (16.0 if s_mm <= 35 else s_mm / 2.0)
            ok = pe_g >= need
            cond_pe = "PE截面按相线截面分段校核：S≤16→PE≥S；16<S≤35→PE≥16；S>35→PE≥S/2"
            if not ok:
                emit_calc_and_problem(
                    r, e, "A", au.state_for(r), "C08-PE",
                    f"PE线截面{pe_g:g}mm²小于按相线{s_mm:g}mm²核得的最小要求{need:g}mm²，保护接地不可靠",
                    f"相线={s_mm:g}mm²;PE={pe_g:g}mm²", f"PE最小需{need:g}mm²",
                    BASIS["接地"] + "；" + BASIS["电气通规"],
                    "按现行规范增大PE线截面或调整电缆芯线配置", conf,
                    "C08-PE PE截面", "PE≥S/16/S2分段要求",
                    f"S={s_mm:g}mm²;PE={pe_g:g}mm²", cond_pe,
                    f"PE={pe_g:g}<{need:g}mm²", "不适用", "N/A", "FAIL", "FAIL")
            else:
                au.calc_with_link(r, "C08-PE PE截面", "PE≥分段要求",
                                  f"S={s_mm:g}mm²;PE={pe_g:g}mm²", cond_pe, "满足", "N/A", "N/A",
                                  "PASS", "确定错误", BASIS["接地"], conf)
        elif s_mm:
            au.calc_with_link(r, "C08-PE PE截面", "PE≥分段要求",
                              f"S={s_mm:g}mm²;PE=缺", "须核电缆芯数与N/PE配置",
                              "资料不足：缺PE线截面", "N/A", "N/A", "资料不足", "资料不足",
                              BASIS["接地"], "低")

        # D21 短路分断能力
        ikp = num(e.get("预期短路电流Ikp_kA", ""))
        icu = num(e.get("开关分断能力Icu_kA", ""))
        if ikp is not None and icu is not None:
            if icu < ikp:
                emit_calc_and_problem(
                    r, e, "A", au.state_for(r), "D21",
                    f"开关分断能力Icu={icu:g}kA小于安装点预期短路电流Ikp={ikp:g}kA，短路时分断失效",
                    f"Icu={icu:g}kA;Ikp={ikp:g}kA", f"Icu<Ikp（差{ikp-icu:.2f}kA）",
                    BASIS["低压配电"] + "；" + BASIS["电气通规"],
                    "更换满足分断能力要求的开关或提供上下级联配合依据", conf,
                    "D21 短路分断", "Icu≥Ikp", f"Icu={icu:g}kA;Ikp={ikp:g}kA",
                    "预期短路电流与分断能力均取自计算书/产品资料",
                    f"Icu<Ikp 差{ikp-icu:.2f}kA", "N/A", "N/A", "FAIL", "FAIL")
            else:
                au.calc_with_link(r, "D21 短路分断", "Icu≥Ikp",
                                  f"Icu={icu:g}kA;Ikp={ikp:g}kA", "取自计算书/产品资料",
                                  "满足", "N/A", "N/A", "PASS", "确定错误", BASIS["低压配电"], conf)
        elif ikp is not None or icu is not None:
            au.calc_with_link(r, "D21 短路分断", "Icu≥Ikp",
                              f"Ikp={e.get('预期短路电流Ikp_kA') or '缺'};Icu={e.get('开关分断能力Icu_kA') or '缺'}",
                              "不按变压器容量估算Ikp", "资料不足：缺Ikp或Icu", "N/A", "N/A",
                              "资料不足", "资料不足", BASIS["低压配电"], "低")

        # D12 线缆芯数与接地制式
        cores, _ = parse_cable(r.get("线缆规格", ""))
        ground_type = (e.get("接地系统形式") or "").strip().upper()
        if cores and is_three and cores < 4 and (ground_type.startswith("TN") or "PE" in ground_type):
            emit_calc_and_problem(
                r, e, "A", au.state_for(r), "D12",
                f"三相回路线缆仅{cores}芯，与{ground_type}接地系统要求的N/PE导体配置不符",
                f"线缆={r.get('线缆规格')};接地={ground_type}", f"需≥4芯（含N/PE）",
                BASIS["电气通规"] + "；" + BASIS["接地"],
                "核对接地制式并调整线缆芯数（含PE）", conf,
                "D12 线缆芯数", "芯数≥相线+N+PE", f"cores={cores};接地={ground_type}",
                "按三相回路及TN系统核", f"{cores}芯不足", "N/A", "N/A", "FAIL", "FAIL")

        # 资料不足逐回路留痕（按箱汇总到问题记录，明细逐行可见）
        gaps = []
        if ib_calc is None:
            gaps.append("Kd/Kt、cosφ")
        if iz_use is None:
            gaps.append("修正后载流量Iz（原表+修正系数）")
        if length is None:
            gaps.append("线路长度_m")
        if pe_g is None and s_mm:
            gaps.append("PE线截面")
        if gaps:
            au.missing.append({
                "图号": r.get("图号", ""), "电箱编号": r.get("电箱编号", ""),
                "回路编号": r.get("回路编号", ""), "缺什么": "、".join(gaps),
                "影响校核": "C02/C05/C08/C08-PE", "证据位置": source_ref(r),
            })

    # ---- 箱级复核：C01 ΣPe、C09 进线容量 ----
    boxes: dict[tuple[str, str], list[dict]] = {}
    for r in rows:
        boxes.setdefault(((r.get("图号") or "").strip(), (r.get("电箱编号") or "").strip()), []).append(r)
    for (sheet, box), rs in sorted(boxes.items()):
        rep = next((x for x in rs if (x.get("回路用途") or "").strip() == "进线"), rs[0])
        e = ex_map.get(key_of(rep), {})
        sum_pe = sum(num(x.get("负荷Pe_kW", "")) or 0.0 for x in rs if not is_spare(x)
                     and (x.get("回路用途") or "").strip() != "进线")
        pn_m = re.search(r"Pn\s*=\s*(\d+(?:\.\d+)?)", rep.get("电箱名称") or "")
        pn = float(pn_m.group(1)) if pn_m else None
        if pn is not None and sum_pe > pn + 0.01:
            emit_calc_and_problem(
                rep, e, "B", au.state_for(rep), "C01",
                f"电箱{box}出线设备容量合计{sum_pe:.2f}kW大于箱参数Pn={pn:g}kW，负荷汇总有误",
                f"箱参数Pn={pn:g}kW", f"ΣPe={sum_pe:.2f}kW",
                BASIS["供配电"], "核对各出线设备容量与箱参数，修正负荷统计",
                confidence(rep), "C01 设备容量汇总（箱级）", "ΣPe=Σ(Pe,i)",
                f"ΣPe={sum_pe:.2f}kW;Pn={pn:g}kW", "备用/进线行不计入",
                f"ΣPe>Pn 差{sum_pe - pn:.2f}kW", f"{pn:g}kW", "N/A", "FAIL", "FAIL")
        else:
            au.calc_with_link(rep, "C01 设备容量汇总（箱级）", "ΣPe=Σ(Pe,i)",
                              f"ΣPe={sum_pe:.2f}kW;Pn={fmt(pn,'kW')}", "备用/进线行不计入",
                              "满足" if pn is not None else "资料不足：箱参数未给Pn",
                              fmt(pn, "kW"), "N/A",
                              "PASS" if pn is not None else "资料不足",
                              "确定错误" if pn is not None else "资料不足", BASIS["供配电"],
                              confidence(rep))

    # ---- 跨图纸关联 ----
    for cr in crosses:
        consistent = (cr.get("是否一致") or "").strip()
        a_val = (cr.get("来源A值") or "").strip()
        b_val = (cr.get("来源B值") or "").strip()
        code = (cr.get("关联编号") or "").strip().upper()
        level = X_LEVEL.get(code, "C")
        au.cross_results.append(dict(cr))
        diff_note = (cr.get("差异说明") or "").strip()
        cno = (cr.get("回路编号") or "").strip()
        if cno in ("进线", "不适用"):
            cno = ""  # 清单中进线行的回路编号为空，归一化保证回路覆盖率对账
        if consistent == "是" and diff_note.startswith("建议"):
            # D 级设计优化/施工便利性建议：只写建议，不得写强制依据
            r = {"图号": (cr.get("关联图纸A") or "").split()[0],
                 "电箱编号": cr.get("电箱编号", ""),
                 "回路编号": cno,
                 "证据说明": f"{cr.get('关联图纸A','')} vs {cr.get('关联图纸B','')}；{cr.get('证据位置','')}",
                 "需核实": cr.get("需核实", "否")}
            emit_calc_and_problem(
                r, {}, "D", "确定错误", "D40",
                diff_note, f"A={a_val};B={b_val}", "设计优化建议",
                "设计优化，无强制依据", "按建议优化设计表达或施工便利性", confidence(r),
                "D40 设计优化建议", "不适用", f"来源A={a_val};来源B={b_val}",
                f"{cr.get('关联图纸A','')} ↔ {cr.get('关联图纸B','')}",
                "建议", "N/A", "N/A", "建议")
            continue
        if consistent == "否" or (a_val and b_val and a_val != b_val):
            r = {"图号": (cr.get("关联图纸A") or "").split()[0],
                 "电箱编号": cr.get("电箱编号", ""),
                 "回路编号": cno,
                 "证据说明": f"{cr.get('关联图纸A','')} vs {cr.get('关联图纸B','')}；{cr.get('证据位置','')}",
                 "需核实": cr.get("需核实", "否")}
            st = au.state_for(r)
            emit_calc_and_problem(
                r, {}, level, st, code,
                f"跨图纸{code}不一致：{cr.get('字段','')} 在{cr.get('关联图纸A','')}为「{a_val}」、在{cr.get('关联图纸B','')}为「{b_val}」",
                f"A={a_val};B={b_val}", "两图不一致",
                BASIS["电气通规"] if level == "B" else "设计深度不足（图纸一致性）",
                "核对两图并统一标注或修正参数", confidence(r),
                f"{code} 跨图纸一致性", "来源A值=来源B值",
                f"字段={cr.get('字段','')};A={a_val};B={b_val}",
                f"{cr.get('关联图纸A','')} ↔ {cr.get('关联图纸B','')}",
                "不一致", "N/A", "N/A", "FAIL", "FAIL")

    au.sort_problems()
    return au


def write_outputs(au: Auditor, out_dir: Path, src: Path, rows: list[dict],
                  extras: list[dict], crosses: list[dict]) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    # 回填计算明细中的关联问题编号（按行号）
    by_line = {int(p["计算明细行号"]): p["问题编号"] for p in au.problems
               if str(p["计算明细行号"]).isdigit()}
    for i, c in enumerate(au.calcs, 1):
        c["问题编号"] = by_line.get(i, "无")
        c.pop("_line", None)

    def dump(name, cols, data):
        with (out_dir / name).open("w", encoding="utf-8-sig", newline="") as fp:
            w = csv.DictWriter(fp, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(data)

    dump("配电箱深度审查-问题记录.csv", PROBLEM_COLS, au.problems)
    dump("配电箱深度审查-计算明细.csv", CALC_COLS, au.calcs)
    dump("配电箱深度审查-跨图纸关联结果.csv", CROSS_COLS, au.cross_results)

    lv = Counter(p["问题等级"] for p in au.problems)
    st = Counter(p["判断状态"] for p in au.problems)
    summary = {
        "清单": src.name, "生成时间": stamp,
        "电箱数": len({(c["图号"], c["电箱编号"]) for c in au.calcs}),
        "回路清单行数": len(rows),
        "清单去重回路数": len({(r.get("图号", ""), r.get("电箱编号", ""), r.get("回路编号", "")) for r in rows}),
        "计算明细覆盖回路数": len({(c["图号"], c["电箱编号"], c["回路编号"])
                                for c in au.calcs if "（箱级）" not in c["计算项"]}),
        "计算明细行数": len(au.calcs),
        "箱级汇总行数": sum(1 for c in au.calcs if "（箱级）" in c["计算项"]),
        "补充参数行数": len(extras), "跨图纸关联行数": len(crosses),
        "问题总数": len(au.problems),
        "等级分布": {k: lv.get(k, 0) for k in "ABCD"},
        "判断状态分布": {k: st.get(k, 0) for k in ("确定错误", "疑似问题", "资料不足")},
        "资料不足明细行数": len(au.missing),
        "说明": "独立复算；缺参不假设；规范依据条文号待核原书；不替代法定审查",
    }
    (out_dir / "配电箱深度审查汇总.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    # 人读报告
    md = ["# 配电箱系统深度审查报告", "",
          f"> 清单：`{src.name}`；补充参数：{len(extras)} 行；跨图纸关联：{len(crosses)} 行；{stamp}。",
          "> 由 `scripts/panel_deep_audit.py` 确定性生成；独立复算、缺参不假设、依据条文号待核原书。", "",
          "## 一、范围与完整性", "",
          f"- 电箱数：{summary['电箱数']}；清单行数：{summary['回路清单行数']}（去重回路数 {summary['清单去重回路数']}）；"
          f"计算明细覆盖回路数：{summary['计算明细覆盖回路数']}（须等于清单去重回路数，即回路覆盖率 100%）；"
          f"计算明细总行数：{summary['计算明细行数']}（每回路按计算项展开），其中箱级汇总 {summary['箱级汇总行数']} 行",
          f"- 问题总数：{summary['问题总数']}；等级分布 A/B/C/D = {summary['等级分布']}",
          f"- 判断状态：{summary['判断状态分布']}", "",
          "## 二、问题清单（按 A→B→C→D 排序）", "",
          "| 问题编号 | 等级 | 判断状态 | 图号 | 电箱 | 回路 | 规则 | 问题描述 | 规范依据 | 可信程度 |",
          "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for p in au.problems:
        md.append("| " + " | ".join([
            p["问题编号"], p["问题等级"], p["判断状态"], p["图纸名称及编号"].split()[0],
            p["配电箱编号"], p["回路编号"], p["规则编号"], p["问题描述"][:90],
            p["规范依据"], p["可信程度"],
        ]) + " |")
    md += ["", "## 三、逐回路计算复核明细", "",
           "| 行 | 图号 | 电箱 | 回路 | 计算项 | 复算结果 | 图面值 | 判定 | 关联问题 |",
           "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for i, c in enumerate(au.calcs, 1):
        md.append("| " + " | ".join([
            str(i), c["图号"], c["电箱编号"], c["回路编号"] or "进线", c["计算项"],
            c["复算结果"], c["图面值"], c["判定"], c["问题编号"],
        ]) + " |")
    md += ["", "## 四、资料不足清单（不得判错误）", "",
           "| 图号 | 电箱 | 回路 | 缺什么 | 影响校核 |", "| --- | --- | --- | --- | --- |"]
    for m in au.missing:
        md.append("| " + " | ".join([m["图号"], m["电箱编号"], m["回路编号"] or "进线",
                                     m["缺什么"], m["影响校核"]]) + " |")
    md += ["", "## 五、产物与衔接", "",
           "- `配电箱深度审查-问题记录.csv`（12 字段 + 3 内部列）",
           "- `配电箱深度审查-计算明细.csv`（公式/参数/单位/条件/假设全留痕）",
           "- `配电箱深度审查-跨图纸关联结果.csv`",
           "- `配电箱深度审查汇总.json`（闸门 G13 读取）",
           "- 问题编号进 `依据明细.md` 逐条归类表；意见单正文仍按四段 ≤90 字口径。", ""]
    (out_dir / "配电箱深度审查报告.md").write_text("\n".join(md), encoding="utf-8")

    try:
        write_xlsx(out_dir / "配电箱深度审查问题记录.xlsx", au, summary)
    except ImportError:
        print("警告：未安装 openpyxl，仅写 CSV/JSON/MD", file=sys.stderr)
    return summary


def write_xlsx(path: Path, au: Auditor, summary: dict) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    head_fill = PatternFill("solid", fgColor="1F3864")
    head_font = Font(color="FFFFFF", bold=True)
    lv_fill = {"A": "FFD6D6", "B": "FFF2CC", "C": "DDEBF7", "D": "EDEDED"}

    def sheet(ws, header, data, widths, color_col=None):
        ws.append(header)
        for c in range(1, len(header) + 1):
            cell = ws.cell(row=1, column=c)
            cell.fill, cell.font = head_fill, head_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for row in data:
            ws.append(row)
            if color_col is not None:
                v = row[color_col]
                if v in lv_fill:
                    ws.cell(row=ws.max_row, column=color_col + 1).fill = PatternFill("solid", fgColor=lv_fill[v])
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.freeze_panes = "A2"

    ws = wb.active
    ws.title = "汇总"
    sheet(ws, ["项", "值"], [[k, json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else str(v)]
                             for k, v in summary.items()], [22, 80])
    ws2 = wb.create_sheet("问题记录")
    sheet(ws2, PROBLEM_COLS, [[p.get(c, "") for c in PROBLEM_COLS] for p in au.problems],
          [12, 8, 26, 14, 10, 32, 32, 46, 34, 40, 36, 10, 12, 10, 12], color_col=1)
    ws3 = wb.create_sheet("计算明细")
    sheet(ws3, CALC_COLS, [[c.get(c2, "") for c2 in CALC_COLS] for c in au.calcs],
          [12, 12, 14, 10, 20, 28, 34, 34, 14, 24, 14, 14, 14, 12, 34, 10])
    wb.save(path)


def self_test() -> int:
    print("=== panel_deep_audit 自测 ===")
    base = {c: "" for c in CIRCUIT_COLS}
    base.update({"图号": "DQ-X-01", "图框": "14", "电箱编号": "AP1", "回路编号": "d1",
                 "回路用途": "照明", "相别": "L1L2L3", "开关": "32A/3P", "整定In_A": "32",
                 "极数": "3P", "线缆规格": "WDZ-YJY-5×10", "线缆截面_mm2": "10",
                 "敷设方式": "CT", "负荷Pe_kW": "15", "计算电流Ib_A": "26.8",
                 "修正后载流量Iz_A": "40", "上级开关In_A": "100", "需核实": "否",
                 "证据说明": "(x=312,y=488) 32A/3P WDZ-YJY-5×10"})
    # Pe=15, Kd=0.9, cosφ=0.85 → Pc=13.5, Sc=15.882, Ib=24.11A
    ex_good = {c: "" for c in EXTRA_COLS}
    ex_good.update({"图号": "DQ-X-01", "电箱编号": "AP1", "回路编号": "d1",
                    "需要系数Kd": "0.90", "功率因数cosφ": "0.85", "线路长度_m": "35",
                    "电缆基准载流量Iz0_A": "48", "敷设修正系数": "0.96", "成组修正系数": "0.87",
                    "预期短路电流Ikp_kA": "8", "开关分断能力Icu_kA": "10",
                    "N线截面_mm2": "10", "PE线截面_mm2": "10", "电压损失系数C": "120",
                    "电压损失允许值_pct": "5", "接地系统形式": "TN-S"})
    total = 0
    ok_n = 0

    def run(rows, extras=None, crosses=None):
        return evaluate(rows, extras or [], crosses or [])

    # 1 正例：复算 24.11A 与图面 26.8A 偏差 10%，这里把图面改成 24.11 做纯正例
    r_ok = dict(base, 计算电流Ib_A="24.11")
    au = run([r_ok], [dict(ex_good)])
    ok = au.problems == []
    total += 1
    ok_n += ok
    print(f"[{'PASS' if ok else 'FAIL'}] 正例·参数齐备无问题：{len(au.problems)} 条问题")
    if not ok:
        for p in au.problems:
            print("   ", p["规则编号"], p["问题描述"])

    # 2 负例：图面 Ib 错 40A → C02 计算差异 + C05 Ib>In(24.11 仍<32，仅 C02)
    au = run([dict(base, 计算电流Ib_A="40")], [dict(ex_good)])
    ok = any(p["规则编号"] == "C02" for p in au.problems)
    total += 1
    ok_n += ok
    print(f"[{'PASS' if ok else 'FAIL'}] 负例·图面Ib与复算不符 → C02")

    # 3 负例：Kd=1.6 → 复算 Ib 42.85A > In 32A → C05
    au = run([r_ok], [dict(ex_good, 需要系数Kd="1.60")])
    ok = any(p["规则编号"] == "C05" and "Ib" in p["问题描述"] for p in au.problems)
    total += 1
    ok_n += ok
    print(f"[{'PASS' if ok else 'FAIL'}] 负例·复算Ib>In → C05")

    # 4 负例：Iz 极小 → In>Iz → C05 A 级
    au = run([dict(r_ok, 修正后载流量Iz_A="20")], [dict(ex_good)])
    ok = any(p["规则编号"] == "C05" and p["问题等级"] == "A" for p in au.problems)
    total += 1
    ok_n += ok
    print(f"[{'PASS' if ok else 'FAIL'}] 负例·In>Iz → A 级 C05")

    # 5 负例：PE 截面不足（相线10→PE需10，给4）→ C08-PE A 级
    au = run([r_ok], [dict(ex_good, PE线截面_mm2="4")])
    ok = any(p["规则编号"] == "C08-PE" and p["问题等级"] == "A" for p in au.problems)
    total += 1
    ok_n += ok
    print(f"[{'PASS' if ok else 'FAIL'}] 负例·PE截面不足 → A 级 C08-PE")

    # 6 负例：分断不足 Icu=6 < Ikp=8 → D21 A 级
    au = run([r_ok], [dict(ex_good, 开关分断能力Icu_kA="6")])
    ok = any(p["规则编号"] == "D21" and p["问题等级"] == "A" for p in au.problems)
    total += 1
    ok_n += ok
    print(f"[{'PASS' if ok else 'FAIL'}] 负例·Icu<Ikp → A 级 D21")

    # 7 负例：电压损失超限（C=120,S=10,L=35,P=13.5 → 3.94%，把允许值设3）→ C08
    au = run([r_ok], [dict(ex_good, 电压损失允许值_pct="0.3")])
    ok = any(p["规则编号"] == "C08" and p["问题等级"] == "B" for p in au.problems)
    total += 1
    ok_n += ok
    print(f"[{'PASS' if ok else 'FAIL'}] 负例·ΔU%超限 → B 级 C08")

    # 8 正例：缺长度/Kd 不假设、不判错，标资料不足
    au = run([base])
    ok = all(p["判断状态"] == "资料不足" for p in au.problems) and any(m["缺什么"] for m in au.missing)
    total += 1
    ok_n += ok
    print(f"[{'PASS' if ok else 'FAIL'}] 正例·缺参标资料不足不出确定错误")

    # 9 正例：备用回路 N/A 不留问题
    au = run([dict(base, 回路用途="备用", 需核实="否")])
    ok = (au.problems == []
          and sum(1 for c in au.calcs if "（箱级）" not in c["计算项"]) == 1
          and au.calcs[0]["判定"] == "N/A")
    total += 1
    ok_n += ok
    print(f"[{'PASS' if ok else 'FAIL'}] 正例·备用回路保留行且N/A")

    # 10 正例：候选未核实行不出确定错误
    au = run([dict(r_ok, 需核实="是", 修正后载流量Iz_A="20")], [dict(ex_good)])
    ok = all(p["判断状态"] != "确定错误" for p in au.problems)
    total += 1
    ok_n += ok
    print(f"[{'PASS' if ok else 'FAIL'}] 正例·需核实=是 不出确定错误")

    # 11 负例：跨图纸开关整定不一致 → X05 B 级
    cr = {c: "" for c in CROSS_COLS}
    cr.update({"关联编号": "X05", "关联图纸A": "DQ-X-01 系统图", "关联图纸B": "DQ-T-01 回路表",
               "电箱编号": "AP1", "回路编号": "d1", "字段": "开关整定In_A",
               "来源A值": "32A", "来源B值": "25A", "是否一致": "否", "需核实": "否"})
    au = run([r_ok], [dict(ex_good)], [cr])
    ok = any(p["规则编号"] == "X05" and p["问题等级"] == "B" for p in au.problems)
    total += 1
    ok_n += ok
    print(f"[{'PASS' if ok else 'FAIL'}] 负例·跨图纸整定不一致 → B 级 X05")

    # 12 正例：计算明细覆盖全部清单回路（回路覆盖率 100%，含备用）
    rows3 = [dict(r_ok, 回路编号="d1"), dict(r_ok, 回路编号="d2"), dict(base, 回路用途="备用", 回路编号="d3")]
    au = run(rows3)
    want_keys = {(r["图号"], r["电箱编号"], r["回路编号"]) for r in rows3}
    got_keys = {(c["图号"], c["电箱编号"], c["回路编号"]) for c in au.calcs
                if "（箱级）" not in c["计算项"]}
    ok = got_keys == want_keys
    total += 1
    ok_n += ok
    print(f"[{'PASS' if ok else 'FAIL'}] 正例·清单3回路→计算明细覆盖3回路（100%，含备用）")
    print(f"自测：{ok_n}/{total} PASS")
    return 0 if ok_n == total else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="配电箱系统深度审查（3c-4）")
    ap.add_argument("--circuits", default="", help="3c-2 的 26 列配电系统图-电箱回路清单.csv")
    ap.add_argument("--extra", default="", help="可选：深度审查-补充参数.csv")
    ap.add_argument("--cross", default="", help="可选：深度审查-跨图纸关联.csv")
    ap.add_argument("--out-dir", default="", help="输出目录（默认与清单同目录）")
    ap.add_argument("--self-test", action="store_true", help="合成正/负例自测")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if not args.circuits:
        print("错误：须给 --circuits 或 --self-test", file=sys.stderr)
        return 2
    src = Path(args.circuits)
    rows = load_csv(src, CIRCUIT_COLS)
    if not rows:
        print(f"错误：清单为空或不存在：{src}", file=sys.stderr)
        return 2
    extras = load_csv(Path(args.extra), EXTRA_COLS) if args.extra else []
    crosses = load_csv(Path(args.cross), CROSS_COLS) if args.cross else []
    au = evaluate(rows, extras, crosses)
    out_dir = Path(args.out_dir) if args.out_dir else src.parent
    summary = write_outputs(au, out_dir, src, rows, extras, crosses)
    print(f"深度审查：清单 {len(rows)} 行 / 电箱 {summary['电箱数']} / 问题 {summary['问题总数']}"
          f" {summary['等级分布']} / 状态 {summary['判断状态分布']}")
    print(f"输出：{out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
