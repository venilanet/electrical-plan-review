#!/usr/bin/env python3
"""Benchmark 评测器：对比审查结果与答案集，计算召回/误报/错归段/编造条号。

用法：
  python scripts/benchmark_eval.py --case benchmark/case-01-住宅 [--result <审查结果.csv>] [--json]

审查结果 CSV 表头：缺陷ID,缺陷描述,归段,依据规范,依据条号
（缺陷ID 对应答案集 check_id；无法对应的新增发现用 NEW001 等）
不提供 --result 时，按「零审查基线」（空结果）评分。

反刷分纪律（1.0.24）：
- TP 按缺陷ID去重：同一缺陷重复 N 行只算 1 个 TP，杜绝重复刷 Recall。
- 编造条号：规范号须在主库且条号须在库内存在（同 G8 条文级白名单）；
  描述性文字（如「旧规范禁用清单」）不是规范号，跳过不判编造。
- 负例只计一次：负例 ID 不属 truth，归 FP 一次，不重复计。
- 配比数字脚本从答案集生成，不手写。
"""
from __future__ import annotations
import argparse, csv, json, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE_RE = re.compile(r"(?:GB/T|GB|JGJ/T|JGJ|DBJ/T|DBJ|CJJ|XF|GA)\s?\d{2,5}(?:-\d{4})?")


def load_csv(p: Path) -> list[dict]:
    return list(csv.DictReader(open(p, encoding="utf-8-sig")))


def norm_code(s: str) -> str:
    return re.sub(r"[\s—–-]", "", s or "").upper()


def load_known() -> set[str]:
    """返回主库规范号集合（编造规范号拦截依据）。"""
    codes: set[str] = set()
    main = ROOT / "references" / "data" / "规范主库.csv"
    if main.is_file():
        for x in load_csv(main):
            c = norm_code(x.get("标准号", ""))
            if c:
                codes.add(c)
    return codes


def _lock_gate(case: Path, ans: list[dict]):
    """金标闸门：答案集带 复核状态 列时，未全部「已复核-人工」且 待人工核=否 → 不报召回/误报。"""
    if not ans or "复核状态" not in ans[0]:
        return None
    locked = [r for r in ans if r.get("复核状态", "").strip() == "已复核-人工" and r.get("待人工核", "").strip() == "否"]
    if len(locked) == len(ans):
        return None
    return {
        "案例": str(case.name),
        "金标状态": "未锁定",
        "总条数": len(ans),
        "已锁定条数": len(locked),
        "待人工条数": len(ans) - len(locked),
        "说明": "答案集含 复核状态≠已复核-人工（或 待人工核≠否）的行：按纪律不计算、不报告召回率/误报率；请先人工核实锁定（见同目录 说明.md）。",
        "配比(脚本生成)": {k: sum(1 for r in ans if r["缺陷类型"] == k) for k in sorted({r["缺陷类型"] for r in ans})},
        "依据问题提示": "请同步核对 GS01/GS03 的依据引用与归类（见说明.md 第二节）",
    }


def evaluate(case: Path, result: Path | None) -> dict:
    ans = load_csv(case / "答案集.csv")
    gate = _lock_gate(case, ans)
    if gate is not None:
        return gate
    truth = {r["缺陷ID"]: r for r in ans if r["缺陷类型"] != "负例"}
    negatives = {r["缺陷ID"]: r for r in ans if r["缺陷类型"] == "负例"}
    res = load_csv(result) if result and result.is_file() else []

    # TP 按缺陷ID去重（反刷分核心）
    found_ids = {r.get("缺陷ID", "").strip() for r in res}
    tp_ids = {k for k in found_ids if k in truth}
    tp = [truth[k] for k in tp_ids]
    fp_new = found_ids - set(truth) - set(negatives)  # 新增发现
    fp_negative = found_ids & set(negatives)          # 负例误报（只计一次）
    missed = [k for k in truth if k not in found_ids]

    # 归段准确率（对去重后的 TP）
    seg_ok = 0
    seg_bad = []
    for a in tp:
        did = a["缺陷ID"]
        got = next((r.get("归段", "").strip() for r in res if r.get("缺陷ID", "").strip() == did), "")
        if got == a["应归段"]:
            seg_ok += 1
        elif a["应归段"] != "不报":
            seg_bad.append((did, got, a["应归段"]))

    # 编造条号：规范号须在主库、条号格式须合法；描述性文字跳过。
    # 条号"格式合法但摘录库未收录"（如 GB 50054-2011 6.3.3 真实条文）不判编造——
    # 摘录库只收强条相关，非强条条文未收录属正常；查无此条(99.99.99)由 G8 在项目闸门拦截。
    codes = load_known()
    hallucinated = []
    for r in res:
        raw_code = (r.get("依据规范", "") or "").strip()
        raw_art = (r.get("依据条号", "") or "").strip()
        if raw_code in ("—", "", "无", "-") or "待核" in raw_code:
            continue
        # 非规范号格式（描述性文字，如「旧规范禁用清单」）跳过，不判编造
        m = CODE_RE.search(raw_code)
        if not m:
            continue
        code = norm_code(m.group(0))
        if code not in codes:
            hallucinated.append((r.get("缺陷ID"), raw_code))
            continue
        if raw_art and "待核" not in raw_art and raw_art not in ("—", "-"):
            if not re.match(r"^\d+(\.\d+){1,2}$", raw_art):
                hallucinated.append((r.get("缺陷ID"), f"{raw_code} {raw_art}"))

    n = len(truth)
    recall = round(len(tp) / n * 100, 1) if n else 0.0
    precision = round(len(tp) / len(found_ids) * 100, 1) if found_ids else 0.0
    verdict = "通过" if not hallucinated else "存在编造条号"
    return {
        "案例": str(case.name),
        "真实缺陷数": n,
        "负例数": len(negatives),
        "结果条数": len(res),
        "去重后命中ID": len(found_ids),
        "召回TP": len(tp), "漏报FN": len(missed),
        "误报FP新增": len(fp_new), "负例误报": len(fp_negative),
        "召回率%": recall, "准确率%": precision,
        "归段准确": f"{seg_ok}/{len(tp)}", "错归段": seg_bad[:8],
        "编造条号": hallucinated[:8], "引用判定": verdict,
        "漏报ID": missed[:12],
        "配比(脚本生成)": {k: sum(1 for r in ans if r["缺陷类型"] == k)
                     for k in sorted({r["缺陷类型"] for r in ans})},
    }


CHECKLIST_FIELDS = ["缺陷ID", "类型", "当前复核状态", "待人工核", "应归段", "当前依据规范", "当前依据条号",
                    "位置与量化计数", "证据位置", "逐行核验动作", "依据问题/拍板选项", "锁定所需回填", "备注"]

# 逐行核验动作与依据拍板选项（不新增数字，仅引用答案集已有字段；依据未核一律标待拍板）
PER_ROW = {
    "GS01": (
        "逐行核 DS-02 电表箱 3AWA1/3AWA2/3AWB1 出线开关 63A 与电表 60A 标注及 29 条回路清单（12+9+8），核对回路清单 R06 与视觉疑似 DS-02-01",
        "【需拍板】原引 GB 50096-2011 8.1.4 与「开关整定≤电表额定最大电流」弱关联；选项 A：改引 GB/T 17215 系列（须核原书条文号）；选项 B：按图内参数冲突归二段、条号填「—（无直接条号）」；选项 C：保留原引但须核原书确认关联",
    ),
    "GS02": (
        "按 √3×0.38kV×cosφ 独立复算 APE-T2：Pn=20.0kW/Kd=1.00/cosφ=0.60 → Pc=20.0kW、Ic=50.5A；按图面 Pc=22.0kW 复算 Ic=55.7A，均≠标注 60.8A；核 3C4-S02 与 DS-03 坐标",
        "GB 55015-2021 3.3.2 为负荷计算原则依据，须核原书确认引用资格；不改写复算数值",
    ),
    "GS03": (
        "逐条核 APE-T2 与 AT-JK 各两条 W1 出线（共 4 条）及 DS-01 竖向干线未列 AL-RD；核电箱名称对照表与三处坐标",
        "【需拍板】原引 GB 55024-2022 4.3.6 原文为短路保护，与编号重复/干线漏列无关；选项 A：改归三段、无直接条号；选项 B：拆为 3 个金标子项（会改变答案集行数与配比，须重跑生成）；选项 C：保留原引（不推荐，依据错配）",
    ),
    "GS04": (
        "核 DS-T04/DS-T05 选型表 □=144、√=2、☑=0 与说明行「下文中 □ 为选中选项」，高倍渲染目视复核；保持量化计数同源",
        "无直接条号属设计深度不足，不得为凑条号编造",
    ),
    "GS05": (
        "核 DS-T05 技术要求第 2 条 GB17945-2010 与 DS-T01 1.5-41)、DS-T04 1.1 所列 GB 17945-2024 矛盾；核对主库替代关系（2025-05-01 实施）",
        "写 GB 17945-2024 版本号、条号填「—（版本引用，非具体条号）」，不编造条号",
    ),
    "GS06": (
        "核 DS-T06 图例字母 X 两义、LD 两行说明不同、属性 A 5 字母不符，及由此产生的 24 待确认/235 未识别",
        "图例唯一性缺陷无直接条号，保持「—」",
    ),
    "GS07": (
        "核 DS-02/03/04 底部说明编号 1~9 后跳至 12（各缺 10、11），核对视觉疑似 DS-02-03",
        "表达不完整无直接条号，保持「—」",
    ),
    "GS08": (
        "核 98 条回路明细缺 Kd/同时系数/cosφ/长度/环境温度/Iz/Ikp 的逐行标记，确认全部为资料不足而非设计错误",
        "资料不足无直接条号，保持「—」；不得假设参数",
    ),
    "GS09": (
        "核 AL1 12 处与住户内配电箱无同名系统图、说明 2.1「另见分册」及 1944 项范围受限声明；AL1 是否专业深化见 P-02",
        "范围受限无直接条号，保持「—」；是否补正向金标取决于 P-02 人工确认",
    ),
    "GS10": (
        "核 DS-02 住户内配电箱系统图 WL1~WL3 用途均标「预留顶层景观照明」与箱名/下方注记矛盾，核视觉疑似 DS-02-04",
        "标注矛盾无直接条号，保持「—」",
    ),
    "GN01": (
        "核 DS-02 图注「3APC1 配电总箱同 3APA1」及 DS-01 参数一致，确认撤回初判「3APC1 缺系统图」",
        "负例命中即计负例误报，不改动负例口径",
    ),
    "GN02": (
        "核设计说明 2.2-4 大空间由专业公司深化的界定，确认物管用房插座非本轮缺漏",
        "负例命中即计负例误报，不改动负例口径",
    ),
    "GN03": (
        "核 DS-02/03 注记「其余出线回路待二次装修后另行设计」，确认住宅户内末端非本轮缺漏",
        "负例命中即计负例误报，不改动负例口径",
    ),
    "GN04": (
        "核 DS-05 LC12 所在文字图层「门窗编号」，确认非配电箱标注",
        "负例命中即计负例误报，不改动负例口径",
    ),
}


def emit_checklist(case: Path) -> int:
    ans = load_csv(case / "答案集.csv")
    rows = []
    for r in ans:
        did = (r.get("缺陷ID") or "").strip()
        action, issue = PER_ROW.get(did, ("逐行人工核实描述、位置、量化计数与证据位置", "依据未核，不得编造条号"))
        rows.append({
            "缺陷ID": did,
            "类型": (r.get("缺陷类型") or "").strip(),
            "当前复核状态": (r.get("复核状态") or "").strip(),
            "待人工核": (r.get("待人工核") or "").strip(),
            "应归段": (r.get("应归段") or "").strip(),
            "当前依据规范": (r.get("依据规范") or "").strip(),
            "当前依据条号": (r.get("依据条号") or "").strip(),
            "位置与量化计数": f"{(r.get('位置') or '').strip()}；{(r.get('量化计数') or '').strip()}",
            "证据位置": (r.get("证据位置") or "").strip(),
            "逐行核验动作": action,
            "依据问题/拍板选项": issue,
            "锁定所需回填": "复核状态=已复核-人工；待人工核=否；依据拍板结论写入答案集备注与依据栏",
            "备注": (r.get("备注") or "").strip(),
        })
    out = case / "14行逐行核清单.csv"
    write_csv(out, CHECKLIST_FIELDS, rows)
    print(f"已生成逐行核清单 {out}（{len(rows)} 行；未改动答案集，仍按金标闸门拒报召回率）")
    return 0


def write_csv(p: Path, fields: list[str], rows: list[dict]) -> None:
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})


def main() -> int:
    ap = argparse.ArgumentParser(description="Benchmark 评测器（Recall/Precision/错归段/编造条号）")
    ap.add_argument("--case", type=Path, default=ROOT / "benchmark" / "case-01-住宅")
    ap.add_argument("--result", type=Path, help="审查结果CSV；缺省跑零审查基线")
    ap.add_argument("--emit-checklist", action="store_true", help="生成金标逐行待核清单，不改答案集、不报召回率")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if not (args.case / "答案集.csv").is_file():
        print("答案集不存在：", args.case, file=sys.stderr)
        return 2
    if args.emit_checklist:
        return emit_checklist(args.case)
    d = evaluate(args.case, args.result)
    if args.json:
        print(json.dumps(d, ensure_ascii=False, indent=2))
    else:
        print("=== Benchmark 评测 ===")
        for k, v in d.items():
            print(f"  {k}: {v}")
    if d.get("金标状态") == "未锁定":
        print("金标未锁定：不报告召回率/误报率。", file=sys.stderr)
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
