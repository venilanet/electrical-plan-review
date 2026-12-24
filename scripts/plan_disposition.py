#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段 6 前门槛：平面未匹配块处置清单（122 待确认 + 40 未识别）。

输入：plan_mapping.py 1.0.33 身份口径重跑产出的 02-平面未匹配块清单.csv
输出：references/data/平面未匹配块处置清单.csv + 处置汇总 JSON

口径（阶段 0 第 376 行、平面图审查.md 第七节）：
  - 122 个「待确认（几何相似，标注未核）」与 40 个「未识别」不长期挂待确认；
    逐类给出「人工核标注字母 / 补图例行后重判 / 计未覆盖」的处置动作与回填条件。
  - 人工核完前，全部计未覆盖（BLOCKED/NOT_RUN），不得判 PASS/FAIL；
    属性 A 自述只作旁注，不得作为设备身份依据；不得凭几何相似度 1.0 定名。
  - 复核结论/复核人/复核日期留空待使用者填写；复核后仍须把图例行（符号+标注字母+
    名称+参数+安装方式）补进图例表并重跑 plan_mapping.py，才提升识别等级。

用法：
  python scripts/plan_disposition.py --source <02-平面未匹配块清单.csv> --out <处置清单.csv>
  python scripts/plan_disposition.py --check --source <...> --out <...>
  python scripts/plan_disposition.py --self-test
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE = ROOT / "references" / "data" / "平面未匹配块处置清单-源.csv"
DEFAULT_OUT = ROOT / "references" / "data" / "平面未匹配块处置清单.csv"
DEFAULT_SUMMARY = ROOT / "references" / "data" / "平面未匹配块处置汇总.json"

# 逐类处置动作：只写「怎么核」，不替使用者定名、不把属性A当身份依据
ACTIONS = {
    "$equip$00002771": (
        "人工核标注字母/图例符号",
        "同块 60 实例属性A自述分属「防火门监控模块」与「电动闭门器」两类，几何指纹与接线端子箱相似度 1.000 无法区分；"
        "逐实例核邻近标注字母与图例符号外形后按图例行拆分，无标注字母或图例未收录的整类计未覆盖。",
        "补入对应图例行（符号+标注字母+名称+安装方式）后重跑 plan_mapping.py",
    ),
    "$equip$00002773": (
        "人工核图例漏列/标注字母",
        "属性A自述「输入/输出模块」23 实例，几何与接线端子箱相似度 1.000；核图例表是否漏列该符号及实例旁标注字母，不得凭属性A定名。",
        "补图例行或明确计未覆盖后重跑 plan_mapping.py",
    ),
    "$equip$00002467": (
        "人工核图例漏列/标注字母",
        "属性A自述「模块箱」19 实例，几何与接线端子箱相似度 1.000；核图例表是否漏列及实例旁标注字母，不得凭属性A定名。",
        "补图例行或明确计未覆盖后重跑 plan_mapping.py",
    ),
    "$equip$00001413": (
        "人工核图例符号外形",
        "属性A自述「屏、台、箱、柜」5 实例，与图例「双电源自动切换箱」相似度 0.961（未达同形）；核图例符号外形与标注字母是否对应。",
        "图例确认对应行后重跑 plan_mapping.py；否则计未覆盖",
    ),
    "$equip$00001424": (
        "人工核同义/图例文字行",
        "属性A自述「事故照明配电箱」4 实例，与图例「应急照明配电箱」相似度 0.983；按图例文字行核对是否同义，不得仅凭属性A合并。",
        "图例确认对应行或补图例行后重跑 plan_mapping.py",
    ),
    "$equip$00002776": (
        "人工核图例漏列/标注字母",
        "属性A自述「短路隔离器」4 实例，几何与接线端子箱相似度 1.000；核图例表是否漏列及实例旁标注字母，不得凭属性A定名。",
        "补图例行或明确计未覆盖后重跑 plan_mapping.py",
    ),
    "$equip$00002912": (
        "人工核标注字母/分拆两类",
        "同块 4 实例属性A自述分属「电动排烟窗」与「应急动力配电箱」各 2，几何与双电源自动切换箱相似度 0.982；须按邻近标注字母与图例符号拆分。",
        "补两类图例行后重跑 plan_mapping.py；无标注的计未覆盖",
    ),
    "$equip$00001416": (
        "人工核同义/图例文字行",
        "属性A自述「电源自动切换箱」3 实例，与图例「双电源自动切换箱」相似度 0.982；核图例文字行是否同义，不得仅凭属性A合并。",
        "图例确认对应行或补图例行后重跑 plan_mapping.py",
    ),
    "$equip$00002621": (
        "计未覆盖＋补图例后重判",
        "34 实例属性A为空、最佳图例相似度 0.719（未识别），不猜类型；核对图面符号外形与邻近标注，补图例行后重判。",
        "补图例行（含标注字母）后重跑 plan_mapping.py；未补前计未覆盖",
    ),
    "DC": (
        "计未覆盖＋人工核代号",
        "2 实例属性A为空、无图例近邻（相似度 0.000）；核图面「DC」代号含义与对应图例行，不按代号猜设备类型。",
        "确认图例行后重跑 plan_mapping.py；未确认前计未覆盖",
    ),
    "*X621": (
        "计未覆盖＋人工核符号",
        "2 实例属性A为空、与声光警报器相似度 0.761（未识别）；核图面符号与邻近标注，补图例行后重判。",
        "确认图例行后重跑 plan_mapping.py；未确认前计未覆盖",
    ),
    "$equip$00002939": (
        "计未覆盖＋人工核符号",
        "2 实例属性A自述「多种电源配电箱」，最佳图例相似度 0.711（未识别）；核符号外形与图例漏列情况，不凭属性A定名。",
        "确认图例行后重跑 plan_mapping.py；未确认前计未覆盖",
    ),
}

OUT_FIELDS = [
    "专业平面", "平面块", "实例数", "属性A自述（旁注）", "最佳图例", "相似度",
    "原识别等级", "处置类别", "具体核验动作", "核前状态", "回填条件",
    "复核结论", "复核人", "复核日期", "依据来源",
]


def read_rows(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def build(source_rows: list[dict], profession: str = "火灾自动报警平面", source_name: str = "") -> list[dict]:
    out: list[dict] = []
    for r in source_rows:
        blk = (r.get("平面块") or "").strip()
        if blk not in ACTIONS:
            raise SystemExit(f"处置清单缺少该块的人工核验动作（不许默认放行）：{blk}")
        level = (r.get("识别等级") or "").strip()
        is_pending = level.startswith("待确认")
        if is_pending:
            cat_prefix = "待确认→"
        elif level == "未识别":
            cat_prefix = "未识别→"
        else:
            raise SystemExit(f"源清单识别等级不属于待确认/未识别：{blk} / {level}")
        action_cat, action, refill = ACTIONS[blk]
        out.append({
            "专业平面": profession,
            "平面块": blk,
            "实例数": int(str(r.get("实例数") or "0").strip()),
            "属性A自述（旁注）": (r.get("属性A自述") or "").strip(),
            "最佳图例": (r.get("最佳图例") or "").strip(),
            "相似度": (r.get("相似度") or "").strip(),
            "原识别等级": level,
            "处置类别": cat_prefix + action_cat,
            "具体核验动作": action,
            "核前状态": "未覆盖（不得判 PASS/FAIL）",
            "回填条件": refill,
            "复核结论": "",
            "复核人": "",
            "复核日期": "",
            "依据来源": source_name or "02-平面未匹配块清单.csv",
        })
    return out


def summarize(rows: list[dict]) -> dict:
    by_level: dict[str, dict] = defaultdict(lambda: {"种数": 0, "实例数": 0})
    for r in rows:
        key = "待确认" if r["原识别等级"].startswith("待确认") else "未识别"
        by_level[key]["种数"] += 1
        by_level[key]["实例数"] += int(r["实例数"])
    return {
        "总种数": len(rows),
        "总实例数": sum(int(r["实例数"]) for r in rows),
        "分组": dict(by_level),
        "核前状态": "全部未覆盖；完成后须补图例行并重跑 plan_mapping.py 才可提升识别等级",
    }


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=OUT_FIELDS)
        w.writeheader()
        w.writerows(rows)


def check(out_path: Path, summary_path: Path, expected: dict | None = None) -> int:
    rows = read_rows(out_path)
    s = summarize(rows)
    ok = True
    if s["总种数"] != 12 or s["总实例数"] != 162:
        print(f"FAIL 总数不符：{s['总种数']} 种 / {s['总实例数']} 实例（应 12 种 / 162）", file=sys.stderr)
        ok = False
    if s["分组"].get("待确认") != {"种数": 8, "实例数": 122}:
        print(f"FAIL 待确认分组不符：{s['分组'].get('待确认')}（应 8 种 / 122）", file=sys.stderr)
        ok = False
    if s["分组"].get("未识别") != {"种数": 4, "实例数": 40}:
        print(f"FAIL 未识别分组不符：{s['分组'].get('未识别')}（应 4 种 / 40）", file=sys.stderr)
        ok = False
    for r in rows:
        if not r.get("处置类别") or not r.get("具体核验动作") or not r.get("回填条件"):
            print(f"FAIL 处置字段缺失：{r.get('平面块')}", file=sys.stderr)
            ok = False
        if "未覆盖" not in r.get("核前状态", ""):
            print(f"FAIL 核前状态未标未覆盖：{r.get('平面块')}", file=sys.stderr)
            ok = False
    if expected and s != expected:
        print("FAIL 处置汇总与源数据不一致", file=sys.stderr)
        ok = False
    if summary_path.is_file():
        saved = json.loads(summary_path.read_text(encoding="utf-8"))
        if saved != s:
            print("FAIL 处置汇总 JSON 与清单不一致", file=sys.stderr)
            ok = False
    print(f"{'PASS' if ok else 'FAIL'} 处置清单校验：{s['总种数']} 种 / {s['总实例数']} 实例，"
          f"待确认 {s['分组'].get('待确认')}，未识别 {s['分组'].get('未识别')}")
    return 0 if ok else 1


def self_test() -> int:
    import tempfile

    sample = [
        {"平面块": "$equip$00002771", "实例数": "60", "属性A自述": "防火门监控模块×40 / 电动闭门器×20",
         "最佳图例": "接线端子箱", "相似度": "1.0", "识别等级": "待确认（几何相似，标注未核）"},
        {"平面块": "$equip$00002621", "实例数": "34", "属性A自述": "(空)×34",
         "最佳图例": "水流指示器", "相似度": "0.719", "识别等级": "未识别"},
    ]
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "d.csv"
        sm = Path(td) / "s.json"
        write_csv(out, build(sample, source_name="self-test"))
        sm.write_text(json.dumps(summarize(build(sample)), ensure_ascii=False, indent=2), encoding="utf-8")
        rows = read_rows(out)
        assert len(rows) == 2 and sum(int(r["实例数"]) for r in rows) == 94
        assert "分属" in rows[0]["具体核验动作"] and "不猜" in rows[1]["具体核验动作"]
        # 负例 1：未知块不得默认放行
        try:
            build([{"平面块": "$equip$UNKNOWN", "实例数": "1", "识别等级": "未识别"}])
        except SystemExit:
            pass
        else:
            raise AssertionError("未知块被静默放行")
        # 负例 2：核前状态被改成可判定时必须被拦截
        rows[0]["核前状态"] = "PASS"
        with open(out, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=OUT_FIELDS)
            w.writeheader()
            w.writerows(rows)
        rc = check(out, sm)
        assert rc == 1, "核前状态被违规改动却未拦截"
    print("PASS plan_disposition --self-test（3 项负例/正例）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="阶段6前：122待确认/40未识别处置清单")
    ap.add_argument("--source", type=Path, default=None, help="plan_mapping 1.0.33 未匹配块清单 CSV")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--summary", type=Path, default=DEFAULT_SUMMARY)
    ap.add_argument("--check", action="store_true", help="只校验现有处置清单")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()

    if args.self_test:
        return self_test()
    if args.check:
        return check(args.out, args.summary)

    src = args.source or DEFAULT_SOURCE
    if not src.is_file():
        print(f"错误：找不到源清单 {src}", file=sys.stderr)
        return 2
    rows = build(read_rows(src), source_name=src.name)
    write_csv(args.out, rows)
    s = summarize(rows)
    args.summary.parent.mkdir(parents=True, exist_ok=True)
    args.summary.write_text(json.dumps(s, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(s, ensure_ascii=False, indent=2))
    return check(args.out, args.summary, expected=s)


if __name__ == "__main__":
    raise SystemExit(main())
