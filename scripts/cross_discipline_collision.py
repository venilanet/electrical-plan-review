#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段 6：跨专业对撞表（统一编号去重，不直接归责）。

借鉴 drawing-review-cn 对撞表（A3/A4/A6/A7/A9/A12/A13/A14/A17/A18/A19）与既有
E01~E08 接口、X01~X12 跨图纸关联，按电气实际增删合并为一张 CD-01~CD-16 对撞表；
实体关系链（配电箱↔回路↔电缆↔设备↔平面位置）与同设备多图一致性由
references/配电箱深度审查/03-跨图纸关联.md（X01~X12）与 scripts/panel_topology.py 承接，
本表不重复建第二套关系链，只做跨专业对撞与统一编号去重。

口径：
  - 责任栏只写「谁提条件、谁落实」，不直接归责；确认不了标 BLOCKED/待确认。
  - 未提供他专业资料 → BLOCKED，写明缺什么；不得标 PASS。
  - 命中项必须有证据位置（图号+坐标）与唯一问题编号；同一问题编号只出一条意见。
  - 非电气主导项在文档中列明，不进电气意见单。

用法：
  python scripts/cross_discipline_collision.py --out references/data/跨专业对撞表-基准.csv
  python scripts/cross_discipline_collision.py --records <核填.csv> --out <汇总.csv> --check
  python scripts/cross_discipline_collision.py --self-test
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "references" / "data" / "跨专业对撞表-基准.csv"

FIELDS = ["统一编号", "对撞主题", "关联专业", "既有映射", "责任界面（谁提条件/谁落实）",
          "所需双方资料", "状态", "缺什么/边界", "证据位置（图号+坐标）", "问题编号", "裁决记录"]
BLAME_WORDS = ("设计错误", "的责任", "归责于", "过错")

# (统一编号, 主题, 关联专业, 既有映射, 责任界面, 所需资料, 缺什么/边界)
ITEMS = [
    ("CD-01", "用电点与建筑房间/部位归属", "建筑", "E01;A4;A7;G508;G122",
     "建筑提闭合房间边界与功能表，电气按房间核布点与配电箱位置；不直接归责",
     "建筑平面（闭合房间边界）、房间功能表、照明/配电平面",
     "缺闭合房间边界与部位归属规则；仅有房间名标签不能判部位已设"),
    ("CD-02", "设备用房位置尺寸/门槛防水", "建筑;结构", "E01;A7",
     "建筑提设备用房位置尺寸与防水，电气提设备布置与通道条件",
     "建筑设备用房平面、变配电室/消防控制室平面",
     "缺建筑设备用房图，无法核变配电室抬高与消防控制室位置"),
    ("CD-03", "接地与结构钢筋/桩基承台连接", "结构", "E02;A3;A6;G449;G452",
     "结构提可利用钢筋、承台与柱筋连接条件，电气提引下线/接地/等电位点位",
     "结构基础接地与柱筋图、防雷接地平面",
     "缺结构钢筋与基础接地资料；接闪网格为线图元，未能量算"),
    ("CD-04", "预留洞/套管与穿楼板防火封堵", "结构;给排水;暖通", "E02;E03;A6",
     "各专业提洞口与套管条件，电气核套管规格与防火封堵做法",
     "洞口/套管汇总表、结构留洞图、防火封堵说明",
     "缺洞口套管汇总表，无法逐处比对"),
    ("CD-05", "消防设备与暖通排烟联动", "暖通;消防", "E04;E06;E06-01..06",
     "暖通提防排烟设备与控制要求，电气落实供电、末端切换与联动反馈",
     "暖通防排烟系统与设备表、火报联动控制表、配电箱系统图",
     "缺暖通设备表与联动控制表；因果矩阵需按项目实核，不套模板"),
    ("CD-06", "消防水泵/液位/水流指示信号与供电", "给排水", "E03;E06",
     "给排水提水泵、水池液位与水流指示信号，电气落实供电与反馈",
     "给排水消防泵/水池图纸、配电箱系统图、火报联动表",
     "缺给排水消防泵与液位资料，无法核切非范围与反馈闭环"),
    ("CD-07", "消防设备→末级配电箱对应", "消防;暖通;给排水;电梯", "E06;G015;X10",
     "各设备专业提消防设备清单，电气核末级箱与自动切换",
     "消防设备清单、配电箱系统图与配电平面",
     "缺消防设备清单与末级箱对应关系；不得凭箱型推定"),
    ("CD-08", "电梯消防迫降/双电源/井道照明", "电梯", "E05;E06-02",
     "电梯提控制与电源要求，电气落实双电源与迫降反馈",
     "电梯提资、配电箱系统图、火报联动表",
     "缺电梯提资，无法核迫降反馈与机房双电源"),
    ("CD-09", "弱电点位与装修/末端面板对位", "装修;建筑", "E01;A17",
     "装修提点位与面板样式，弱电落实预埋与管线",
     "装修点位图与材料表、弱电预埋管平面",
     "缺装修点位图；弱电平面无图例表，设备身份全为待确认/未识别"),
    ("CD-10", "强弱电桥架/线槽叠合与间距", "暖通;给排水;装修", "G078;A9",
     "电气提桥架路由，各专业避让并核叠合间距",
     "强电桥架平面、弱电线槽平面、综合管线图",
     "缺强电桥架路由与综合管线图，弱电平面无法单独判叠合"),
    ("CD-11", "导管壁厚/管型等级", "建筑;装修;消防", "G083;G085",
     "电气提敷设方式与管型，土建/装修核壁厚与耐火等级",
     "电气平面管槽标注、设计说明、装修做法",
     "管槽标注仅管径/根数/敷设，无壁厚与重型等级"),
    ("CD-12", "桥架/导管路径与变形缝补偿", "结构;建筑", "A3;A6;G031",
     "结构提变形缝位置，电气核穿越处补偿装置",
     "结构变形缝图、桥架/导管路径线图元",
     "缺变形缝边界与桥架/导管路径线图元；文字检索「变形缝/后浇带」0 条"),
    ("CD-13", "人防与平时系统转换/人防套管", "人防;建筑", "A7",
     "人防提战时工况与防护要求，电气落实转换与套管",
     "人防平面图、人防电气说明、战时/平时系统图",
     "本套图无独立人防电气平面，计未覆盖（NOT_RUN），不得拿通用说明文字冒充"),
    ("CD-14", "屋面设备基础/防雷接闪与引下线间距", "结构;建筑;暖通", "E02;A7;G449;G452",
     "结构提屋面基础与避雷网格条件，电气提接闪/引下线点位与间距",
     "屋面结构图、防雷接地平面、屋面设备布置",
     "屋面引下线最近邻最大 19.39m（2 处>18m）与成对 0.509m 为筛查线索；缺沿周长排序与屋面点位含义确认"),
    ("CD-15", "室外管线/亮化界面与分期衔接", "室外;景观;建筑", "A16;A18;A19;E08",
     "室外管网与景观提路由及分期界面，电气核室外电缆与泛光照明",
     "室外综合管线图、泛光照明平面、分期界面说明",
     "缺室外综合管线与分期资料；光伏/充电按 E08 另核"),
    ("CD-16", "图纸集组织/版本签章/图签目录闭环", "全专业", "A12;A13;A14;E08接口数据闭环",
     "各图纸自洽，由 drawing-register 统一核目录/图号/图签闭环；不直接归责",
     "图纸目录、图签、版本说明",
     "由图纸注册模块承接，本表只登记映射，不重复出单"),
]


def base_rows() -> list[dict]:
    return [{
        "统一编号": cid, "对撞主题": topic, "关联专业": disc, "既有映射": legacy,
        "责任界面（谁提条件/谁落实）": duty, "所需双方资料": need,
        "状态": "BLOCKED" if cid != "CD-16" else "由图纸注册承接",
        "缺什么/边界": gap, "证据位置（图号+坐标）": "", "问题编号": "", "裁决记录": "",
    } for cid, topic, disc, legacy, duty, need, gap in ITEMS]


def check(rows: list[dict]) -> int:
    ok = True
    ids = [r["统一编号"] for r in rows]
    if len(ids) != len(set(ids)) or set(ids) != {x[0] for x in ITEMS}:
        print("FAIL 统一编号重复或缺失", file=sys.stderr)
        ok = False
    pid = [r["问题编号"].strip() for r in rows if r.get("问题编号", "").strip()]
    dup = [k for k, v in Counter(pid).items() if v > 1]
    if dup:
        print(f"FAIL 同一问题编号被多项引用（未去重）：{dup}", file=sys.stderr)
        ok = False
    for r in rows:
        duty = r.get("责任界面（谁提条件/谁落实）", "")
        if any(w in duty for w in BLAME_WORDS):
            print(f"FAIL 责任栏出现直接归责措辞：{r['统一编号']}", file=sys.stderr)
            ok = False
        if r.get("状态") == "命中" or r.get("裁决记录", "").startswith("命中"):
            if not r.get("证据位置（图号+坐标）", "").strip() or not r.get("问题编号", "").strip():
                print(f"FAIL 命中项缺图号+坐标或问题编号：{r['统一编号']}", file=sys.stderr)
                ok = False
        if r.get("状态") == "PASS":
            print(f"FAIL 对撞表不得出现 PASS：{r['统一编号']}", file=sys.stderr)
            ok = False
    print(f"{'PASS' if ok else 'FAIL'} 跨专业对撞表校验：{len(rows)} 项，去重问题编号 {len(set(pid))} 个")
    return 0 if ok else 1


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def merge_records(rows: list[dict], records: list[dict]) -> list[dict]:
    by_id = {r["统一编号"]: r for r in rows}
    for rec in records:
        cid = (rec.get("统一编号") or "").strip()
        if cid not in by_id:
            raise SystemExit(f"核填记录含未知统一编号：{cid}")
        for k in ("状态", "证据位置（图号+坐标）", "问题编号", "裁决记录"):
            v = (rec.get(k) or "").strip()
            if v:
                by_id[cid][k] = v
    return rows


def self_test() -> int:
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "out.csv"
        rows = base_rows()
        assert check(rows) == 0
        write_csv(p, rows)
        # 负例 1：同一问题编号重复引用
        bad = [dict(r) for r in rows]
        bad[0]["问题编号"] = bad[1]["问题编号"] = "P001"
        assert check(bad) == 1, "重复问题编号未拦截"
        # 负例 2：直接归责
        bad = [dict(r) for r in rows]
        bad[0]["责任界面（谁提条件/谁落实）"] = "建筑设计错误"
        assert check(bad) == 1, "直接归责未拦截"
        # 负例 3：命中但缺图号坐标
        bad = [dict(r) for r in rows]
        bad[0]["裁决记录"] = "命中"
        bad[0]["问题编号"] = "P001"
        assert check(bad) == 1, "命中缺证据未拦截"
        # 正例：核填命中且证据齐全
        merged = merge_records([dict(r) for r in rows],
                               [{"统一编号": "CD-01", "裁决记录": "命中", "证据位置（图号+坐标）": "DS-16:(191217,-1680799)",
                                 "问题编号": "P001"}])
        assert check(merged) == 0, "合规命中被误拦"
    print("PASS cross_discipline_collision --self-test（4 项正/负例）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="跨专业对撞表（统一编号、不直接归责）")
    ap.add_argument("--records", type=Path, help="使用者核填 CSV（统一编号+状态/证据/问题编号/裁决记录）")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()

    if args.self_test:
        return self_test()
    if args.check:
        with open(args.out, encoding="utf-8-sig", newline="") as f:
            return check(list(csv.DictReader(f)))
    rows = base_rows()
    if args.records:
        with open(args.records, encoding="utf-8-sig", newline="") as f:
            rows = merge_records(rows, list(csv.DictReader(f)))
    write_csv(args.out, rows)
    return check(rows)


if __name__ == "__main__":
    raise SystemExit(main())
