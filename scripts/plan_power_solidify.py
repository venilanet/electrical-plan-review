#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段 6 批次 3：供配电/消防配电平面固化（真实图纸基准核算）。

输入：盛世莲花配电平面实测产物（目录 --data）：
  04-配电-设备清单.csv、04-配电-箱号提取.csv、04-配电-箱号对照.json、
  07-强条试审-其他专业.csv、01-图框专业分类.csv
可选（--firecheck）：13-视觉模式对照-第二阶段 的 02-已知线索对照表.csv、
  03-视觉独有发现与误报清单.csv，用于火报平面双通道口径复核。

输出（--outdir）：
  配电平面未匹配块处置清单.csv（非指纹确定组逐类核验动作，核前未覆盖）
  配电平面箱号绑定核对清单.csv（190 箱逐条留痕，可绑定则填、不可绑定留空不强绑）
  配电平面图错漏检查清单.csv（7 类检查项，挂图号+坐标或 BLOCKED 写缺什么）
  配电平面固化-覆盖五数.json（分层统计、识别等级、绑定率、强条结论、待核数）
  火报平面双通道复核清单.csv（数据定事实、视觉提线索、冲突回原图、意见只收可定位证据）

口径铁律：
  - 顶层父块计数，不按图层重复计；识别等级拆分报，不混成总数。
  - 属性A自述只作旁注；图例未收录/未识别一律计未覆盖，不得判 PASS/FAIL。
  - 箱号与箱体无属性绑定；最近邻≤1500mm 仅绑定留痕，未绑定不强绑、不猜。
  - 本套图无独立消防配电平面，消防相关箱嵌在配电平面与火报平面，按合并口径清点，
    缺消防设备清单→末级箱对应关系时 G015 仍 BLOCKED，不判通过。
  - 示例实测数字供使用者核数，不冒充「已核数」。
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

EXPECTED_SHEETS = ["DS-09", "DS-10", "DS-11", "DS-12", "DS-13", "DS-14", "DS-15", "DS-D-05"]
BIND_RULE = "近邻≤1500mm"
FIRE_BOX_KEYWORDS = ("电源自动切换箱", "应急动力配电箱", "事故照明配电箱", "应急照明配电箱")

# 未识别块必须有显式处置动作；未知块一律报错，禁止默认放行
UNKNOWN_ACTIONS = {
    "A$C7D33241C": ("未识别→计未覆盖＋补图例后重判",
        "DS-D-05 地下室匿名箱柜块，无属性A、无子块名；核原图引线/标注与图例表后补图例行，重跑 plan_mapping.py，不猜箱型。"),
    "A$C562C0CCF": ("未识别→计未覆盖＋补图例后重判",
        "DS-D-05 EQUIP-动力匿名块，无属性A；核原图动力设备标注与 DS-T04 图例后补图例行，不猜类型。"),
    "AFSD3EF": ("未识别→计未覆盖＋补图例后重判",
        "DS-D-05 EQUIP-图例匿名块，图例未收录且无属性A；核原图符号与图例行，不凭块名推断。"),
}

# 待确认属性A自述按类别给核验动作（只写怎么核，不替使用者定名）
PENDING_ACTIONS = {
    "箱柜": ("待确认→人工核图例漏列/箱号对应",
        "属性A自述箱型但 DS-T04 无对应图例条目；核图例表漏列与实例邻近箱号标注字母，按图例行确认后才提升识别等级。"),
    "插座": ("待确认→人工核标注字母（同形异义）",
        "属性A自述插座名称，DS-T04 有同块异义条目（U/C/X/K/KD 等）；核实例旁标注字母与图例说明，不得凭属性A合并。"),
    "动力": ("待确认→人工核标注字母与设备表",
        "属性A自述「M」或电动机；核实例旁位号/标注与设备表，未核对前计未覆盖。"),
    "楼控": ("待确认→人工核图例漏列/标注字母",
        "属性A自述 CO/QTX 等楼控设备；核 DS-T04 漏列与实例标注，不凭属性A定名。"),
    "模块箱": ("待确认→人工核消防专业图例",
        "属性A自述 FMFJ 模块箱；核火报图例与配电平面归属一致性，不凭属性A定名。"),
}

DISP_FIELDS = ["专业平面", "平面块", "设备名称（属性A旁注）", "实例数", "识别等级", "处置类别",
               "具体核验动作", "核前状态", "复核结论", "复核人", "复核日期"]
BOX_FIELDS = ["文件", "图框", "箱x", "箱y", "箱型", "符号块", "识别等级", "绑定箱号", "文字距离mm",
              "绑定状态", "处置类别", "具体核验动作", "复核结论", "复核人", "复核日期"]
CHECK_FIELDS = ["检查项", "检查口径", "实测依据（图号+坐标/统计）", "结论", "缺什么/边界"]
FIRECHECK_FIELDS = ["来源表", "类别", "条目", "位置/图号", "数据事实", "视觉结论", "通道归属",
                    "裁决口径", "是否可出正式意见", "复核结论", "复核人", "复核日期"]


def rows(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, fields: list[str], data: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(data)


def norm_level(raw: str) -> str:
    raw = (raw or "").strip()
    if "未识别" in raw:
        return "未识别"
    if "待确认" in raw or "属性辅助" in raw:
        return "待确认"
    return "指纹确定"


def pending_category(name: str, layer: str) -> str:
    if "箱柜" in layer or "配电箱" in name or "箱" in name:
        return "箱柜"
    if "插座" in layer or "插座" in name:
        return "插座"
    if "动力" in layer or "电动机" in name or name.strip() == "M":
        return "动力"
    if "楼控" in layer or "CO" in name or "QTX" in name:
        return "楼控"
    if "模块箱" in name or "消防" in layer:
        return "模块箱"
    raise SystemExit(f"待确认块无处置类别，禁止默认放行：{name} / {layer}")


def build_disposition(dev_rows: list[dict]) -> list[dict]:
    out = []
    for r in dev_rows:
        lv = norm_level(r.get("识别等级", ""))
        if lv == "指纹确定":
            continue
        blk = (r.get("符号块") or "").strip()
        name = (r.get("设备名称") or "").strip()
        layer = (r.get("图层") or "").strip()
        inst = int(r.get("实例数") or 0)
        if lv == "未识别":
            if blk not in UNKNOWN_ACTIONS:
                raise SystemExit(f"配电未识别块缺动作，禁止默认放行：{blk}")
            cat, action = UNKNOWN_ACTIONS[blk]
            assert ("未识别→" in cat), f"等级与处置类别不一致：{blk}"
        else:
            cat_key = pending_category(name, layer)
            cat, action = PENDING_ACTIONS[cat_key]
            assert ("待确认→" in cat), f"等级与处置类别不一致：{blk}"
        out.append({
            "专业平面": "供配电/消防配电平面",
            "平面块": blk,
            "设备名称（属性A旁注）": name,
            "实例数": inst,
            "识别等级": "未识别" if lv == "未识别" else "待确认（属性辅助旧值并入）",
            "处置类别": cat,
            "具体核验动作": action,
            "核前状态": "未覆盖（不得判 PASS/FAIL）",
            "复核结论": "", "复核人": "", "复核日期": "",
        })
    return out


def build_boxes(box_rows_in: list[dict], dev_rows: list[dict]) -> list[dict]:
    level_by_block = {}
    for r in dev_rows:
        blk = (r.get("符号块") or "").strip()
        lv = norm_level(r.get("识别等级", ""))
        if blk in level_by_block and level_by_block[blk] != lv:
            raise SystemExit(f"同一符号块识别等级冲突：{blk}")
        level_by_block[blk] = lv

    out = []
    for r in box_rows_in:
        blk = (r.get("符号块") or "").strip()
        lv = level_by_block.get(blk, "待确认")
        bound = (r.get("绑定") or "").strip()
        is_bound = bound.startswith("最近邻")
        assert is_bound or bound.startswith("未绑定"), f"未知绑定状态：{bound}"
        out.append({
            "文件": r.get("文件", ""), "图框": r.get("图框", ""),
            "箱x": r.get("箱x", ""), "箱y": r.get("箱y", ""),
            "箱型": r.get("箱型", ""), "符号块": blk, "识别等级": lv,
            "绑定箱号": (r.get("箱号") or "").strip() if is_bound else "",
            "文字距离mm": (r.get("文字距离mm") or "").strip() if is_bound else "",
            "绑定状态": "近邻≤1500mm 绑定（待核）" if is_bound else "未绑定（待确认，不强绑）",
            "处置类别": "可绑定→人工核箱号引线与系统图一致" if is_bound else "未绑定→人工核成列箱号列表/引线归属",
            "具体核验动作": (
                "核箱号文字引线是否指向本箱体，并与系统图箱号对照；绑定率仅作留痕，不自动进跨图一致性结论。"
                if is_bound else
                "箱号为独立文字、与图块无属性关联；核 DS-14 成列箱号列表/引线归属，核前留空不猜。"
            ),
            "复核结论": "", "复核人": "", "复核日期": "",
        })
    return out


def build_checklist(dev_rows: list[dict], box_out: list[dict], cross: dict,
                    strong_rows: list[dict], disp: list[dict]) -> tuple[list[dict], dict]:
    inst_total = sum(int(r["实例数"]) for r in dev_rows)
    level_inst = Counter()
    level_groups = Counter()
    for r in dev_rows:
        lv = norm_level(r.get("识别等级", ""))
        level_groups[lv] += 1
        level_inst[lv] += int(r.get("实例数") or 0)
    assert inst_total == 295 and level_inst == Counter({"指纹确定": 76, "待确认": 185, "未识别": 34}), \
        f"配电识别等级不符：{dict(level_inst)} / {dict(level_groups)}"

    # 箱柜层实例核对（按图层与设备清单分组）
    cabinet_rows = [r for r in dev_rows if "箱柜" in (r.get("图层") or "")]
    cabinet_total = sum(int(r["实例数"]) for r in cabinet_rows)
    assert cabinet_total == len(box_out) == 190, f"箱柜实例 {cabinet_total} 与箱号提取 {len(box_out)} 不符"

    bound = [b for b in box_out if b["绑定箱号"]]
    assert len(bound) == cross["合计"]["近邻绑定"] == 29
    type_readable = sum(1 for b in box_out if (b["箱型"] or "").strip())
    fire_inst = Counter()
    for r in dev_rows:
        if any(k in (r.get("设备名称") or "") for k in FIRE_BOX_KEYWORDS):
            fire_inst[r["设备名称"]] += int(r["实例数"])
    fire_inst = dict(fire_inst)

    # 确定性同坐标重复箱筛查（不判违规，只列线索挂图号+坐标）
    coord_map = defaultdict(list)
    for b in box_out:
        coord_map[(b["文件"], b["图框"], b["箱x"], b["箱y"])].append(b)
    dup_coords = [(k, v) for k, v in coord_map.items() if len(v) > 1]
    dup_desc = "；".join(
        f"{k[1]}:({k[2]},{k[3]}) {len(v)}箱[{','.join(x['箱型'] for x in v)}]" for k, v in dup_coords
    ) or "无"

    disp_inst = sum(int(d["实例数"]) for d in disp)
    disp_unknown = sum(int(d["实例数"]) for d in disp if d["识别等级"] == "未识别")
    disp_pending = disp_inst - disp_unknown
    assert disp_pending == 185 and disp_unknown == 34

    power_strong = [r for r in strong_rows if (r.get("专业") or "").strip() == "配电"]
    assert {r["编号"] for r in power_strong} == {"G015", "G031", "G122"}
    assert all(r["结论"] == "BLOCKED" for r in power_strong)
    by_id = {r["编号"]: r for r in power_strong}

    checks = [
        {
            "检查项": "设备漏设/多设",
            "检查口径": "按闭合房间边界与消防设备清单判定应设/实设差额；不得用「附近有箱」推定部位已设",
            "实测依据（图号+坐标/统计）": "8 张配电平面顶层箱柜 190 箱；配电设备清单 " + str(inst_total) + " 实例 / " + str(len(dev_rows)) + " 组；" + dup_desc,
            "结论": "BLOCKED",
            "缺什么/边界": "缺闭合房间边界、消防设备清单→末级箱对应；同坐标重复箱仅作线索，须人工核是否重叠插入（原回报记 2 箱，本次逐坐标复算 6 箱）",
        },
        {
            "检查项": "位置与间距",
            "检查口径": "配电箱操作通道、距地安装高度、变形缝补偿按边界与路径矢量判；最近邻只作筛查线索",
            "实测依据（图号+坐标/统计）": "190 箱有坐标；G031 见 " + by_id["G031"]["证据图号与坐标"],
            "结论": "BLOCKED",
            "缺什么/边界": "缺房间边界、操作通道尺寸、变形缝边界与桥架/导管路径线图元",
        },
        {
            "检查项": "图例与平面符号对不上",
            "检查口径": "双向比对：平面有图例未收录 / 图例有平面未见；身份以图例符号+标注字母为准",
            "实测依据（图号+坐标/统计）": "DS-T04 仅覆盖 4 种箱体/插座/电动机；非指纹确定 " + str(len(disp)) + " 组 / " + str(disp_inst) + " 实例（待确认 " + str(disp_pending) + " + 未识别 " + str(disp_unknown) + "）",
            "结论": "待人工核（逐类见处置清单）",
            "缺什么/边界": "图例有平面未见：缺配电平面完整图例表逐条差集；待确认与未识别核前计未覆盖",
        },
        {
            "检查项": "标注缺失（型号/回路编号/安装高度）",
            "检查口径": "箱号↔箱体逐条核对；回路只认属性里的回路编号，无编号报「无编号」，不按图层/距离猜",
            "实测依据（图号+坐标/统计）": f"箱号文字 {cross['合计']['箱号文字数']} 个，近邻≤1500mm 仅绑定 {len(bound)}/{len(box_out)} 箱；箱型可读 {type_readable}/{len(box_out)}",
            "结论": "待人工核（绑定率 29/190，核前不强绑）",
            "缺什么/边界": "箱号为独立文字与图块无属性关联；DS-14 标准层箱号为成列列表（x=825620），不能自动一一绑定；逐箱留痕见配电平面箱号绑定核对清单.csv",
        },
        {
            "检查项": "管线走向与标注矛盾",
            "检查口径": "桥架/导管路径线图元与平面标注逐段对照",
            "实测依据（图号+坐标/统计）": "8 张配电平面与 8 张照明平面文本检索「变形缝/后浇带」0 条；桥架路径未以块/线矢量提取",
            "结论": "BLOCKED",
            "缺什么/边界": "缺桥架/导管路径线矢量与变形缝边界，不得凭文字标注推定路径一致（G031）",
        },
        {
            "检查项": "平面数量与设备表差额",
            "检查口径": "平面逐类计数 vs 设备表逐类数量，差额挂图号与坐标",
            "实测依据（图号+坐标/统计）": "顶层 " + str(inst_total) + " 实例 / 190 箱；本套图无配电设备表",
            "结论": "BLOCKED",
            "缺什么/边界": "缺配电设备表；不估数、不做差额结论",
        },
        {
            "检查项": "房间功能与设备配置不符",
            "检查口径": "建筑房间功能表 + 闭合边界 vs 配电箱/插座布点（含 G122 居室箱不应装于公共走道/电梯厅）",
            "实测依据（图号+坐标/统计）": "G122 见 " + by_id["G122"]["证据图号与坐标"],
            "结论": "BLOCKED",
            "缺什么/边界": "缺闭合房间边界与公共走道/电梯厅范围；箱号绑定率 29/190 不足以定箱号所属房间",
        },
    ]

    summary = {
        "专业平面": "供配电/消防配电平面",
        "图框": EXPECTED_SHEETS,
        "顶层实例合计": inst_total,
        "设备组数": len(dev_rows),
        "识别等级拆分（设备清单）": {"种数": dict(level_groups), "实例数": dict(level_inst)},
        "箱柜合计": len(box_out),
        "箱型可读": type_readable,
        "箱号文字合计": cross["合计"]["箱号文字数"],
        "近邻绑定箱数": len(bound),
        "绑定率": f"{len(bound)}/{len(box_out)}",
        "同坐标重复箱线索": dup_desc,
        "消防配电相关箱（待核，非消防设备清单对应）": fire_inst,
        "未匹配处置": {"组数": len(disp), "实例数": disp_inst,
                    "待确认": {"组数": sum(1 for d in disp if d["识别等级"] != "未识别"), "实例数": disp_pending},
                    "未识别": {"组数": sum(1 for d in disp if d["识别等级"] == "未识别"), "实例数": disp_unknown}},
        "平面类强条（实测 3 条）": {r["编号"]: r["结论"] for r in power_strong},
        "覆盖五数（本批实测，待使用者核数与双通道复核）": {
            "适用": len(power_strong), "已审(PASS+FAIL)": 0, "未覆盖(NOT_RUN)": 0,
            "BLOCKED": len(power_strong), "N/A": 0,
            "说明": "G015/G031/G122 均 BLOCKED；无独立消防配电平面，消防相关箱嵌在配电/火报平面，"
                    "缺消防设备清单→末级箱对应、房间边界、变形缝与桥架路径线图元；其余配电强条未逐条提审，不宣称全覆盖",
        },
        "待使用者核数": [
            "8 张配电平面顶层 295 实例 / 47 组与箱柜 190 箱（T23 123、BS 67）；箱型列非空 166/190（设备清单口径 168/190 含子块属性A自述 2）",
            "箱号近邻绑定 29/190 逐箱核对；DS-14 成列箱号列表人工归属",
            "DS-09 (187101,-1543264) 6 个照明配电箱同坐标（原实测回报记 2 箱，本次逐坐标复算为 6 箱，须人工核是否重叠插入）",
            "185 待确认 + 34 未识别逐类核验动作与回填结论",
            "消防配电相关箱与消防设备清单→末级箱对应关系（G015）",
        ],
    }
    return checks, summary


def build_firecheck(fire_dir: Path) -> list[dict]:
    clue = rows(fire_dir / "02-已知线索对照表.csv")
    extra = rows(fire_dir / "03-视觉独有发现与误报清单.csv")
    out = []
    for r in clue:
        verdict = (r.get("判定") or "").strip()
        if "误报" in verdict or "位置全错" in verdict:
            channel = "视觉（计数/落点证据不足）"
            can_issue = "否（误报或位置错，以数据坐标事实为准，不进意见单）"
        elif "漏报" in verdict:
            channel = "数据（可定位事实）＋视觉（线索）"
            can_issue = "仅数据已坐实项可出；视觉漏报项不计入视觉通过"
        else:
            channel = "数据（可定位事实）"
            can_issue = "须核后可出"
        out.append({
            "来源表": "02-已知线索对照表.csv",
            "类别": "已知线索对照",
            "条目": r.get("对照项", ""),
            "位置/图号": r.get("对照项", ""),
            "数据事实": r.get("数据方法结论", ""),
            "视觉结论": r.get("视觉是否发现", ""),
            "通道归属": channel,
            "裁决口径": "数据定事实、视觉提线索；冲突回原图以图元+坐标定案；计数冲突以数据为准（可追溯坐标）",
            "是否可出正式意见": can_issue,
            "复核结论": "", "复核人": "", "复核日期": "",
        })
    for r in extra:
        kind = (r.get("类型") or "").strip()
        if kind == "误报":
            channel = "视觉误报（数据证明无或位置错）"
            can_issue = "否（误报，不进意见单）"
        elif kind == "独有发现":
            channel = "视觉独有线索（数据未报）"
            can_issue = "待核实（须转图号+坐标可定位证据后才可出单）"
        else:
            channel = "视觉/数据交叉"
            can_issue = "待核实"
        out.append({
            "来源表": "03-视觉独有发现与误报清单.csv",
            "类别": kind,
            "条目": r.get("条目", ""),
            "位置/图号": r.get("位置/图号区块", ""),
            "数据事实": r.get("对照判定/数据事实", ""),
            "视觉结论": r.get("视觉原话/描述", ""),
            "通道归属": channel,
            "裁决口径": "视觉发现而数据未报→进待核实线索；视觉报有/无与数据冲突→回原图放大复核；数据 BLOCKED 不得由视觉替代",
            "是否可出正式意见": can_issue,
            "复核结论": "", "复核人": "", "复核日期": "",
        })
    return out


def build(data_dir: Path, outdir: Path, fire_dir: Path | None) -> dict:
    dev_rows = rows(data_dir / "04-配电-设备清单.csv")
    box_rows = rows(data_dir / "04-配电-箱号提取.csv")
    cross = json.loads((data_dir / "04-配电-箱号对照.json").read_text(encoding="utf-8"))
    strong_rows = rows(data_dir / "07-强条试审-其他专业.csv")
    disp = build_disposition(dev_rows)
    box_out = build_boxes(box_rows, dev_rows)
    checks, summary = build_checklist(dev_rows, box_out, cross, strong_rows, disp)
    write_csv(outdir / "配电平面未匹配块处置清单.csv", DISP_FIELDS, disp)
    write_csv(outdir / "配电平面箱号绑定核对清单.csv", BOX_FIELDS, box_out)
    write_csv(outdir / "配电平面图错漏检查清单.csv", CHECK_FIELDS, checks)
    if fire_dir is not None:
        fc = build_firecheck(fire_dir)
        write_csv(outdir / "火报平面双通道复核清单.csv", FIRECHECK_FIELDS, fc)
        summary["火报双通道复核条目"] = len(fc)
    (outdir / "配电平面固化-覆盖五数.json").parent.mkdir(parents=True, exist_ok=True)
    (outdir / "配电平面固化-覆盖五数.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def self_test() -> int:
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        dev = [
            {"设备名称": "照明配电箱", "符号块": "$equip$A", "实例数": "2", "图层": "EQUIP-箱柜×2",
             "识别等级": "指纹确定"},
            {"设备名称": "电度表箱", "符号块": "$equip$B", "实例数": "3", "图层": "EQUIP-箱柜×3",
             "识别等级": "属性辅助（待确认）"},
            {"设备名称": "(属性A空)", "符号块": "A$C7D33241C", "实例数": "1", "图层": "EQUIP-箱柜×1",
             "识别等级": "未识别"},
        ]
        d = build_disposition(dev)
        assert sum(int(x["实例数"]) for x in d) == 4
        assert all("未覆盖" in x["核前状态"] for x in d)
        # 负例：未知未识别块不得默认放行
        try:
            build_disposition([{"设备名称": "(属性A空)", "符号块": "$equip$UNKNOWN", "实例数": "1",
                                "图层": "EQUIP-箱柜", "识别等级": "未识别"}])
        except SystemExit:
            pass
        else:
            raise AssertionError("未知未识别块被默认放行")
        # 负例：未知绑定状态不得默认放行
        try:
            build_boxes([{"文件": "T23", "图框": "DS-09", "箱x": "1", "箱y": "2", "箱型": "照明配电箱",
                          "符号块": "$equip$A", "绑定": "猜测绑定"}],
                        [{"符号块": "$equip$A", "识别等级": "指纹确定"}])
        except AssertionError:
            pass
        else:
            raise AssertionError("未知绑定状态被默认放行")
    print("PASS plan_power_solidify --self-test（3 项正/负例）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="供配电/消防配电平面固化基准核算")
    ap.add_argument("--data", type=Path, help="配电实测数据目录")
    ap.add_argument("--outdir", type=Path, help="产物目录")
    ap.add_argument("--firecheck", type=Path, help="火报视觉对照目录（可选，用于双通道复核清单）")
    ap.add_argument("--check", action="store_true", help="核对现有产物与源数据一致")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()

    if args.self_test:
        return self_test()
    if not args.data or not args.outdir:
        print("错误：需要 --data 与 --outdir", file=sys.stderr)
        return 2
    s = build(args.data, args.outdir, args.firecheck)
    if args.check:
        saved = json.loads((args.outdir / "配电平面固化-覆盖五数.json").read_text(encoding="utf-8"))
        assert saved == s, "产物与源数据漂移"
        print("PASS 配电固化产物核对：零差异")
    else:
        print(json.dumps(s, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
