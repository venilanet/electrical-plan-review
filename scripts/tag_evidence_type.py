#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""强条证据类型标注（1.0.32；1.0.38 前置修复：摘录+原文合并分类）。

给 641 条强条条文库 + 26 个强条索引审查项逐条标注「证据类型」：
  文字       设计说明 / 系统图 / 设备表 可读到的文字证据
  平面图元   必须靠平面图元（布点、间距、覆盖、位置、数量）才能判
  计算       负荷、照度、电压损失、短路电流、载流量等计算/校验
  混合（…）  两类及以上组合，括号内注明组合（拿不准的标混合，不默认文字）

标注方法（确定性、可复现）：
  - 1.0.38 起分类输入 =「要点摘录 + 原文全文（清洗后）」合并；原文错配/未匹配时仅按摘录
  - 关键词规则（PLAN / CALC / SYSTEM 三类词表命中组合）+ 人工覆写（OVERRIDES）
  - 逐条复核例外（2026-12-24 使用者批复，见 前置修复-证据类型77条对照表）：
      · UNUSABLE_ORIGINAL 11 条：原文错配，保留原文不删、标「不可用」、分类跳过原文
      · KEEP_EXCERPT 14 条：原文命中属关键词伪命中，复核保留摘录标注（4 条现标亦存疑，待人工另定）
      · OVERRIDES 3 条：人工覆写（G194 / G280 / G455）
      · ORIGINAL_TRIM_AFTER：原文夹带后续条款串条，只保留本条正文
  - 原文尾部表头噪声（「编号 审图…」+ 页码）统一截断
  - 每条都带「证据类型理由」（命中词或复核说明），逐条可查
  - 写入 references/data/强条条文库.csv 新列「证据类型」「证据类型理由」
  - 26 个审查项写入 references/data/强条索引26项-证据类型.csv
  - 分布写 references/data/证据类型分布.json（脚本生成，不手写）

用法：
  python scripts/tag_evidence_type.py --apply     # 生成/刷新列与分布（默认）
  python scripts/tag_evidence_type.py --check     # 校验 641+26 全量覆盖、取值合法、分布一致、复核例外留痕
  python scripts/tag_evidence_type.py --report    # 打印分布
  python scripts/tag_evidence_type.py --sample 10 # 抽 10 条打印标注理由
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "references" / "data"
LIB = DATA / "强条条文库.csv"
AUG = DATA / "强条条文库-原文增补.csv"
IDX = ROOT / "references" / "强条索引.md"
L0_CSV = DATA / "强条索引26项-证据类型.csv"
DIST_JSON = DATA / "证据类型分布.json"

BASE_TYPES = ("文字", "平面图元", "计算", "混合")

# ---- 词表（命中即计分；组合规则见 classify） ----
PLAN_WORDS = (
    # 间距/覆盖/位置/数量
    "间距", "距离", "保护半径", "覆盖", "布点", "布置", "排列", "安装高度", "安装位置",
    "设置位置", "位置", "埋深", "净距", "净高", "操作距离", "操作空间", "网格", "跨距",
    "引下线", "接闪", "接地装置", "接地极", "接地网", "等电位", "端子板", "均压环",
    # 设备/灯具/箱柜（布点类对象）
    "灯具", "标志灯", "疏散指示", "应急照明", "探测器", "手动火灾报警按钮", "手动报警按钮",
    "手报", "声光警报器", "火灾警报器", "警报器", "扬声器", "按钮", "插座", "配电箱",
    "箱体", "开关柜", "设备用房", "机房", "门槛", "遮拦", "围栏", "桥架", "敷设",
    "布线", "导管", "线槽", "电缆沟",
    # 位置/数量句式
    "应设在", "不应设在", "应位于", "应沿", "应靠近", "出入口", "楼梯间", "前室",
    "走道", "屋面", "外墙", "顶部", "最末一级", "末端", "每层", "每个防火分区",
    "每个房间", "每个场所", "至少设置", "数量", "配置表", "安装处", "设置处",
)
CALC_WORDS = (
    "负荷计算", "计算负荷", "需要系数", "功率因数", "计算电流", "计算", "短路电流",
    "动稳定", "热稳定", "电压损失", "电压偏差", "电压降", "压降", "照度", "眩光",
    "功率密度", "LPD", "载流量", "校正", "整定", "灵敏度", "容量", "校验", "谐波",
    "涌流", "持续供电时间", "持续时间", "备用电源", "发电机组", "变压器", "电阻",
    "截面", "阈值", "计算书",
)
SYSTEM_WORDS = (
    "系统", "供电", "电源", "回路", "接线", "形式", "类型", "功能", "逻辑", "联动",
    "控制", "性能", "配置", "构成", "组成", "分类", "等级", "选型", "说明", "试验",
    "资质", "标识", "标志",
)

# ---- 1.0.38 逐条复核例外（使用者 2026-12-24 批复；来源：前置修复-证据类型77条对照表） ----
# 原文错配：原文保留不删，标不可用；分类跳过错配原文、仅按摘录
UNUSABLE_STATUS = "不可用-原文错配(停用)"
UNUSABLE_INTEGRITY = "错配-不可用(原文保留)"
UNUSABLE_ORIGINAL: dict[str, str] = {
    "G011": "库内为金融设施用电负荷等级（JGJ284 4.2.1），原文为防雷接闪器条文，错配",
    "G435": "库内为无障碍卫生间条文，原文为北京地标吸气式感烟探测器，错配",
    "G135": "库内为射线防护房间（JGJ312 7.1.2），原文为 BSL-3 实验室供电（他规范条文），错配",
    "G138": "库内为医用 IT 系统（GB51039 8.3.5），原文为水池/旱喷泉灯具（GB50420-2007），错配",
    "G157": "库内为事故通风（GB50019 6.4.7），原文为交通建筑电缆（JGJ243-2011），错配",
    "G408": "库内为光纤到用户单元（GB50311 4.1.2），原文为自动排烟窗（DB11/1025-2013），错配",
    "G449": "库内为第二类引下线（GB50057 4.3.3），原文为教育建筑变电所（JGJ310-2013），错配",
    "G465": "库内为 TN-S（GB50057 6.1.2），原文为架空配电线路允许距离（与 G104 同文），错配",
    "G478": "库内为可燃气体管道（GB50073 8.4.2），原文为应急照明配电（JGJ243-2011），错配",
    "G479": "库内为氧气管道（GB50073 8.4.3），原文为家居配电箱（JGJ242-2011），错配",
    "G637": "库内为 LPD/照明控制（DB11/T825 7.1.4），原文为供暖设施室温调控（DB11/1066-2014），错配",
}

# 复核保留现标：合并后原文命中属关键词伪命中（同词异义），仍按摘录规则标；理由留痕
KEEP_EXCERPT: dict[str, str] = {
    "G355": "原文「疏散指示标志照明」仅作备用电源时间参照，非平面布点",
    "G529": "原文「选用光源和灯具的闪变指数/频闪效应」为产品参数，非平面布点",
    "G439": "原文「国家级计算中心」的「计算」误触发计算词",
    "G483": "原文尾部页码数字串，「电阻」来自「表面电阻率」（材料参数）",
    "G029": "「智能化系统机房」的「系统」误触发文字词；本条为设备用房位置/标高",
    "G454": "「沿周长计算」为量度用语，非计算校核",
    "G508": "「多功能厅」的「功能」误触发文字词",
    "G577": "「控制箱」的「控制」误触发文字词；本条为箱体嵌墙暗装位置",
    "G591": "「机房」为房间名称、「系统总耗电量」的「系统」为名词（现标亦疑，待人工另定）",
    "G562": "原文尾噪使「控制」未命中；命中属说明类词，保留摘录混合标注",
    "G540": "「灯具」为设备名词非平面布点；本条核心为持续工作时间/容量（现标亦疑，待人工另定）",
    "G609": "「末端」指供暖空调末端，非平面末端（现标亦疑，待人工另定）",
    "G611": "「末端」指供暖空调末端；本条实为水力平衡校核（现标亦疑，待人工另定）",
    "G437": "「计算机」的「计算」误触发计算词（现标亦疑，待人工另定）",
}

# 串条噪声：原文夹带后续条款，只保留本条正文到该标记为止（复核后人工定界）
ORIGINAL_TRIM_AFTER: dict[str, str] = {
    "G476": "防雷要求。",
    "G578": "任何开关电器。",
}
# 原文尾部表头噪声起点（「编号 审图…」+ 出处/标记/页码数字串）
TAIL_NOISE_RE = re.compile(r"编号\s*审图")

# G104 补摘录与原文归属修正（网盘原文 供配电.txt 与公开原文一致，网查多源核对）
ORIGINAL_REPLACE: dict[str, str] = {
    "G104": "架空配电线路跨越铁路、道路、河流等设施及各种架空线路交叉或接近的允许距离应符合表6.1.2的规定。",
}
ORIGINAL_META_FIX: dict[str, dict[str, str]] = {
    "G104": {
        "原文来源": "00-网盘原文/供配电.txt",
        "匹配状态": "规范号+条文号一致",
        "可信度T": "T2-用户汇编原文(非官方原书)",
        "原文本完整性": "待核原书",
    },
}

# 人工覆写（ID → (证据类型, 理由)）；规则已覆盖的不必写，只写规则判错/易误判的
OVERRIDES: dict[str, tuple[str, str]] = {
    # 探测器选择：需场所火灾初期特征参数（文字）+ 探测器布点（平面图元）
    "G194": ("混合（文字+平面图元）", "人工：探测器选择需场所初期特征参数（文字）+ 探测器布点（平面图元）"),
    "G280": ("混合（文字+平面图元）", "人工：探测器选择需场所初期特征参数（文字）+ 探测器布点（平面图元）"),
    # 防雷第三类：网格/引下线/外墙金属物为平面布点，滚球为计算
    "G455": ("混合（平面图元+计算）", "人工：网格/引下线间距为平面布点，滚球/网格计算另核"),
}

L0_TAGS: dict[int, tuple[str, str]] = {
    1: ("混合（文字+计算）", "负荷分级需设计说明/负荷表文字 + 负荷指标对照"),
    2: ("计算", "备用电源容量：计算所需值 vs 最终选取值并排核"),
    3: ("文字", "备用/应急母线段：系统图回路编号与母线段接线文字"),
    4: ("文字", "消防负荷专用回路与切非：系统图回路编号 + 联动逻辑说明"),
    5: ("文字", "消防设备供电与末端切换：系统图/配电箱系统图文字"),
    6: ("文字", "消防配电线路耐火：线路型号与敷设措施文字（设计说明/系统图）"),
    7: ("文字", "消防设备过负荷保护：系统图开关标注「仅报警不跳闸」文字"),
    8: ("文字", "消防水泵启动：控制柜性能与启动时间，看设计说明/控制图文字"),
    9: ("混合（文字+平面图元）", "火灾自动报警：系统形式/联动逻辑为文字，探测器/手报/显示器布点为平面图元"),
    10: ("平面图元", "可燃气体探测：散发场所是否设探测器及位置，平面布点"),
    11: ("混合（平面图元+计算）", "应急照明与疏散指示：设置部位/布点为平面图元，照度/持续时间为计算"),
    12: ("文字", "应急照明产品：设计说明产品标准与认证文字"),
    13: ("计算", "防雷分类：N 计算书、k/Ng/Ae 取值、阈值临界判定"),
    14: ("平面图元", "接闪/引下线/防侧击：网格尺寸、引下线间距、防侧击起始界限、均压环楼层（平面/立面布点）"),
    15: ("混合（文字+平面图元）", "等电位与接地：MEB/LEB 端子板布点为平面图元，接地电阻/共用接地为说明文字"),
    16: ("文字", "SPD 配置：本工程配置表（型号/Iimp/In/Up/位置/级间配合/后备保护）"),
    17: ("混合（文字+平面图元）", "电击防护与 RCD：RCD 整定/回路保护为系统图文字，≤2.5m 灯具与插座位置为平面图元"),
    18: ("平面图元", "设备用房：是否设在积水场所直接下一层、门槛高差，属平面位置/标高"),
    19: ("平面图元", "无障碍求助呼叫：无障碍客房/居室救助呼叫装置布点（平面图）"),
    20: ("平面图元", "宿舍旅馆视频监控/节能：楼梯间、电梯厅、公共走道监控布点（平面图）"),
    21: ("混合（文字+平面图元）", "照明节能与可再生能源：LPD 为计算，分区控制/太阳能设置部位为平面与文字"),
    22: ("文字", "建筑环境光/声要求：照明基本要求、噪声影响，设计说明文字"),
    23: ("文字", "安全防范系统：系统设置与供电、后备电源（系统图/说明文字）"),
    24: ("混合（文字+平面图元）", "住宅项目规范：套内配电/公共设施为文字说明，充电预留与设备布点为平面"),
    25: ("平面图元", "机电抗震：抗震支吊架、设备固定、柔性连接布点与间距（平面图）"),
    26: ("平面图元", "设备用房防水：电气用房防水、门槛（平面位置/标高）"),
}


def classify(text: str) -> tuple[str, str]:
    """按词表命中返回 (证据类型, 理由)。拿不准（多类命中）标混合。"""
    plan = [w for w in PLAN_WORDS if w in text]
    calc = [w for w in CALC_WORDS if w in text]
    sysw = [w for w in SYSTEM_WORDS if w in text]
    # 去重保序，便于理由展示
    def uniq(xs: list[str]) -> list[str]:
        seen, out = set(), []
        for x in xs:
            if x not in seen:
                seen.add(x)
                out.append(x)
        return out

    plan, calc, sysw = uniq(plan), uniq(calc), uniq(sysw)
    if plan and calc:
        return "混合（平面图元+计算）", f"命中平面词 {plan[:3]} + 计算词 {calc[:3]}"
    if plan and sysw:
        return "混合（文字+平面图元）", f"命中平面词 {plan[:3]} + 系统/文字词 {sysw[:3]}"
    if plan:
        return "平面图元", f"命中平面词 {plan[:4]}"
    if calc and sysw:
        return "混合（文字+计算）", f"命中计算词 {calc[:3]} + 系统/文字词 {sysw[:3]}"
    if calc:
        return "计算", f"命中计算词 {calc[:4]}"
    if sysw:
        return "文字", f"仅命中系统/说明类词 {sysw[:4]}，按说明/系统图/设备表文字证据读取"
    return "文字", "无平面布置/计算关键词，按说明/系统图/设备表文字证据读取"


def clean_original(rid: str, text: str) -> str:
    """清洗原文全文：去尾部表头噪声、按人工定界截断串条、应用 G104 修正。"""
    t = (text or "").replace("\n", " ").strip()
    if rid in ORIGINAL_REPLACE:
        return ORIGINAL_REPLACE[rid]
    m = TAIL_NOISE_RE.search(t)
    if m:
        t = t[: m.start()].strip()
    marker = ORIGINAL_TRIM_AFTER.get(rid)
    if marker:
        j = t.find(marker)
        if j >= 0:
            t = t[: j + len(marker)].strip()
    return t


def apply_augment_fixes(rows: list[dict]) -> list[dict]:
    """把复核批复落到原文增补行：11 条错配标不可用（原文保留不删）+ 噪声清洗 + G104 归属修正。"""
    for r in rows:
        rid = (r.get("编号", "") or "").strip()
        if rid in UNUSABLE_ORIGINAL:
            r["匹配状态"] = UNUSABLE_STATUS
            r["原文本完整性"] = UNUSABLE_INTEGRITY
            continue  # 原文全文保留，不删数据
        r["原文全文"] = clean_original(rid, r.get("原文全文", ""))
        fix = ORIGINAL_META_FIX.get(rid)
        if fix:
            r.update(fix)
    return rows


def classify_row(rid: str, excerpt: str, aug: dict | None) -> tuple[str, str]:
    """逐条判定证据类型：人工覆写 → 复核保留现标 → 原文不可用 → 摘录+原文合并。"""
    if rid in OVERRIDES:
        return OVERRIDES[rid]
    ex = (excerpt or "").replace("\n", " ")
    if rid in KEEP_EXCERPT:
        et, why = classify(ex)
        return et, f"复核保留摘录标注（{KEEP_EXCERPT[rid]}）；摘录规则：{why}"
    status = (aug.get("匹配状态", "") or "") if aug else ""
    if rid in UNUSABLE_ORIGINAL or status.startswith("不可用"):
        et, why = classify(ex)
        return et, f"原文不可用（错配已停用，仅按摘录分类）；摘录规则：{why}"
    orig = clean_original(rid, (aug.get("原文全文", "") or "") if aug else "")
    if not orig:
        et, why = classify(ex)
        return et, f"仅摘录（原文未匹配或为空）；摘录规则：{why}"
    et, why = classify((ex + " " + orig).strip())
    return et, why


def load_lib() -> tuple[list[dict], list[str]]:
    with open(LIB, encoding="utf-8-sig", newline="") as f:
        rd = csv.DictReader(f)
        rows = list(rd)
        fields = list(rd.fieldnames or [])
    return rows, fields


def load_aug() -> dict[str, dict]:
    if not AUG.is_file():
        return {}
    with open(AUG, encoding="utf-8-sig", newline="") as f:
        return {(r.get("编号", "") or "").strip(): r for r in csv.DictReader(f)}


def parse_l0() -> list[dict]:
    """解析 强条索引.md 的 26 项审查表（与 build_scope.py 同口径）。"""
    out: list[dict] = []
    in_table = False
    text = IDX.read_text(encoding="utf-8")
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("|") and re.match(r"^\|\s*#\s*\|\s*主题\s*\|", s):
            in_table = True
            continue
        if in_table and s.startswith("|") and set(s) <= set("|-: "):
            continue
        if in_table and not s.startswith("|"):
            in_table = False
        m = re.match(r"^\|\s*(\d{1,2})\s*\|([^|]*)\|([^|]*)\|", s)
        if in_table and m and 1 <= int(m.group(1)) <= 26:
            n = int(m.group(1))
            if any(x["序号"] == n for x in out):
                continue
            out.append({"序号": n, "检查项ID": f"L0-{n:02d}",
                        "主题": m.group(2).strip(), "审查动作": m.group(3).strip()})
    out.sort(key=lambda x: x["序号"])
    return out


def build() -> dict:
    rows, fields = load_lib()
    aug = load_aug()
    for r in rows:
        rid = r["编号"].strip()
        et, why = classify_row(rid, r.get("要点摘录", ""), aug.get(rid))
        r["证据类型"] = et
        r["证据类型理由"] = why
    # 写回 强条条文库.csv（保持原列顺序，新列追加在后）
    new_fields = fields + [c for c in ("证据类型", "证据类型理由") if c not in fields]
    with open(LIB, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=new_fields)
        w.writeheader()
        w.writerows(rows)

    l0 = parse_l0()
    l0_rows = []
    for it in l0:
        et, why = L0_TAGS.get(it["序号"], ("文字", "默认文字（未在 L0_TAGS 覆写）"))
        l0_rows.append({"检查项ID": it["检查项ID"], "序号": it["序号"], "主题": it["主题"],
                        "证据类型": et, "证据类型理由": why})
    with open(L0_CSV, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["检查项ID", "序号", "主题", "证据类型", "证据类型理由"])
        w.writeheader()
        w.writerows(l0_rows)

    def base(et: str) -> str:
        return et.split("（")[0]

    dist = {
        "强条条文库": dict(Counter(base(r["证据类型"]) for r in rows)),
        "强条索引26项": dict(Counter(base(r["证据类型"]) for r in l0_rows)),
        "合计": dict(Counter(base(r["证据类型"]) for r in rows + l0_rows)),
        "明细": {
            "强条条文库": dict(Counter(r["证据类型"] for r in rows)),
            "强条索引26项": dict(Counter(r["证据类型"] for r in l0_rows)),
        },
        "总条数": len(rows) + len(l0_rows),
        "口径": ("1.0.38：摘录+原文合并分类；原文错配 11 条标不可用仅按摘录；"
                 "复核保留现标 14 条；人工覆写 3 条；串条/尾噪已清洗"),
    }
    DIST_JSON.write_text(json.dumps(dist, ensure_ascii=False, indent=2), encoding="utf-8")
    return dist


def check() -> int:
    errs: list[str] = []
    rows, fields = load_lib()
    aug = load_aug()
    if len(rows) != 641:
        errs.append(f"强条条文库行数 {len(rows)} != 641")
    if len(aug) != 641:
        errs.append(f"原文增补表行数 {len(aug)} != 641")
    for col in ("证据类型", "证据类型理由"):
        if col not in fields:
            errs.append(f"强条条文库缺列 {col}")
    bad = [r.get("编号") for r in rows if r.get("证据类型", "").split("（")[0] not in BASE_TYPES]
    if bad:
        errs.append(f"证据类型非法 {len(bad)}：{bad[:5]}")
    empty_why = [r.get("编号") for r in rows if not (r.get("证据类型理由", "") or "").strip()]
    if empty_why:
        errs.append(f"缺标注理由 {len(empty_why)}：{empty_why[:5]}")
    # 1.0.38 复核例外留痕校验
    for rid in UNUSABLE_ORIGINAL:
        a = aug.get(rid)
        if not a:
            errs.append(f"不可用原文缺行：{rid}")
            continue
        if not (a.get("匹配状态", "") or "").startswith("不可用"):
            errs.append(f"{rid} 原文未标不可用：{a.get('匹配状态')}")
        if not (a.get("原文全文", "") or "").strip():
            errs.append(f"{rid} 原文被删除（应保留不删）")
    noisy = [rid for rid, a in aug.items() if TAIL_NOISE_RE.search(a.get("原文全文", "") or "")]
    if noisy:
        errs.append(f"原文尾噪未清洗 {len(noisy)}：{noisy[:6]}")
    for rid, marker in ORIGINAL_TRIM_AFTER.items():
        if not (aug.get(rid, {}).get("原文全文", "") or "").strip().endswith(marker):
            errs.append(f"{rid} 串条未截断到「{marker}」")
    by_id = {r["编号"]: r for r in rows}
    for rid in KEEP_EXCERPT:
        r = by_id.get(rid)
        if r and r["证据类型"] != classify(r.get("要点摘录", "").replace("\n", " "))[0]:
            errs.append(f"{rid} 保留现标与摘录规则不符：{r['证据类型']}")
        if r and "保留" not in r.get("证据类型理由", ""):
            errs.append(f"{rid} 缺复核保留留痕")
    for rid in UNUSABLE_ORIGINAL:
        r = by_id.get(rid)
        if r and rid not in OVERRIDES and r["证据类型"] != classify(r.get("要点摘录", "").replace("\n", " "))[0]:
            errs.append(f"{rid} 不可用原文条目应仅按摘录分类：{r['证据类型']}")
    for rid, (et, _) in OVERRIDES.items():
        if rid in by_id and by_id[rid]["证据类型"] != et:
            errs.append(f"{rid} 人工覆写被改动：{by_id[rid]['证据类型']}")
    if "G104" in by_id and "表6.1.2" not in by_id["G104"].get("要点摘录", ""):
        errs.append("G104 摘录未补全")
    l0 = list(csv.DictReader(open(L0_CSV, encoding="utf-8-sig"))) if L0_CSV.is_file() else []
    if len(l0) != 26:
        errs.append(f"26 项证据类型表行数 {len(l0)} != 26")
    bad0 = [r.get("检查项ID") for r in l0 if r.get("证据类型", "").split("（")[0] not in BASE_TYPES]
    if bad0:
        errs.append(f"26 项证据类型非法：{bad0[:5]}")
    if not DIST_JSON.is_file():
        errs.append("缺 证据类型分布.json")
    else:
        dist = json.loads(DIST_JSON.read_text(encoding="utf-8"))
        calc = dict(Counter(r["证据类型"].split("（")[0] for r in rows))
        if dist.get("强条条文库") != calc:
            errs.append(f"分布与库不一致：json={dist.get('强条条文库')} 实算={calc}")
    if errs:
        print("[ERROR] 证据类型标注校验失败：")
        for e in errs:
            print("  -", e)
        return 1
    print(f"[OK] 证据类型标注校验通过：641+26 全量覆盖；合并分类 {641 - len(OVERRIDES) - len(KEEP_EXCERPT) - len(UNUSABLE_ORIGINAL)} / "
          f"复核保留 {len(KEEP_EXCERPT)} / 原文不可用 {len(UNUSABLE_ORIGINAL)} / 人工覆写 {len(OVERRIDES)}；"
          f"分布 {json.loads(DIST_JSON.read_text(encoding='utf-8'))['合计']}")
    return 0


def report() -> int:
    rows, _ = load_lib()
    l0 = list(csv.DictReader(open(L0_CSV, encoding="utf-8-sig"))) if L0_CSV.is_file() else []
    for name, rs in (("强条条文库(641)", rows), ("强条索引26项(26)", l0)):
        c = Counter(r["证据类型"].split("（")[0] for r in rs)
        print(f"{name}: 文字 {c.get('文字',0)} / 平面图元 {c.get('平面图元',0)} / 计算 {c.get('计算',0)} / 混合 {c.get('混合',0)}")
        for k, v in Counter(r["证据类型"] for r in rs).most_common():
            print(f"    {k}: {v}")
    return 0


def sample(n: int) -> int:
    rows, _ = load_lib()
    step = max(1, len(rows) // max(1, n))
    print(f"=== 抽 {n} 条证据类型标注理由（等距抽样）===")
    for i in range(0, len(rows), step)[:n]:
        r = rows[i]
        print(f"{r['编号']} [{r['证据类型']}] {r['规范号']} {r['条文号']} | {r['要点摘录'][:48]} | {r['证据类型理由']}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="强条证据类型标注（641+26）")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--apply", action="store_true", help="生成/刷新列与分布（默认）")
    g.add_argument("--check", action="store_true", help="校验全量覆盖与分布一致")
    g.add_argument("--report", action="store_true", help="打印分布")
    ap.add_argument("--sample", type=int, default=0, help="等距抽 N 条打印标注理由")
    args = ap.parse_args()
    if args.check:
        return check()
    if args.report:
        return report()
    if args.sample:
        return sample(args.sample)
    d = build()
    print("证据类型标注完成：强条条文库 641 + 强条索引 26")
    print("  分布：", d["合计"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
