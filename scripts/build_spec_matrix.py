# -*- coding: utf-8 -*-
"""从规范主库自动生成《电气规范体系对照表》：按审查场景列出应有规范，供加载校验防漏。"""
import csv
import os
import sys
from collections import defaultdict

# 只读自测 / 严格参数校验（MUSE 2026-12-24 审查阻断项3：--self-test 不得改写仓库文件）
if len(sys.argv) > 1:
    if sys.argv[1:] != ["--self-test"]:
        print("未知参数：" + " ".join(sys.argv[1:]) + "；本脚本仅支持无参重建或 --self-test（只读校验）", file=sys.stderr)
        sys.exit(2)
    _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _main = os.path.join(_root, "references", "data", "规范主库.csv")
    _out = os.path.join(_root, "references", "规范体系对照表.md")
    _ok = os.path.isfile(_main) and os.path.isfile(_out)
    if _ok:
        with open(_main, encoding="utf-8-sig", newline="") as f:
            _n = sum(1 for _ in csv.DictReader(f))
        _ok = _n > 0 and os.path.getsize(_out) > 0
        print(f"[PASS] 只读自测：规范主库 {_n} 行 / 对照表存在（未写任何文件）")
    else:
        print("[FAIL] 只读自测：缺规范主库或规范体系对照表", file=sys.stderr)
    sys.exit(0 if _ok else 1)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 技能根目录
SK = os.path.join(ROOT, "references")
MAIN = os.path.join(SK, "data", "规范主库.csv")
OUT = os.path.join(SK, "规范体系对照表.md")

rows = list(csv.DictReader(open(MAIN, encoding="utf-8-sig")))

# 按专业相关度分组（只收录电气核心/电气相关，排除"不适用""非电气仅存档"）
groups = defaultdict(list)
for r in rows:
    rel = r.get("专业相关度", "")
    if "不适用" in rel or "非电气" in rel:
        continue
    if "核心" in rel:
        g = "电气核心"
    elif "自动判定" in rel or "条件触发" in rel:
        g = "条件触发"
    else:
        g = "电气相关"
    groups[g].append(r)

def fmt(r):
    status = r.get("规范现行状态", "")
    mark = "" if status == "现行" else f"（{status}）"
    return f"- {r['标准号']}《{r['规范名称']}》{mark}"

lines = [
    "# 电气规范体系对照表（审查加载校验用）",
    "",
    "> 由 `scripts/build_spec_matrix.py` 从 `data/规范主库.csv` **自动生成**，勿手工改数字。",
    "> 用途：审查时按项目类型/系统核对本表，确认「该加载的规范都加载了」，防止漏用规范。",
    "> 表中「条件触发」= 命中特定系统/场所才加载（发电机、光伏、充电、人防、防爆、医疗 IT、抗震等）。",
    "",
    f"主库共 {len(rows)} 条；其中电气核心 {len(groups['电气核心'])}、条件触发 {len(groups['条件触发'])}、电气相关 {len(groups['电气相关'])}。",
    "",
]
for g in ["电气核心", "条件触发", "电气相关"]:
    lines += [f"## {g}（{len(groups[g])} 本）", ""]
    for r in sorted(groups[g], key=lambda x: x["标准号"]):
        lines.append(fmt(r))
    lines.append("")

# 按建筑类型专项（从适用项目类型/规范名称推断的触发规范）
lines += ["## 特定建筑类型专项触发规范", ""]
kw_map = {
    "住宅": ["GB 55038", "JGJ 242", "GB 50096", "GB/T 36040"],
    "宿舍旅馆": ["GB 55025", "JGJ 36", "JGJ 62"],
    "医疗": ["JGJ 312", "GB 51039", "GB 50333", "GB 50849"],
    "教育": ["JGJ 310", "GB 50099", "GB 55038"],
    "金融": ["JGJ 284"],
    "交通": ["JGJ 243", "GB 50157", "GB 51298"],
    "会展": ["JGJ 333", "JGJ 218"],
    "体育": ["JGJ 354", "JGJ 153"],
    "商店": ["JGJ 392", "JGJ 48"],
    "老年人": ["JGJ 450"],
    "数据中心": ["GB 50174"],
    "防爆/化工": ["GB 50058", "GB 50160", "GB 50650"],
}
for typ, codes in kw_map.items():
    found = [r for c in codes for r in rows if r["标准号"].startswith(c)]
    lines.append(f"### {typ}")
    for r in found:
        lines.append(fmt(r))
    lines.append("")

lines += [
    "## 审查加载自检（防漏）",
    "",
    "1. 判定项目类型后，先按上表列出本项目**应加载规范清单**，写入依据明细。",
    "2. 逐项确认已加载；未加载的写具体排除理由（不适用/非本项目系统）。",
    "3. 电器核心规范缺任一本且无排除理由 → 不得宣称「审查范围完整」。",
    "4. 本表为检索校验，不替代规范原文；条文号/数值一律以现行原书为准。",
    "",
]

open(OUT, "w", encoding="utf-8").write("\n".join(lines))
print("生成", OUT)
print("电气核心", len(groups["电气核心"]), "条件触发", len(groups["条件触发"]), "电气相关", len(groups["电气相关"]))
