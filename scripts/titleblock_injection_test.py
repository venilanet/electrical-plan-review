#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图签字段补全注入测试（阶段 2 注册表扩展验收）。

用真实图框（如 3#电气.dwg 的 10 框块属性）做基线与四例注入：
1. 改工程名称 → 全套图签字段不一致（确定异常，带坐标）
2. 改设计号   → 全套图签字段不一致（确定异常，带坐标）
3. 删签字栏   → 签字栏缺签（待人工，对应六态 BLOCKED，不自动判 FAIL）
4. 版次冲突   → 版次与版本记录表冲突（确定异常）

「基线误报 0」口径：基线中扩展五项核对的确定异常 = 0；且每例注入相对基线的
新增异常仅限该注入预期类型（其他类型零新增）。基线既有的疑似/待人工
（版次空缺、签字栏缺签）与既有三源核对（如缺页）按规则如实保留，不算误报。

用法：
  python scripts/titleblock_injection_test.py --data <真图验证目录> --out <报告目录>
  python scripts/titleblock_injection_test.py --self-test
"""
from __future__ import annotations

import argparse
import copy
import csv
import json
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import register_ledger as rl  # noqa: E402

EXPECTED = {
    "改工程名称": {"全套图签字段不一致"},
    "改设计号": {"全套图签字段不一致"},
    "删签字栏": {"签字栏缺签"},
    "版次冲突": {"版次与版本记录表冲突", "版次与目录版次不一致"},
}
EXT_TYPES = {
    "全套图签字段不一致", "版次空缺", "版次与版本记录表冲突", "版次与目录版次不一致",
    "签字栏缺签", "日期晚于审图日期", "日期与版本记录矛盾", "设计阶段与图纸内容疑似不符",
}
SIGN_KEYS = ("审定", "审核", "项目负责人", "专业负责人", "校审", "设计")


def _load_anoms(p: Path) -> list[dict]:
    with p.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _sig(a: dict) -> tuple[str, str, str, str]:
    return (a["异常类型"], a["异常状态"], a["关联drawing_id"], a["描述"])


def _run_case(data: Path, work: Path, instances: list[dict], tag: str) -> tuple[dict, list[dict]]:
    case = work / tag
    case.mkdir(parents=True, exist_ok=True)
    shutil.copy2(data / "texts.json", case / "texts.json")
    shutil.copy2(data / "01-图框清单.csv", case / "01-图框清单.csv")
    (case / "instances.json").write_text(
        json.dumps({"instances": instances}, ensure_ascii=False), encoding="utf-8")
    (case / "3#电气.dwg").write_text("mock dwg", encoding="utf-8")
    mf = {
        "project": f"injection-{tag}",
        "review_date": "2026-12-24",
        "items": [{
            "file_name": "3#电气.dwg", "source_file": "3#电气.dwg",
            "discipline": "电气", "instances": "instances.json",
            "texts": "texts.json", "dno_layer": "PUB_TITLE",
            "frame_blocks": ["A1", "A3目录"], "frames_csv": "01-图框清单.csv",
        }],
    }
    mp = case / "manifest.json"
    mp.write_text(json.dumps(mf, ensure_ascii=False, indent=1), encoding="utf-8")
    stats = rl.build(mp, case)
    return stats, _load_anoms(case / "异常清单.csv")


def _titleblock_instances(instances: list[dict]) -> list[dict]:
    return [x for x in instances if isinstance(x.get("attribs"), dict)
            and ("设计号" in x["attribs"] or "版日01" in x["attribs"])]


def run(data: Path, out: Path) -> dict:
    base_inst = json.loads((data / "instances.json").read_text(encoding="utf-8"))["instances"]
    tbs = _titleblock_instances(base_inst)
    assert len(tbs) >= 4, f"真图图签块不足 4 个：{len(tbs)}"

    report: dict = {
        "真图目录": str(data).replace("\\", "/"),
        "图签块数": len(tbs),
        "基线误报口径": "基线扩展五项核对确定异常=0；每例注入新增异常仅限预期类型，其他类型零新增",
        "基线": {}, "注入": {}, "结论": "",
    }
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        b_stats, b_anoms = _run_case(data, work, base_inst, "baseline")
        b_ext_det = [a for a in b_anoms if a["异常类型"] in EXT_TYPES and a["异常状态"] == "确定异常"]
        b_sig = {_sig(a) for a in b_anoms}
        report["基线"] = {
            "图框数": b_stats["图框识别数"],
            "异常状态分布": b_stats["异常状态分布"],
            "异常类型分布": b_stats["异常类型分布"],
            "扩展五项核对确定异常": len(b_ext_det),
        }

        all_ok = len(b_ext_det) == 0
        for name, expect in EXPECTED.items():
            inst = copy.deepcopy(base_inst)
            tb = _titleblock_instances(inst)
            n = 0
            if name in ("改工程名称", "改设计号"):
                tb[0]["attribs"]["工程名称" if name == "改工程名称" else "设计号"] = f"注入-{name}"
            elif name == "删签字栏":
                for k in SIGN_KEYS:
                    tb[1]["attribs"][k] = ""
                n = 1
            elif name == "版次冲突":
                a = tb[2]["attribs"]
                a["版次"] = "B"
                a["版次01"] = "A"
                a["版日01"] = "2026.12.01"
                n = 2
            st, anoms = _run_case(data, work, inst, name)
            sigs = {_sig(a) for a in anoms}
            added = [a for a in anoms if _sig(a) not in b_sig]
            added_types = {a["异常类型"] for a in added}
            hit = expect & added_types
            unexpected = added_types - expect
            ok = bool(hit) and not unexpected
            if name == "删签字栏":
                ok = ok and all(a["异常状态"] == "待人工" and a["对应六态"] == "BLOCKED"
                                for a in added if a["异常类型"] == "签字栏缺签")
            if name in ("改工程名称", "改设计号"):
                ok = ok and any(a["描述"].startswith(
                    "工程名称" if name == "改工程名称" else "设计号") for a in added)
            all_ok = all_ok and ok
            report["注入"][name] = {
                "注入位置": f"图签块序号 {n + 1}",
                "期望类型": sorted(expect),
                "检出类型": sorted(added_types),
                "新增异常数": len(added),
                "非预期新增": sorted(unexpected),
                "判定": "PASS" if ok else "FAIL",
                "新增明细": [
                    {"异常类型": a["异常类型"], "异常状态": a["异常状态"],
                     "对应六态": a["对应六态"], "关联drawing_id": a["关联drawing_id"],
                     "坐标或位置": a["坐标或位置"], "描述": a["描述"]}
                    for a in added
                ],
            }
    report["结论"] = "全部通过" if all_ok else "存在失败项"
    out.mkdir(parents=True, exist_ok=True)
    (out / "注入测试报告.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    lines = [
        "# 图签字段补全注入测试报告（脱敏）", "",
        "真图：" + report["真图目录"], f"图签块：{report['图签块数']}", "",
        report["基线误报口径"], "",
        f"基线：图框 {report['基线']['图框数']}，扩展五项核对确定异常 "
        f"{report['基线']['扩展五项核对确定异常']}，异常分布 {report['基线']['异常状态分布']}", "",
        "| 注入例 | 期望 | 检出新增 | 非预期新增 | 判定 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for k, v in report["注入"].items():
        lines.append(f"| {k} | {'、'.join(v['期望类型'])} | {'、'.join(v['检出类型']) or '无'} "
                     f"| {'、'.join(v['非预期新增']) or '0'} | {v['判定']} |")
    lines += ["", "结论：" + report["结论"], ""]
    (out / "注入测试报告.md").write_text("\n".join(lines), encoding="utf-8")
    return report


def self_test() -> int:
    """合成夹具自测五项核对的正反例（不依赖真图）。"""
    from datetime import date
    rec = {
        "drawing_id": "D001", "文件名": "A.dwg", "图框序号": 1, "坐标范围": "0,0,100,100",
        "图号": "DS-01", "图名": "平面图", "建设单位": "甲方", "工程名称": "工程A",
        "设计号": "26-01", "子项号": "01-S", "设计阶段": "电气施工图", "版本日期": "2026.12",
        "版次": "A", "_version_rows": [{"版次": "A", "日期_版日": "2026.12.01"}],
        "_frame_texts": [{"text": "照明平面图"}],
    }
    for k in rl.et.SIGN_SIX:
        rec[f"签字状态_{k}"] = rl.et.SIGN_STATUS
    anoms: list[dict] = []

    def add_anom(typ, status, desc, basis, r=None, pos="", suggest="", related=""):
        anoms.append({"异常类型": typ, "异常状态": status, "描述": desc})
        return f"EX-{len(anoms)}"

    rl.check_titleblock_extended([rec], [], add_anom, review_date=date(2026, 12, 24))
    assert not anoms, anoms

    bad = copy.deepcopy(rec)
    bad["工程名称"] = "工程B"
    bad["版次"] = "B"
    for k in rl.et.SIGN_SIX:
        bad[f"签字状态_{k}"] = rl.et.SIGN_ABSENT
    bad["版本日期"] = "2027.01"
    bad["设计阶段"] = "装修电气施工图"
    bad["_frame_texts"] = [{"text": "基础接地及柱内主筋预埋"}]
    anoms.clear()
    rl.check_titleblock_extended([rec, bad], [], add_anom, review_date=date(2026, 12, 24))
    types = {a["异常类型"] for a in anoms}
    for t in ("全套图签字段不一致", "版次与版本记录表冲突", "签字栏缺签",
              "日期晚于审图日期", "设计阶段与图纸内容疑似不符"):
        assert t in types, (t, types)
    assert all(a["异常状态"] != "确定异常" or a["异常类型"] in
               ("全套图签字段不一致", "版次与版本记录表冲突") for a in anoms)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="图签字段补全注入测试")
    ap.add_argument("--data", type=Path, help="真图验证目录（含 instances.json/texts.json/01-图框清单.csv）")
    ap.add_argument("--out", type=Path, help="报告输出目录")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if not args.data or not args.out:
        ap.error("需 --data 与 --out")
    r = run(args.data, args.out)
    print("注入测试：" + r["结论"] + "；基线扩展确定异常 " +
          str(r["基线"]["扩展五项核对确定异常"]))
    for k, v in r["注入"].items():
        print(f"  {k}: {v['判定']}（新增 {v['新增异常数']} / 非预期 {len(v['非预期新增'])}）")
    return 0 if r["结论"] == "全部通过" else 1


if __name__ == "__main__":
    raise SystemExit(main())
