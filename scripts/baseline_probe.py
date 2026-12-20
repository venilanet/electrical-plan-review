#!/usr/bin/env python3
"""确定性基线探测器：仅用关键词/数值规则从合成图纸文本找缺陷。

不读答案集、不依赖模型记忆，可复现、有约束力。
用途：产出「非零基线」审查结果供 benchmark_eval.py 评测；阶段 1 的 AI 语义审查
须显著高于此基线（当前 Recall 34.5%）才算带来真实增量。

用法：
  python scripts/baseline_probe.py [--case benchmark/case-01-住宅] [--out <结果.csv>]
"""
from __future__ import annotations
import argparse
import csv
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 每条规则：(缺陷ID, 触发正则, 归段, 依据规范, 依据条号, 描述)
# 只收"文本层可确定性判定"的缺陷；语义类（如"未标机械应急启动"）留给 AI 审查。
RULES = [
    ("D01", r"480kW.*400kW|400kW.*480kW", "一", "GB 55024-2022", "4.1.3", "发电机容量数值矛盾"),
    ("D03", r"0\.5h", "一", "GB 55037-2022", "待核", "疏散照明持续时间0.5h"),
    ("D04", r"3lx", "一", "GB 55037-2022", "待核", "疏散照度3lx"),
    ("D17", r"629\.28A.*630A|630A.*629\.28A", "二", "GB 50054-2011", "6.3.3", "630A>629.28A违反In≤Iz"),
    ("D25", r"JGJ\s?16-2008", "二", "旧规范禁用清单", "—", "引用废止JGJ16-2008"),
    ("D26", r"GB\s?50034-2013", "二", "旧规范禁用清单", "—", "引用废止GB50034-2013"),
    ("D27", r"GB\s?50016-2014", "二", "旧规范禁用清单", "—", "GB50016-2014未注2018版"),
    ("D14", r"每三层设均压环.*12.*24|12.*24.*每三层", "三", "—", "—", "均压环说明与平面不一致"),
    ("D15", r"30m.*45m|45m.*30m", "三", "—", "—", "防侧击起始矛盾"),
    ("D12", r"50%.*相同|相同.*50%", "三", "—", "—", "N线截面矛盾"),
]


def main() -> int:
    ap = argparse.ArgumentParser(description="确定性基线探测（非零基线，可复现）")
    ap.add_argument("--case", type=Path, default=ROOT / "benchmark" / "case-01-住宅")
    ap.add_argument("--out", type=Path, help="结果 CSV；缺省写案例目录 审查结果-确定性基线.csv")
    args = ap.parse_args()
    doc_path = args.case / "合成图纸资料.md"
    if not doc_path.is_file():
        raise SystemExit(f"找不到合成图纸资料：{doc_path}")
    doc = doc_path.read_text(encoding="utf-8")
    res = []
    for did, pat, seg, code, art, desc in RULES:
        if re.search(pat, doc, re.S):
            res.append((did, desc, seg, code, art))
    out = args.out or (args.case / "审查结果-确定性基线.csv")
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["缺陷ID", "缺陷描述", "归段", "依据规范", "依据条号"])
        for r in res:
            w.writerow(r)
    print(f"确定性基线：{len(res)} 条 -> {out}")
    for r in res:
        print(f"  {r[0]} {r[1]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
