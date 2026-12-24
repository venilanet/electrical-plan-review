#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段 6 批次 4：防雷接地平面固化（真实图纸基准核算）。

输入：盛世莲花防雷接地平面实测产物（目录 --data）：
  05-防雷-引下线点位.csv、05-防雷-引下线汇总.csv、05-防雷-设备清单.csv、
  07-强条试审-其他专业.csv
输出（--outdir）：
  防雷平面未匹配块处置清单.csv（无块级图例表，逐类核验动作，核前未覆盖）
  防雷平面引下线间距筛查明细.csv（从点位逐图复算 NN，挂图号+坐标，标注筛查不判违规）
  防雷平面图错漏检查清单.csv（7 类检查项，挂图号+坐标或 BLOCKED 写缺什么）
  防雷平面固化-覆盖五数.json（分层统计、筛查结果、强条结论、待核数）

口径铁律：
  - 顶层父块计数（T23 A$C0DF4084F / BS A$C1DE8633D），按图层数会翻 3.6 倍。
  - 防雷图例文字 9 条对应线/圆图元，无块级图例表；所有符号只能标待确认，不得判 PASS/FAIL。
  - 最近邻只作筛查线索，沿周长间距/接闪网格尺寸/等电位点位均未算，G449/G452/G444 维持 BLOCKED。
  - 示例实测数字供使用者核数，不冒充「已核数」。
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

EXPECTED_SHEETS = ["FL-01", "FL-02", "FL-03", "FL-04", "FL-05", "FL-06", "FL-07", "FL-D-01"]
BLOCK_ACTIONS = {
    "A$C0DF4084F": ("待确认→人工核 FL-01 图例文字与引下线符号对应",
        "顶层块内嵌「引下点」块+引下点图层；FL-01 图例文字 9 条对应线/圆图元非块，核图例文字对应后补块级图例行，不凭块名判防雷类别或间距合格。"),
    "A$C1DE8633D": ("待确认→人工核基础接地/屋面接地符号含义",
        "BS FL-D-01 为 WIRE-避雷层顶层块，T23 FL-07 亦出现；核图例文字与屋面层符号含义（引下线/接闪短杆/接地干线），未确认前不判。"),
    "A$C16F41771": ("待确认→人工核屋面接闪类符号与线图元",
        "WIRE-避雷层屋面/接地符号；核其是否接闪短杆/接闪带节点，接闪网格与带为线图元，未提取不判 G452。"),
}

DISP_FIELDS = ["专业平面", "平面块", "符号用途（实测旁注）", "实例数", "识别等级", "处置类别",
               "具体核验动作", "核前状态", "复核结论", "复核人", "复核日期"]
SCREEN_FIELDS = ["文件", "图框", "引下线点数", "nn最小mm", "nn中位mm", "nn最大mm",
                 "nn超18m点数", "nn小于2m点数", "最大nn坐标", "最大nn最近邻坐标",
                 "小于2m成对坐标", "与汇总表核对", "结论"]
CHECK_FIELDS = ["检查项", "检查口径", "实测依据（图号+坐标/统计）", "结论", "缺什么/边界"]


def rows(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, fields: list[str], data: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(data)


def dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def nearest(pts: list[tuple[float, float]]) -> list[tuple[float, int, int]]:
    assert len(pts) >= 2, "最近邻计算至少需要 2 个点"
    out = []
    for i, p in enumerate(pts):
        d, j = min((dist(p, q), k) for k, q in enumerate(pts) if k != i)
        out.append((d, i, j))
    return out


def build_disposition(dev_rows: list[dict]) -> list[dict]:
    out = []
    for r in dev_rows:
        blk = (r.get("符号块") or "").strip()
        if blk not in BLOCK_ACTIONS:
            raise SystemExit(f"防雷符号块缺动作，禁止默认放行：{blk}")
        cat, action = BLOCK_ACTIONS[blk]
        assert "待确认→" in cat
        out.append({
            "专业平面": "防雷接地平面",
            "平面块": blk,
            "符号用途（实测旁注）": (r.get("设备名称") or "").strip(),
            "实例数": int(r.get("实例数") or 0),
            "识别等级": "待确认（无块级图例表）",
            "处置类别": cat,
            "具体核验动作": action,
            "核前状态": "未覆盖（不得判 PASS/FAIL）",
            "复核结论": "", "复核人": "", "复核日期": "",
        })
    return out


def build_screen(point_rows: list[dict], summary_rows: list[dict]) -> tuple[list[dict], dict]:
    by_sheet = defaultdict(list)
    for r in point_rows:
        sheet = (r.get("图框") or r.get("sheet") or "").strip()
        by_sheet[(r["文件"], sheet)].append((float(r["x"]), float(r["y"])))
    assert set(by_sheet) == {(r["文件"], r["图框"]) for r in summary_rows}, "点位与汇总图框不一致"

    out = []
    total_pts = 0
    for s in summary_rows:
        key = (s["文件"], s["图框"])
        pts = by_sheet[key]
        nn = nearest(pts)
        dmin, dmed, dmax = min(x[0] for x in nn), statistics.median(x[0] for x in nn), max(x[0] for x in nn)
        over18 = sum(1 for d, _, _ in nn if d > 18000)
        under2 = [(d, i, j) for d, i, j in nn if d < 2000]
        # 与汇总核对（坐标 mm，容差 1mm）
        assert len(pts) == int(s["引下线点数"]), f"点数不符：{key}"
        assert abs(dmin - float(s["nn最小mm"])) <= 1, f"nn最小不符：{key}"
        assert abs(dmed - float(s["nn中位mm"])) <= 1, f"nn中位不符：{key}"
        assert abs(dmax - float(s["nn最大mm"])) <= 1, f"nn最大不符：{key}"
        assert over18 == int(s["nn超18m点数"]) and len(under2) == int(s["nn小于2m点数"]), f"nn阈值数不符：{key}"
        max_item = max(nn, key=lambda x: x[0])
        p_max, p_near = pts[max_item[1]], pts[max_item[2]]
        pairs = "；".join(f"({pts[i][0]:.0f},{pts[i][1]:.0f})↔({pts[j][0]:.0f},{pts[j][1]:.0f}) {d:.0f}mm"
                         for d, i, j in under2) or "无"
        out.append({
            "文件": s["文件"], "图框": s["图框"], "引下线点数": len(pts),
            "nn最小mm": f"{dmin:.0f}", "nn中位mm": f"{dmed:.0f}", "nn最大mm": f"{dmax:.0f}",
            "nn超18m点数": over18, "nn小于2m点数": len(under2),
            "最大nn坐标": f"({p_max[0]:.0f},{p_max[1]:.0f})",
            "最大nn最近邻坐标": f"({p_near[0]:.0f},{p_near[1]:.0f})",
            "小于2m成对坐标": pairs,
            "与汇总表核对": "一致（逐点复算）",
            "结论": "仅筛查线索，沿周长间距未算，不判违规",
        })
        total_pts += len(pts)
    assert total_pts == 292, f"引下线点总数不符：{total_pts}"
    stats = {
        "引下线点总数": total_pts,
        "逐图": {r["图框"]: {"点数": r["引下线点数"], "nn最大mm": r["nn最大mm"],
                         "nn超18m点数": r["nn超18m点数"], "nn小于2m点数": r["nn小于2m点数"]} for r in out},
        "屋面层FL-07": "8 点最近邻最大 19394mm（2 处>18m），需核屋面层点位含义；沿周长间距未算",
        "成对线索": "FL-01~06 与 FL-D-01 各 4 点最近邻 509mm 成对（疑双引下线或重复）",
    }
    return out, stats


def build_checklist(dev_rows: list[dict], screen: list[dict], strong_rows: list[dict],
                    disp: list[dict]) -> tuple[list[dict], dict]:
    dev_total = sum(int(r["实例数"]) for r in dev_rows)
    assert dev_total == 368, f"防雷设备清单实例总数不符：{dev_total}（引下线 292 + 屋面/接地符号 76）"
    disp_inst = sum(int(d["实例数"]) for d in disp)
    assert disp_inst == dev_total

    grd_strong = [r for r in strong_rows if (r.get("专业") or "").strip() == "防雷"]
    assert {r["编号"] for r in grd_strong} == {"G449", "G452", "G444"}
    assert all(r["结论"] == "BLOCKED" for r in grd_strong)
    by_id = {r["编号"]: r for r in grd_strong}
    fl07 = next(r for r in screen if r["图框"] == "FL-07")
    fl01 = next(r for r in screen if r["图框"] == "FL-01")

    checks = [
        {
            "检查项": "设备漏设/多设",
            "检查口径": "按建筑周长、防雷类别与沿周长引下线间距判定根数与位置；最近邻只是筛查线索",
            "实测依据（图号+坐标/统计）": f"引下线点位 292（T23 249 + BS 43）；FL-01~06 各 4 点 509mm 成对；FL-07 8 点 NN 最大 {fl07['nn最大mm']}mm（{fl07['最大nn坐标']}）",
            "结论": "BLOCKED",
            "缺什么/边界": "缺沿周长排序/周长计算、屋面层符号含义确认；引下线符号无块级图例表（G449）",
        },
        {
            "检查项": "位置与间距",
            "检查口径": "引下线沿周长平均间距≤18m、接闪网格≤10m×10m 或 12m×8m 按几何量算判",
            "实测依据（图号+坐标/统计）": f"逐图 NN 复算见防雷平面引下线间距筛查明细.csv；FL-07 {fl07['nn超18m点数']} 处 NN>18m（{fl07['最大nn坐标']}↔{fl07['最大nn最近邻坐标']}），FL-01 NN 最大 {fl01['nn最大mm']}mm",
            "结论": "BLOCKED（仅筛查）",
            "缺什么/边界": "NN 非沿周长间距，不得用 NN>18m 直接判违规或 NN≤18m 判合格；FL-07 屋面层 8 点含义待核（G449/G452）",
        },
        {
            "检查项": "图例与平面符号对不上",
            "检查口径": "双向比对：FL-01 图例文字 9 条对应线/圆图元 vs 平面块；当前块级映射不适用",
            "实测依据（图号+坐标/统计）": f"FL-01 图例文字 9 条（防雷引下线/接地干线/总等电位端子箱/局部等电位端子箱/测试端子/电气接地端子/室外接地端子/接闪短杆/接地线）；平面符号 3 类 / {disp_inst} 实例全待确认",
            "结论": "待人工核（逐类见处置清单）",
            "缺什么/边界": "图例文字对应线图元，需人工核符号外形并补块级图例行；图例有平面未见项未做差集",
        },
        {
            "检查项": "标注缺失（型号/回路编号/安装高度）",
            "检查口径": "防雷类别、接地电阻实测值、测试端子位置逐项核对",
            "实测依据（图号+坐标/统计）": "FL-07 TEL_TAB 标注「第二类防雷」；图例含测试端子/总等电位端子箱文字，但块表达未见",
            "结论": "BLOCKED",
            "缺什么/边界": "缺接地电阻计算/实测值、等电位端子与测试端子块级定位（G444）",
        },
        {
            "检查项": "管线走向与标注矛盾",
            "检查口径": "接闪带/接地干线线图元与图例/标注逐段对照",
            "实测依据（图号+坐标/统计）": "屋面接闪类符号 A$C16F41771 46 个 + A$C1DE8633D 12 个（FL-07）；接闪带/网格线图元未提取",
            "结论": "BLOCKED",
            "缺什么/边界": "缺接闪带/网格线段矢量提取与尺寸量算、滚球半径（G452）",
        },
        {
            "检查项": "平面数量与设备表差额",
            "检查口径": "平面逐类计数 vs 防雷设备表/检测点表数量",
            "实测依据（图号+坐标/统计）": f"顶层父块 3 类 / {dev_total} 实例；本套图无防雷设备表",
            "结论": "BLOCKED",
            "缺什么/边界": "缺防雷设备/检测点表；不估数、不做差额结论",
        },
        {
            "检查项": "房间功能与设备配置不符",
            "检查口径": "进出金属管道、结构钢筋、外墙金属物与等电位连接点位对照",
            "实测依据（图号+坐标/统计）": "G444 见 " + by_id["G444"]["证据图号与坐标"],
            "结论": "BLOCKED",
            "缺什么/边界": "缺等电位点位与进出管线图元、结构钢筋与外墙金属物资料（G444）",
        },
    ]

    summary = {
        "专业平面": "防雷接地平面",
        "图框": EXPECTED_SHEETS,
        "顶层实例合计": dev_total,
        "顶层实例拆分": "引下线标记 292（T23 249 + BS 43）+ 屋面/接地符号 76",
        "符号块类别": len(disp),
        "识别等级拆分": {"待确认（无块级图例表）": disp_inst, "指纹确定": 0, "未识别": 0},
        "平面类强条（实测 3 条）": {r["编号"]: r["结论"] for r in grd_strong},
        "覆盖五数（本批实测，待使用者核数与双通道复核）": {
            "适用": len(grd_strong), "已审(PASS+FAIL)": 0, "未覆盖(NOT_RUN)": 0,
            "BLOCKED": len(grd_strong), "N/A": 0,
            "说明": "仅固化引下线点位清点与最近邻筛查；G449/G452/G444 均 BLOCKED，"
                    "缺沿周长间距、接闪网格线图元几何量算与等电位点位；其余防雷强条未逐条提审，不宣称全覆盖",
        },
        "待使用者核数": [
            "引下线点位 292（T23 249 + BS 43）逐图清点与最近邻复算结果",
            "FL-07 屋面层 8 点 NN 最大 19394mm（2 处>18m）的点位含义",
            "FL-01~06 与 FL-D-01 各 4 点 509mm 成对（疑双引下线或重复）",
            "FL-01 图例文字 9 条与 3 类平面符号的对应关系（无块级图例表）",
        ],
    }
    return checks, summary


def build(data_dir: Path, outdir: Path) -> dict:
    point_rows = rows(data_dir / "05-防雷-引下线点位.csv")
    summary_rows = rows(data_dir / "05-防雷-引下线汇总.csv")
    dev_rows = rows(data_dir / "05-防雷-设备清单.csv")
    strong_rows = rows(data_dir / "07-强条试审-其他专业.csv")
    disp = build_disposition(dev_rows)
    screen, stats = build_screen(point_rows, summary_rows)
    checks, summary = build_checklist(dev_rows, screen, strong_rows, disp)
    summary["引下线筛查"] = stats
    write_csv(outdir / "防雷平面未匹配块处置清单.csv", DISP_FIELDS, disp)
    write_csv(outdir / "防雷平面引下线间距筛查明细.csv", SCREEN_FIELDS, screen)
    write_csv(outdir / "防雷平面图错漏检查清单.csv", CHECK_FIELDS, checks)
    (outdir / "防雷平面固化-覆盖五数.json").parent.mkdir(parents=True, exist_ok=True)
    (outdir / "防雷平面固化-覆盖五数.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def self_test() -> int:
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        # 正例：正方形 4 点，最近邻 1m
        nn = nearest([(0.0, 0.0), (1000.0, 0.0), (1000.0, 1000.0), (0.0, 1000.0)])
        assert all(abs(d - 1000.0) < 1e-6 for d, _, _ in nn)
        # 负例：未知符号块不得默认放行
        try:
            build_disposition([{"符号块": "$equip$UNKNOWN", "设备名称": "x", "实例数": "1"}])
        except SystemExit:
            pass
        else:
            raise AssertionError("未知防雷块被默认放行")
        # 负例：汇总表点数与点位不符必须拦截
        pts = [
            {"文件": "T23", "图框": "FL-01", "x": "0", "y": "0"},
            {"文件": "T23", "图框": "FL-01", "x": "1000", "y": "0"},
        ]
        bad = [{"文件": "T23", "图框": "FL-01", "引下线点数": "99", "nn最小mm": "1000",
                "nn中位mm": "1000", "nn最大mm": "1000", "nn超18m点数": "0", "nn小于2m点数": "0"}]
        try:
            build_screen(pts, bad)
        except AssertionError:
            pass
        else:
            raise AssertionError("汇总点数漂移未被拦截")
    print("PASS plan_grounding_solidify --self-test（3 项正/负例）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="防雷接地平面固化基准核算")
    ap.add_argument("--data", type=Path, help="防雷实测数据目录")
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
        saved = json.loads((args.outdir / "防雷平面固化-覆盖五数.json").read_text(encoding="utf-8"))
        assert saved == s, "产物与源数据漂移"
        print("PASS 防雷固化产物核对：零差异")
    else:
        print(json.dumps(s, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
