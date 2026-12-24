#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""逐图平面清点（未建立指纹映射前的确定性事实层）。

对拼版或新项目平面图，在 plan_legend / plan_mapping 指纹映射未建立前，
只输出确定性清点事实：每框图号/图名、顶层块实例数、块名种数、顶层文字数、
属性块数、以及按阶段 6 纪律的识别状态（全部待确认，平面类强条计未覆盖 NOT_RUN）。
不按块名猜设备身份、不判 PASS/FAIL、不编造图例映射。

用法：
  python scripts/plan_sheet_inventory.py --instances <instances.json> --texts <texts.json> \
      --frames <01-图框清单.csv> --out <dir>
  python scripts/plan_sheet_inventory.py --self-test
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

FIELDS = ["图号", "图名", "顶层块实例", "块名种数", "带属性块", "顶层文字片段",
          "识别等级", "待确认实例", "未识别实例", "平面类强条结论", "证据说明"]


def load_json(path: Path) -> list[dict]:
    d = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(d, dict):
        for k in ("instances", "texts"):
            if k in d and isinstance(d[k], list):
                return d[k]
    raise SystemExit(f"JSON 结构不符：{path}")


def build(instances: list[dict], texts: list[dict], frames: list[dict]) -> tuple[list[dict], dict]:
    rows = []
    for fr in frames:
        x0, y0, x1, y1 = map(float, (fr["xmin"], fr["ymin"], fr["xmax"], fr["ymax"]))
        fi = [x for x in instances
              if len(x.get("insert_handle_path") or []) <= 1
              and x0 <= float(x["x"]) <= x1 and y0 <= float(x["y"]) <= y1]
        ft = [t for t in texts if x0 <= float(t["x"]) <= x1 and y0 <= float(t["y"]) <= y1]
        is_plan = "平面图" in (fr.get("图名") or "")
        names = Counter(x.get("block_name", "") for x in fi)
        rows.append(dict(
            图号=fr["图号"], 图名=fr["图名"], 顶层块实例=len(fi), 块名种数=len(names),
            带属性块=sum(1 for x in fi if x.get("attribs")), 顶层文字片段=len(ft),
            识别等级="未做指纹映射（全部待确认）" if is_plan else "非平面图",
            待确认实例=len(fi) if is_plan else 0, 未识别实例=0,
            平面类强条结论="未覆盖 NOT_RUN（待补图例指纹与视觉复核）" if is_plan else "N/A（非平面图）",
            证据说明=f"图框坐标={round(x0)},{round(y0)},{round(x1)},{round(y1)}；"
                     + ("按阶段 6 纪律：无指纹映射不得按块名猜身份，不判 PASS/FAIL"
                        if is_plan else "仅清点不计平面覆盖"),
        ))
    plans = [r for r in rows if r["待确认实例"] or r["识别等级"].startswith("未做")]
    st = {
        "图框总数": len(rows), "平面图数": len(plans),
        "平面图顶层块实例": sum(r["顶层块实例"] for r in plans),
        "平面图待确认实例": sum(r["待确认实例"] for r in plans),
        "指纹确定实例": 0, "平面类强条已审(PASS+FAIL)": 0,
        "平面类强条未覆盖(NOT_RUN)": "按适用清单中证据类型含平面图元的条数计（见台账）",
        "边界": "本轮只做平面清点，未建立图例指纹与视觉双通道，不判平面类强条 PASS/FAIL",
    }
    return rows, st


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def main() -> int:
    ap = argparse.ArgumentParser(description="逐图平面清点（确定性事实层）")
    ap.add_argument("--instances", type=Path)
    ap.add_argument("--texts", type=Path)
    ap.add_argument("--frames", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        ins = [{"block_name": "B1", "x": 50, "y": 50, "insert_handle_path": ["1"], "attribs": {"A": "x"}},
               {"block_name": "B2", "x": 60, "y": 50, "insert_handle_path": ["2"], "attribs": {}}]
        tx = [{"text": "说明", "x": 80, "y": 80}]
        fr = [{"图号": "D-01", "图名": "照明平面图", "xmin": "0", "ymin": "0", "xmax": "100", "ymax": "100"},
              {"图号": "D-XT1", "图名": "配电系统图一", "xmin": "200", "ymin": "0", "xmax": "300", "ymax": "100"}]
        rows, st = build(ins, tx, fr)
        assert rows[0]["顶层块实例"] == 2 and rows[0]["待确认实例"] == 2 and st["平面图数"] == 1, st
        assert rows[1]["平面类强条结论"].startswith("N/A"), rows[1]
        print("plan_sheet_inventory.py --self-test OK（逐图清点、未映射不判 PASS/FAIL）")
        return 0
    if not (args.instances and args.texts and args.frames and args.out):
        ap.error("需 --instances --texts --frames --out 或 --self-test")
    rows, st = build(load_json(args.instances), load_json(args.texts),
                     [dict(r) for r in csv.DictReader(args.frames.open(encoding="utf-8-sig", newline=""))])
    write_csv(args.out / "平面清点-逐图.csv", rows)
    (args.out / "平面清点-统计.json").write_text(
        json.dumps(st, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"平面清点 {st['图框总数']} 框 / 平面图 {st['平面图数']} 张 / 待确认 {st['平面图待确认实例']} 实例")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
