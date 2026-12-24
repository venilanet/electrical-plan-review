#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段 6 批次 5：弱电智能化平面固化 + 人防/节能/抗震空规则包边界（真实图纸基准核算）。

输入：盛世莲花弱电平面实测产物（目录 --data）：
  06-弱电-设备清单.csv、06-弱电-逐层汇总.csv、06-弱电-管槽标注汇总.csv、
  07-强条试审-其他专业.csv、01-图框专业分类.csv
输入（--rules）：技能 references 目录，用于解析人防/节能绿建/机电抗震规则包实际条目数。

输出（--outdir）：
  弱电平面未匹配块处置清单.csv（29 组 / 183 实例逐类核验动作，核前未覆盖）
  弱电平面管槽标注核对清单.csv（77 组标注 + 出现次数，缺壁厚/管型等级标 BLOCKED）
  弱电平面图错漏检查清单.csv（7 类检查项，挂图号+坐标或 BLOCKED 写缺什么）
  弱电平面固化-覆盖五数.json（分层统计、识别等级、强条结论、待核数）
  空规则包与未覆盖专业边界清单.csv（人防/节能绿建/机电抗震：明确维持未覆盖及补规则前置条件）

口径铁律：
  - 顶层父块计数；弱电无图例表（RD-T01 为设计说明），设备身份全靠属性A自述，
    指纹确定 0，待确认 163 / 未识别 20 核前一律计未覆盖，不得判 PASS/FAIL。
  - 77 组标注是去重文本组数，与出现次数合计分开报，不混成一个数。
  - 人防/节能绿建/机电抗震规则包正推 Z=0 且本套图无独立电气平面图 → 明确维持未覆盖，
    不得凭通用说明文字冒充平面审查、不得为凑覆盖率编造规则。
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

EXPECTED_SHEETS = ["RD-03", "RD-04", "RD-05", "RD-06", "RD-07", "RD-08", "RD-09", "RD-D-01"]
UNKNOWN_ACTIONS = {
    "A$C682E674A": ("未识别→计未覆盖＋补图例后重判",
        "有 RD 属性定义但无值，RD-03~08 每层 2~3 个；核原图符号与系统图对应关系，补图例行后重跑 plan_mapping.py，不猜类型。"),
    "rere": ("未识别→计未覆盖＋补图例后重判",
        "RD-09 ELV_EQUIP 层圆形+弧+椭圆符号，无属性A；核屋面弱电设备标注与图例，不猜类型。"),
    "A$C611E7F9E": ("未识别→计未覆盖＋补图例后重判",
        "BS RD-D-01 EQUIP-图例层匿名块，图例未收录且无属性A；核原图标注后补图例行。"),
}

EMPTY_RULEPACKS = [
    ("人防", "references/专业规则包-07-人防.md",
     "BS 平面仅有人防文字/人防套管/人防门图层，T23 仅通用说明文字，无人防电气独立平面图",
     "需真实人防电气平面图（战时电源/负荷/密闭穿管/呼叫警报）+ 经核实的规范条文与正推检查项后，方可补 Z 规则包并固化平面"),
    ("节能绿建", "references/专业规则包-08-节能绿建.md",
     "仅 DS-T08/T09/T11/T13 通用说明文字，无节能/绿建独立电气平面图；照明节能 LPD 仍归照明组",
     "需绿建专篇/节能计算表与对应电气平面图，并经核实条文后补正推检查项，方可固化"),
    ("机电抗震", "references/专业规则包-09-机电抗震.md",
     "仅 DS-T08/T09/T11/T13 通用说明文字，无抗震支吊架/大样独立电气平面图",
     "需抗震设防说明、支吊架布置/大样图及经核实条文后补正推检查项，方可固化"),
]

DISP_FIELDS = ["专业平面", "平面块", "设备名称（属性A旁注）", "实例数", "识别等级", "处置类别",
               "具体核验动作", "核前状态", "复核结论", "复核人", "复核日期"]
CONDUIT_FIELDS = ["文件", "图框", "标注", "出现次数", "含壁厚/管型等级", "核查", "结论", "缺什么/边界"]
CHECK_FIELDS = ["检查项", "检查口径", "实测依据（图号+坐标/统计）", "结论", "缺什么/边界"]
EMPTY_FIELDS = ["专业", "规则包文件", "正推Z项", "反查C项", "强条索引项", "本套图独立电气平面图数",
                "本批处置", "理由", "补规则与固化的前置条件"]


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
    return "未识别" if "未识别" in raw else ("待确认" if "待确认" in raw or "属性辅助" in raw else "指纹确定")


def build_disposition(dev_rows: list[dict]) -> list[dict]:
    out = []
    for r in dev_rows:
        lv = norm_level(r.get("识别等级", ""))
        blk = (r.get("符号块") or "").strip()
        name = (r.get("设备名称") or "").strip()
        inst = int(r.get("实例数") or 0)
        if lv == "未识别":
            if blk not in UNKNOWN_ACTIONS:
                raise SystemExit(f"弱电未识别块缺动作，禁止默认放行：{blk}")
            cat, action = UNKNOWN_ACTIONS[blk]
        elif lv == "待确认":
            cat = "待确认→人工核图例漏列/属性A自述"
            action = ("RD-T01 为设计说明、无设备图例表；属性A自述「" + name +
                      "」只作旁注，核原图符号与系统图/设备表对应并补图例行后才提升识别等级。")
        else:
            raise SystemExit(f"弱电出现指纹确定块，须核实来源：{blk}")
        out.append({
            "专业平面": "弱电智能化平面",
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


def build_conduits(conduit_rows: list[dict], layer_rows: list[dict]) -> tuple[list[dict], dict]:
    by_sheet = {}
    for r in layer_rows:
        by_sheet[r["图框"]] = int(r["管槽标注条数"])
    assert set(by_sheet) == set(EXPECTED_SHEETS), "弱电图框与基准 8 张不符"

    # 壁厚/管型等级关键词：出现这些词才可能有等级信息，本批实测均无
    grade_tokens = ("壁厚", "中型", "重型", "轻型", "1.5mm", "2.0mm")
    out = []
    per_sheet = defaultdict(lambda: {"组数": 0, "次数": 0})
    total_times = 0
    for r in conduit_rows:
        label = (r.get("标注") or "").strip()
        times = int(r.get("次数") or 0)
        has_grade = any(t in label for t in grade_tokens)
        out.append({
            "文件": r.get("文件", ""), "图框": r.get("图框", ""), "标注": label,
            "出现次数": times, "含壁厚/管型等级": "是" if has_grade else "否",
            "核查": "逐组核对管径/根数/敷设方式与壁厚等级标注",
            "结论": "BLOCKED" if not has_grade else "待核（含等级线索）",
            "缺什么/边界": ("缺导管壁厚与管型等级（G083/G085）；强弱电桥架叠合需强电路径图（G078）"
                        if not has_grade else "按标注等级与设计说明核对"),
        })
        s = r["图框"]
        per_sheet[s]["组数"] += 1
        per_sheet[s]["次数"] += times
        total_times += times
    assert len(out) == 77, f"弱电标注组数应为 77，实为 {len(out)}"
    for s in EXPECTED_SHEETS:
        assert per_sheet[s]["次数"] == by_sheet[s], f"弱电 {s} 管槽标注出现次数与逐层汇总不符"
    stats = {"标注组数（去重文本）": len(out), "出现次数合计": total_times,
             "逐图出现次数": {s: per_sheet[s]["次数"] for s in EXPECTED_SHEETS},
        "逐图去重组数": {s: per_sheet[s]["组数"] for s in EXPECTED_SHEETS},
             "含壁厚/管型等级组数": sum(1 for r in out if r["含壁厚/管型等级"] == "是")}
    return out, stats


def build_empty_rulepacks(rules_dir: Path, class_rows: list[dict]) -> list[dict]:
    # 本套图分类中无人防/节能绿建/机电抗震独立平面图
    assert not any(any(k in (r.get("专业分类") or "") for k in ("人防", "节能", "绿建", "抗震"))
                   for r in class_rows), "图框分类出现三专业独立平面图，需重新评估未覆盖边界"
    out = []
    for name, relpath, reason, precondition in EMPTY_RULEPACKS:
        text = (rules_dir / Path(relpath).name).read_text(encoding="utf-8")
        m = re.search(r"归属规则：正推\s*(\d+)\s*项、反查\s*(\d+)\s*项、强条索引\s*(\d+)\s*项", text)
        assert m, f"无法解析规则包归属条数：{relpath}"
        z, c, idx = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        assert z == 0, f"{name} 正推规则已非空，须重新评估：Z={z}"
        out.append({
            "专业": name, "规则包文件": relpath,
            "正推Z项": z, "反查C项": c, "强条索引项": idx,
            "本套图独立电气平面图数": 0,
            "本批处置": "明确维持未覆盖（NOT_RUN，不补凑规则、不判通过）",
            "理由": reason,
            "补规则与固化的前置条件": precondition,
        })
    return out


def build_checklist(dev_rows: list[dict], layer_rows: list[dict], conduit_stats: dict,
                    strong_rows: list[dict], disp: list[dict]) -> tuple[list[dict], dict]:
    inst_total = sum(int(r["实例数"]) for r in dev_rows)
    level_inst = Counter()
    level_groups = Counter()
    for r in dev_rows:
        lv = norm_level(r.get("识别等级", ""))
        level_groups[lv] += 1
        level_inst[lv] += int(r.get("实例数") or 0)
    assert inst_total == 183 and level_inst == Counter({"待确认": 163, "未识别": 20}), \
        f"弱电识别等级不符：{dict(level_inst)}"
    assert sum(int(r["设备数"]) for r in layer_rows) == inst_total
    assert sum(int(r["属性辅助待确认"]) for r in layer_rows) == 163
    assert sum(int(r["未识别"]) for r in layer_rows) == 20
    disp_inst = sum(int(d["实例数"]) for d in disp)
    assert disp_inst == inst_total

    weak_strong = [r for r in strong_rows if (r.get("专业") or "").strip() == "弱电"]
    assert {r["编号"] for r in weak_strong} == {"G083", "G085", "G078"}
    assert all(r["结论"] == "BLOCKED" for r in weak_strong)
    by_id = {r["编号"]: r for r in weak_strong}

    checks = [
        {
            "检查项": "设备漏设/多设",
            "检查口径": "按建筑房间功能表与弱电系统配置判定应设/实设差额",
            "实测依据（图号+坐标/统计）": f"8 张弱电平面顶层 {inst_total} 实例 / {len(dev_rows)} 组；抽样坐标见 06-弱电-设备清单.csv",
            "结论": "BLOCKED",
            "缺什么/边界": "无图例表，指纹确定 0；缺建筑房间功能表与闭合边界；163 待确认 + 20 未识别核前计未覆盖",
        },
        {
            "检查项": "位置与间距",
            "检查口径": "摄像机/读卡器/对讲机/分支分配器箱按覆盖范围与安装高度判",
            "实测依据（图号+坐标/统计）": "壁龛交接线 81、可视对讲机 50、按钮 9、分支分配器箱 9、读卡器 4、大堂摄像机 4 等（属性A自述旁注）",
            "结论": "BLOCKED",
            "缺什么/边界": "缺图例行身份、安装高度属性与闭合房间边界；属性A自述不作身份依据",
        },
        {
            "检查项": "图例与平面符号对不上",
            "检查口径": "双向比对：RD-T01 为设计说明无设备图例表，须补图例行后比对",
            "实测依据（图号+坐标/统计）": f"无图例表；平面符号 {len(disp)} 组 / {disp_inst} 实例全部非指纹确定（待确认 163 + 未识别 20）",
            "结论": "待人工核（逐类见处置清单）",
            "缺什么/边界": "图例有平面未见项无法比对（无图例表）；未识别 3 种 20 实例计未覆盖",
        },
        {
            "检查项": "标注缺失（型号/回路编号/安装高度）",
            "检查口径": "管槽标注壁厚/管型等级、设备型号与回路编号逐项核对",
            "实测依据（图号+坐标/统计）": f"管槽标注 {conduit_stats['标注组数（去重文本）']} 组 / 出现 {conduit_stats['出现次数合计']} 次，含壁厚/管型等级 {conduit_stats['含壁厚/管型等级组数']} 组；G083 见 " + by_id["G083"]["证据图号与坐标"],
            "结论": "BLOCKED",
            "缺什么/边界": "缺导管壁厚与管型等级（G083/G085）、设备型号/安装高度属性；回路只认属性编号，无编号报「无编号」",
        },
        {
            "检查项": "管线走向与标注矛盾",
            "检查口径": "强弱电桥架叠合与导管路径线图元对照",
            "实测依据（图号+坐标/统计）": "G078 见 " + by_id["G078"]["证据图号与坐标"],
            "结论": "BLOCKED",
            "缺什么/边界": "强电桥架路径不在弱电平面，无法核对共槽/共管（G078）；缺导管路径线矢量",
        },
        {
            "检查项": "平面数量与设备表差额",
            "检查口径": "平面逐类计数 vs 弱电设备表逐类数量",
            "实测依据（图号+坐标/统计）": f"顶层 {inst_total} 实例；本套图无弱电设备表",
            "结论": "BLOCKED",
            "缺什么/边界": "缺弱电设备表；不估数、不做差额结论",
        },
        {
            "检查项": "房间功能与设备配置不符",
            "检查口径": "建筑房间功能表 + 闭合边界 vs 弱电布点；人防墙套管另归人防专业",
            "实测依据（图号+坐标/统计）": "RD-D-01 有人防墙预埋套管/线缆穿人防墙预埋管线表文字标注，但无人防电气独立平面图与闭合边界",
            "结论": "BLOCKED",
            "缺什么/边界": "缺建筑房间功能表与闭合边界；人防/节能/抗震维持未覆盖，不拿通用说明冒充平面审查",
        },
    ]

    summary = {
        "专业平面": "弱电智能化平面",
        "图框": EXPECTED_SHEETS,
        "顶层实例合计": inst_total,
        "设备组数": len(dev_rows),
        "识别等级拆分": {"种数": dict(level_groups), "实例数": dict(level_inst)},
        "管槽标注": conduit_stats,
        "未匹配处置": {"组数": len(disp), "实例数": disp_inst,
                    "待确认": {"组数": sum(1 for d in disp if d["识别等级"] != "未识别"), "实例数": 163},
                    "未识别": {"组数": sum(1 for d in disp if d["识别等级"] == "未识别"), "实例数": 20}},
        "平面类强条（实测 3 条）": {r["编号"]: r["结论"] for r in weak_strong},
        "覆盖五数（本批实测，待使用者核数与双通道复核）": {
            "适用": len(weak_strong), "已审(PASS+FAIL)": 0, "未覆盖(NOT_RUN)": 0,
            "BLOCKED": len(weak_strong), "N/A": 0,
            "说明": "无图例表，指纹确定 0；固化设备清点 + 管槽标注清单；G083/G085/G078 均 BLOCKED，"
                    "缺导管壁厚/管型等级与强弱电桥架叠合路径；其余弱电强条未逐条提审，不宣称全覆盖",
        },
        "待使用者核数": [
            "8 张弱电平面顶层 183 实例 / 29 组（待确认 163、未识别 20）",
            "77 组管槽标注（出现次数合计 " + str(conduit_stats["出现次数合计"]) + "），含壁厚/管型等级 0 组",
            "A$C682E674A 15、rere 4、A$C611E7F9E 1 的符号含义与图例补充",
            "人防/节能绿建/机电抗震：明确维持未覆盖（无独立电气平面图，规则包正推 Z=0）",
        ],
    }
    return checks, summary


def build(data_dir: Path, outdir: Path, rules_dir: Path) -> dict:
    dev_rows = rows(data_dir / "06-弱电-设备清单.csv")
    layer_rows = rows(data_dir / "06-弱电-逐层汇总.csv")
    conduit_rows = rows(data_dir / "06-弱电-管槽标注汇总.csv")
    strong_rows = rows(data_dir / "07-强条试审-其他专业.csv")
    class_rows = rows(data_dir / "01-图框专业分类.csv")
    disp = build_disposition(dev_rows)
    conduits, conduit_stats = build_conduits(conduit_rows, layer_rows)
    empty = build_empty_rulepacks(rules_dir, class_rows)
    checks, summary = build_checklist(dev_rows, layer_rows, conduit_stats, strong_rows, disp)
    summary["空规则包与未覆盖专业"] = {r["专业"]: {"正推Z项": r["正推Z项"], "处置": r["本批处置"]} for r in empty}
    write_csv(outdir / "弱电平面未匹配块处置清单.csv", DISP_FIELDS, disp)
    write_csv(outdir / "弱电平面管槽标注核对清单.csv", CONDUIT_FIELDS, conduits)
    write_csv(outdir / "弱电平面图错漏检查清单.csv", CHECK_FIELDS, checks)
    write_csv(outdir / "空规则包与未覆盖专业边界清单.csv", EMPTY_FIELDS, empty)
    (outdir / "弱电平面固化-覆盖五数.json").parent.mkdir(parents=True, exist_ok=True)
    (outdir / "弱电平面固化-覆盖五数.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def self_test() -> int:
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        # 负例：未知未识别块不得默认放行
        try:
            build_disposition([{"符号块": "$equip$UNKNOWN", "设备名称": "(属性A空)",
                                "实例数": "1", "识别等级": "未识别"}])
        except SystemExit:
            pass
        else:
            raise AssertionError("未知弱电块被默认放行")
        # 负例：指纹确定块须拦截核实（弱电无图例表）
        try:
            build_disposition([{"符号块": "$equip$A", "设备名称": "x", "实例数": "1",
                                "识别等级": "指纹确定"}])
        except SystemExit:
            pass
        else:
            raise AssertionError("弱电指纹确定块未被拦截")
        # 正例：空规则包解析（三份都写 Z=0 的样例）
        for _, relpath, _, _ in EMPTY_RULEPACKS:
            (p / Path(relpath).name).write_text("归属规则：正推 0 项、反查 2 项、强条索引 0 项（均由映射脚本生成）\n", encoding="utf-8")
        res = build_empty_rulepacks(p, [{"专业分类": "说明/图例/大样", "是否平面图": "否"}])
        assert len(res) == 3 and all(r["正推Z项"] == 0 and "维持未覆盖" in r["本批处置"] for r in res)
    print("PASS plan_weak_solidify --self-test（3 项正/负例）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="弱电平面固化 + 空规则包未覆盖边界核算")
    ap.add_argument("--data", type=Path, help="弱电实测数据目录")
    ap.add_argument("--outdir", type=Path, help="产物目录")
    ap.add_argument("--rules", type=Path, default=ROOT / "references", help="规则包所在 references 目录")
    ap.add_argument("--check", action="store_true", help="核对现有产物与源数据一致")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()

    if args.self_test:
        return self_test()
    if not args.data or not args.outdir:
        print("错误：需要 --data 与 --outdir", file=sys.stderr)
        return 2
    s = build(args.data, args.outdir, args.rules)
    if args.check:
        saved = json.loads((args.outdir / "弱电平面固化-覆盖五数.json").read_text(encoding="utf-8"))
        assert saved == s, "产物与源数据漂移"
        print("PASS 弱电固化产物核对：零差异")
    else:
        print(json.dumps(s, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
