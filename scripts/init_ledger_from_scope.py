#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""范围受限项目的审查执行台账初始化（不删适用清单行、不伪造 PASS）。

按适用检查项清单逐行生成台账：不适用 → N/A 写理由；其余 → BLOCKED 写明缺什么，
平面类证据类型额外注明未建立图例指纹与视觉双通道；NOT_RUN=0（满足 G5 结构要求，
但强条 BLOCKED 比例过高仍会被 project_audit.py G5 如实判 ERROR 并声明范围受限）。

用法：
  python scripts/init_ledger_from_scope.py --scope <适用检查项清单.csv> --out <审查执行台账.csv>
  python scripts/init_ledger_from_scope.py --self-test
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

FIELDS = ["检查项ID", "来源", "专业", "规范依据", "图号", "页码", "图面位置", "识别到的实际内容",
          "状态", "判定说明", "缺资料或无法识别原因", "不适用理由", "需人工复核", "关联意见编号",
          "图元句柄", "坐标", "裁切图路径", "证据类型", "识别等级", "结论来源", "来源通道", "证据编号"]


def build(scope: list[dict], basis: str) -> list[dict]:
    rows = []
    for r in scope:
        na = "不适用" in (r.get("是否适用") or "")
        ev = (r.get("证据类型") or "").strip()
        out = {k: "" for k in FIELDS}
        out.update({
            "检查项ID": r["检查项ID"], "来源": r.get("来源", ""),
            "专业": r.get("适用条件", ""), "规范依据": r.get("检查项摘要", ""),
            "证据类型": ev, "结论来源": "程序", "来源通道": "程序",
            "需人工复核": "是",
        })
        if na:
            out["状态"] = "N/A"
            out["不适用理由"] = "适用清单标「不适用」（适用条件与项目标签不符）"
        else:
            out["状态"] = "BLOCKED"
            out["判定说明"] = "范围受限，未作确定性判定"
            reason = basis
            if "平面图元" in ev:
                reason += "；且平面图元未建立图例指纹映射与视觉双通道核验"
            out["缺资料或无法识别原因"] = reason
        rows.append(out)
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description="范围受限项目审查执行台账初始化")
    ap.add_argument("--scope", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--basis", default="本轮仅收到 1 份 DWG 拼版（18 框），缺计算书、他专业图纸与现行规范原书逐条核实")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        sc = [{"检查项ID": "G001", "来源": "强条条文库", "适用条件": "供配电",
               "检查项摘要": "示例强条", "证据类型": "平面图元", "是否适用": "适用"},
              {"检查项ID": "G002", "来源": "强条条文库", "适用条件": "供配电",
               "检查项摘要": "示例不适用", "证据类型": "文字", "是否适用": "不适用"}]
        rows = build(sc, "测试缺资料")
        assert len(rows) == 2 and rows[0]["状态"] == "BLOCKED" and rows[1]["状态"] == "N/A", rows
        assert "图例指纹" in rows[0]["缺资料或无法识别原因"]
        assert "NOT_RUN" not in [r["状态"] for r in rows]
        print("init_ledger_from_scope.py --self-test OK（不删行、不伪造 PASS、NOT_RUN=0）")
        return 0
    if not (args.scope and args.out):
        ap.error("需 --scope --out 或 --self-test")
    with args.scope.open(encoding="utf-8-sig", newline="") as f:
        scope = list(csv.DictReader(f))
    rows = build(scope, args.basis)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    st = {k: v for k, v in Counter(r["状态"] for r in rows).items()}
    (args.out.parent / "审查执行台账-统计.json").write_text(
        json.dumps({"适用清单行": len(scope), "台账行": len(rows), "状态分布": st},
                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"台账 {len(rows)} 行（与适用清单差 0）：{st}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
