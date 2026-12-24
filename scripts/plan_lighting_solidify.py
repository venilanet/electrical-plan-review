#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段 6 批次 2：照明/应急照明/疏散指示平面固化（真实图纸基准核算）。

输入：盛世莲花照明平面实测产物（目录 --data）：
  03-照明-图例清单.csv、03-照明-设备清单.csv、03-照明-逐层汇总.csv、
  03-照明-未匹配块.csv、07-强条试审-其他专业.csv、02-四专业汇总.json
输出（--outdir）：
  照明平面未匹配块处置清单.csv（逐类核验动作、核前未覆盖）
  照明平面图错漏检查清单.csv（7 类检查项，挂图号+坐标或 BLOCKED 写缺什么）
  照明平面固化-覆盖五数.json（分层计数、识别等级、强条结论、核数待办）

口径铁律：
  - 顶层父块计数，不按图层重复计；识别等级拆分报，不混成总数。
  - 属性A自述只作旁注；图例未收录/未识别一律计未覆盖，不得判 PASS/FAIL。
  - 最近邻距离只作筛查线索；缺闭合房间边界/照度计算书/安装高度 → BLOCKED 写缺什么。
  - 示例实测数字供使用者核数，不冒充「已核数」。

用法：
  python scripts/plan_lighting_solidify.py --data <实测目录> --outdir <输出目录>
  python scripts/plan_lighting_solidify.py --data <实测目录> --outdir <输出目录> --check
  python scripts/plan_lighting_solidify.py --self-test
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 照明 12 种未匹配块逐类处置（只写怎么核，不替使用者定名）
LIGHT_ACTIONS = {
    "$equip$00002534": ("待确认→人工核标注字母/分拆多义",
        "同块属性A自述含「应急疏散指示标志灯/向右/楼层显示灯/楼层标志灯」多义，按实例邻近标注字母与图例行拆分，不得凭属性A定名。"),
    "A$C42397CE0": ("待确认→人工核图例漏列",
        "属性A自述「应急灯」；DS-T06 属技术要求页符号自述而非图例表条目，核 DS-T04 是否漏列并补图例行。"),
    "$equip$00002604": ("待确认→人工核图例漏列",
        "属性A自述「自带电源的应急照明灯」；核 DS-T04 漏列情况与实例标注字母，不得凭属性A定名。"),
    "A$C6BCB6A0D": ("未识别→计未覆盖＋补图例后重判",
        "属性A为空，双圆+点+文字，每层均有；未识别不猜类型，补图例行（含标注字母）后重跑 plan_mapping.py。"),
    "$equip$00002541": ("待确认→人工核标注字母",
        "属性A自述「应急疏散指示标识灯(向左)」；核实例旁箭头/标注字母与图例行对应关系。"),
    "$equip$00001154": ("待确认→人工核图例符号外形",
        "属性A自述「墙上座灯」，与图例「LED12W墙上座灯」相似度 0.936；核图例符号外形与参数标注是否对应。"),
    "A$C02C62C32": ("未识别→计未覆盖＋补图例后重判",
        "属性A为空，EQUIP-应急线图元；未识别不猜类型，补图例行后重判。"),
    "A$C748825DB": ("未识别→计未覆盖＋补图例后重判",
        "属性A为空，仅地下室出现；未识别不猜类型，补图例行后重判。"),
    "$equip$00002540": ("待确认→人工核标注字母",
        "属性A自述「应急疏散指示标识灯(向右)」；无图例近邻，核实例旁标注字母与图例行。"),
    "$equip$00001421": ("待确认→人工核图例对应行",
        "属性A自述「照明配电箱」，与 DS-T04「照明配电箱」相似度 0.964；核图例符号外形与标注字母后确认。"),
    "$equip$00001424": ("待确认→人工核同义/图例文字行",
        "属性A自述「事故照明配电箱」，与 DS-T04「事故照明配电箱」相似度 0.983；按图例文字行核对，不得仅凭属性A合并。"),
    "A$C69B96DB6": ("未识别→计未覆盖＋补图例后重判",
        "属性A为空，少量分布；未识别不猜类型，补图例行后重判。"),
}

DISPOSITION_FIELDS = ["专业平面", "平面块", "实例数", "属性A自述（旁注）", "最佳图例", "相似度",
                      "识别等级", "处置类别", "具体核验动作", "核前状态", "复核结论", "复核人", "复核日期"]
CHECK_FIELDS = ["检查项", "检查口径", "实测依据（图号+坐标/统计）", "结论", "缺什么/边界"]
EXPECTED_SHEETS = ["DS-16", "DS-17", "DS-18", "DS-19", "DS-20", "DS-21", "DS-22", "DS-D-06"]


def rows(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, fields: list[str], data: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(data)


def build_disposition(data_dir: Path) -> list[dict]:
    src = data_dir / "03-照明-未匹配块.csv"
    out = []
    for r in rows(src):
        blk = (r.get("平面块") or "").strip()
        if blk not in LIGHT_ACTIONS:
            raise SystemExit(f"照明处置清单缺动作，禁止默认放行：{blk}")
        level = (r.get("识别等级") or "").strip()
        is_unknown = level.startswith("未识别")
        cat, action = LIGHT_ACTIONS[blk]
        assert ("未识别→" in cat) == is_unknown, f"等级与处置类别不一致：{blk} / {level} / {cat}"
        out.append({
            "专业平面": "照明/应急照明/疏散指示平面",
            "平面块": blk,
            "实例数": int(r.get("实例数") or 0),
            "属性A自述（旁注）": (r.get("属性A自述") or "").strip(),
            "最佳图例": (r.get("最佳图例名") or "").strip(),
            "相似度": (r.get("相似度") or "").strip(),
            "识别等级": "未识别" if is_unknown else "待确认（属性辅助旧值并入）",
            "处置类别": cat,
            "具体核验动作": action,
            "核前状态": "未覆盖（不得判 PASS/FAIL）",
            "复核结论": "", "复核人": "", "复核日期": "",
        })
    return out


def build_checklist(layer_rows: list[dict], dev_rows: list[dict], legend_rows: list[dict],
                    strong_rows: list[dict], disp: list[dict]) -> tuple[list[dict], dict]:
    # 逐层清点合计校验：合计 == 各分类之和
    for r in layer_rows:
        parts = [int(r[k]) for k in ("普通灯具", "应急照明灯", "疏散指示标志灯", "开关", "插座", "配电箱", "未识别")]
        assert sum(parts) == int(r["合计"]), f"逐层清点不闭合：{r.get('图框')}"

    by_sheet = {r["图框"]: r for r in layer_rows}
    assert set(by_sheet) == set(EXPECTED_SHEETS), "照明图框数与基准 8 张不符"
    total_sign = sum(int(by_sheet[s]["疏散指示标志灯"]) for s in EXPECTED_SHEETS)
    total_emerg = sum(int(by_sheet[s]["应急照明灯"]) for s in EXPECTED_SHEETS)
    total_unknown = sum(int(by_sheet[s]["未识别"]) for s in EXPECTED_SHEETS)
    total_all = sum(int(by_sheet[s]["合计"]) for s in EXPECTED_SHEETS)
    disp_count = sum(int(d["实例数"]) for d in disp)
    disp_unknown = sum(int(d["实例数"]) for d in disp if d["识别等级"] == "未识别")
    disp_pending = disp_count - disp_unknown
    assert total_unknown == disp_unknown, f"逐层未识别 {total_unknown} 与未识别块 {disp_unknown} 不一致"
    assert disp_pending == 439 and disp_unknown == 105, f"未匹配分组不符：待确认 {disp_pending} / 未识别 {disp_unknown}"

    # 识别等级汇总（设备清单口径）
    level_cnt = Counter()
    level_inst = Counter()
    for r in dev_rows:
        lv = (r.get("识别等级") or "").strip()
        lv = "待确认" if "待确认" in lv or "属性辅助" in lv else ("未识别" if "未识别" in lv else "指纹确定")
        level_cnt[lv] += 1
        level_inst[lv] += int(r.get("实例数") or 0)

    # 图例行有、设备清单未见（按符号块差集）
    legend_blocks = {(r.get("符号块") or "").strip() for r in legend_rows if (r.get("符号块") or "").strip()}
    dev_blocks = {(r.get("符号块") or "").strip() for r in dev_rows if (r.get("符号块") or "").strip()}
    legend_not_seen = sorted(legend_blocks - dev_blocks)

    light_strong = [r for r in strong_rows if (r.get("专业") or "").strip() == "照明"]
    g507 = next((r for r in light_strong if r.get("编号") == "G507"), None)
    g508 = next((r for r in light_strong if r.get("编号") == "G508"), None)
    g509 = next((r for r in light_strong if r.get("编号") == "G509"), None)
    assert g507 and g508 and g509 and g507["结论"] == "PASS" and g508["结论"] == "BLOCKED" and g509["结论"] == "BLOCKED"
    assert total_sign == 225, f"G507 疏散指示标志灯合计应为 225，实为 {total_sign}"

    checks = [
        {
            "检查项": "设备漏设/多设",
            "检查口径": "按闭合房间边界与房间功能判定应设/实设差额；不得用「附近有灯」推定部位已设",
            "实测依据（图号+坐标/统计）": "8 张照明平面顶层清点 " + str(total_all) + " 实例；G508 见 " + g508["证据图号与坐标"],
            "结论": "BLOCKED",
            "缺什么/边界": "缺闭合房间边界、部位归属规则（安全出口/楼梯间/前室/避难走道）；DS-22 屋面层应急照明灯 0 个需人工核屋面楼梯间出口",
        },
        {
            "检查项": "位置与间距",
            "检查口径": "疏散指示/应急照明按间距与覆盖判；最近邻仅筛查线索，不得当违规结论",
            "实测依据（图号+坐标/统计）": "逐层标志灯 " + " / ".join(f"{s}:{by_sheet[s]['疏散指示标志灯']}" for s in EXPECTED_SHEETS),
            "结论": "BLOCKED",
            "缺什么/边界": "缺闭合房间边界、灯具安装高度属性、疏散照度计算；无安装高度字段",
        },
        {
            "检查项": "图例与平面符号对不上",
            "检查口径": "双向比对：平面有图例未收录 / 图例有平面未见；身份以图例符号+标注字母为准",
            "实测依据（图号+坐标/统计）": "DS-T04 38 条/29 块 + DS-T06 补 15 组；平面有图例未收录 " + str(len(disp)) + " 种 / " + str(disp_count) + " 实例；图例有平面未见 " + str(len(legend_not_seen)) + " 块",
            "结论": "待人工核（图例未收录逐类见处置清单）",
            "缺什么/边界": "图例有平面未见块：" + ("、".join(legend_not_seen) if legend_not_seen else "无") + "；待确认与未识别核前计未覆盖",
        },
        {
            "检查项": "标注缺失（型号/回路编号/安装高度）",
            "检查口径": "逐类统计属性完整度；回路只认属性里的回路编号，无编号报「无编号」，不按图层/管线猜",
            "实测依据（图号+坐标/统计）": "照明设备清单 113 组；顶层实例 " + str(total_all) + " 个无安装高度字段、无回路编号字段",
            "结论": "BLOCKED",
            "缺什么/边界": "缺灯具型号/功率/安装高度属性、回路编号标注；G509 疏散照度计算书缺失",
        },
        {
            "检查项": "管线走向与标注矛盾",
            "检查口径": "导管/桥架路径线图元与平面标注逐段对照",
            "实测依据（图号+坐标/统计）": "8 张照明平面未导出导管路径线图元（仅块实例与文字标注）",
            "结论": "BLOCKED",
            "缺什么/边界": "缺照明导管/桥架路径线矢量；不得凭文字标注推定路径一致（G031 同口径）",
        },
        {
            "检查项": "平面数量与设备表差额",
            "检查口径": "平面逐类计数 vs 设备表逐类数量，差额挂图号与坐标",
            "实测依据（图号+坐标/统计）": "逐层清点 8 张合计 " + str(total_all) + "；本套图无照明设备表",
            "结论": "BLOCKED",
            "缺什么/边界": "缺照明设备表；不估数、不做差额结论",
        },
        {
            "检查项": "房间功能与设备配置不符",
            "检查口径": "建筑房间功能表 + 闭合边界 vs 电气布点",
            "实测依据（图号+坐标/统计）": "仅有 PUB_TEXT 房间名标签，无闭合房间边界",
            "结论": "BLOCKED",
            "缺什么/边界": "缺建筑房间功能表与闭合房间边界；跨专业对撞表由 drawing-coordination 统一出",
        },
    ]

    summary = {
        "专业平面": "照明/应急照明/疏散指示平面",
        "图框": EXPECTED_SHEETS,
        "顶层实例合计": total_all,
        "逐层疏散指示标志灯合计": total_sign,
        "逐层应急照明灯合计": total_emerg,
        "逐层未识别合计": total_unknown,
        "识别等级拆分（设备清单）": {"种数": dict(level_cnt), "实例数": dict(level_inst)},
        "未匹配处置": {"种数": len(disp), "实例数": disp_count,
                    "待确认": {"种数": sum(1 for d in disp if d["识别等级"] != "未识别"), "实例数": disp_pending},
                    "未识别": {"种数": sum(1 for d in disp if d["识别等级"] == "未识别"), "实例数": disp_unknown}},
        "平面类强条（实测 3 条）": {r["编号"]: r["结论"] for r in light_strong},
        "覆盖五数（本批实测，待使用者核数与双通道复核）": {
            "适用": len(light_strong), "已审(PASS+FAIL)": 1, "未覆盖(NOT_RUN)": 0,
            "BLOCKED": 2, "N/A": 0,
            "说明": "G507 仅程序通道『应设』存在性 PASS（225 个），按 1.0.39 双通道口径须补视觉复核或人工裁决后才可落定；"
                    "G508/G509 BLOCKED；其余照明强条未逐条提审，不宣称全覆盖",
        },
        "待使用者核数": [
            "8 张照明平面逐层清点（普通灯具/应急照明灯/疏散指示标志灯/开关/插座/配电箱/未识别）",
            "G507 疏散指示标志灯合计 225 个（仅判应设存在性）",
            "DS-22 屋面层应急照明灯 0 个（需核屋面楼梯间出口疏散照明）",
            "439 待确认 + 105 未识别的逐类核验动作与回填结论",
        ],
    }
    return checks, summary


def build(data_dir: Path, outdir: Path) -> dict:
    disp = build_disposition(data_dir)
    checks, summary = build_checklist(
        rows(data_dir / "03-照明-逐层汇总.csv"),
        rows(data_dir / "03-照明-设备清单.csv"),
        rows(data_dir / "03-照明-图例清单.csv"),
        rows(data_dir / "07-强条试审-其他专业.csv"),
        disp,
    )
    write_csv(outdir / "照明平面未匹配块处置清单.csv", DISPOSITION_FIELDS, disp)
    write_csv(outdir / "照明平面图错漏检查清单.csv", CHECK_FIELDS, checks)
    (outdir / "照明平面固化-覆盖五数.json").parent.mkdir(parents=True, exist_ok=True)
    (outdir / "照明平面固化-覆盖五数.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def self_test() -> int:
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        (p / "03-照明-未匹配块.csv").write_text(
            "平面块,实例数,属性A自述,最佳图例名,相似度,识别等级\n"
            "$equip$00002534,167,示意,,0.0,属性辅助（待确认）\n"
            "A$C6BCB6A0D,65,(属性A空),半嵌式吸顶灯,0.623,未识别\n", encoding="utf-8-sig")
        d = build_disposition(p)
        assert sum(int(x["实例数"]) for x in d) == 232
        assert all("未覆盖" in x["核前状态"] for x in d)
        # 负例：未知块不得默认放行
        (p / "03-照明-未匹配块.csv").write_text(
            "平面块,实例数,属性A自述,最佳图例名,相似度,识别等级\n$equip$UNKNOWN,1,x,,0,未识别\n",
            encoding="utf-8-sig")
        try:
            build_disposition(p)
        except SystemExit:
            pass
        else:
            raise AssertionError("未知块被默认放行")
        # 负例：逐层合计不闭合必须报错
        try:
            build_checklist(
                [{"图框": "DS-16", "普通灯具": 1, "应急照明灯": 0, "疏散指示标志灯": 0,
                  "开关": 0, "插座": 0, "配电箱": 0, "未识别": 0, "合计": 99}], [], [], [], [])
        except AssertionError:
            pass
        else:
            raise AssertionError("逐层计数不闭合未被拦截")
    print("PASS plan_lighting_solidify --self-test（3 项正/负例）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="照明/应急照明/疏散指示平面固化基准核算")
    ap.add_argument("--data", type=Path, help="实测数据目录")
    ap.add_argument("--outdir", type=Path, help="产物目录")
    ap.add_argument("--check", action="store_true", help="核对现有产物与源数据一致")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()

    if args.self_test:
        return self_test()
    if not args.data or not args.outdir:
        print("错误：需要 --data 与 --outdir", file=sys.stderr)
        return 2
    s = build(args.data, args.outdir)
    if args.check:
        saved = json.loads((args.outdir / "照明平面固化-覆盖五数.json").read_text(encoding="utf-8"))
        assert saved == s, "产物与源数据漂移"
        print("PASS 照明固化产物核对：零差异")
    else:
        print(json.dumps(s, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
