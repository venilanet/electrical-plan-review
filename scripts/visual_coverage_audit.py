# -*- coding: utf-8 -*-
"""3c-5 全范围视觉审查与全面性覆盖：汇总与覆盖率校验。

用法：
  python scripts/visual_coverage_audit.py --ledger 全范围视觉审查台账.csv --out-dir <目录> \
      [--suspicious 视觉疑似清单.csv] [--circuits 配电系统图-电箱回路清单.csv] \
      [--calcs 配电箱深度审查-计算明细.csv] [--scope 适用检查项清单.csv] \
      [--ledger-main 审查执行台账.csv]
  python scripts/visual_coverage_audit.py --self-test

纯标准库；不修改输入文件。退出码 0 = 通过；1 = 存在阻断错误。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import tempfile
from collections import Counter
from pathlib import Path

VERSION = "1.0.36"
LEDGER_COLS = ["图号", "图名", "专业", "图纸类型", "视觉通道", "目视状态", "渲染方式",
               "放大倍率", "视觉发现数", "已入视觉疑似清单", "视觉证据位置", "复核状态",
               "覆盖判定", "备注"]
VISUAL_STATES = {"已目视", "未目视", "无法目视"}
CHANNELS = {"全页目视", "分幅渲染", "高倍局部", "全页+高倍局部", "未执行"}
REVIEW_STATES = {"已复核", "待复核", "不适用"}
COVER_STATES = {"已覆盖", "受限", "未覆盖"}
SUSPICIOUS_RESULTS = {"成立", "误报", "待人工"}
FALSE_POSITIVE_REASONS = {"预期补全", "符号误读", "计数误差", "位置指错"}
EXAMPLE_PREFIX = "（示例）"


def read_csv(path: Path) -> tuple[list[dict], list[str]]:
    text = path.read_text(encoding="utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    return list(reader), list(reader.fieldnames or [])


def is_example(row: dict) -> bool:
    first = (row.get("图号") or row.get("检查项ID") or "").strip()
    return first.startswith(EXAMPLE_PREFIX) or first.startswith("示例")


def data_rows(path: Path) -> list[dict]:
    rows, _ = read_csv(path)
    return [r for r in rows if not is_example(r) and any((v or "").strip() for v in r.values())]


def int_or_none(s: str) -> int | None:
    s = (s or "").strip()
    m = re.search(r"\d+", s)
    return int(m.group()) if m else None


def build_summary(ledger: Path, suspicious: Path | None = None,
                  circuits: Path | None = None, calcs: Path | None = None,
                  scope: Path | None = None, ledger_main: Path | None = None) -> tuple[dict, list[str]]:
    """返回 (汇总字典, 阻断错误列表)。"""
    errors: list[str] = []
    rows, cols = read_csv(ledger)
    miss = [c for c in LEDGER_COLS if c not in cols]
    if miss:
        errors.append(f"视觉台账缺必需列 {miss}")
        return {}, errors
    rows = [r for r in rows if not is_example(r) and any((v or "").strip() for v in r.values())]
    if not rows:
        errors.append("视觉台账无有效数据行（不得空表宣称已审）")
        return {}, errors

    v_state = Counter((r.get("目视状态") or "").strip() for r in rows)
    r_state = Counter((r.get("复核状态") or "").strip() for r in rows)
    c_state = Counter((r.get("覆盖判定") or "").strip() for r in rows)
    ch_state = Counter((r.get("视觉通道") or "").strip() for r in rows)
    bad_enum = []
    for i, r in enumerate(rows, 2):
        if (r.get("目视状态") or "").strip() not in VISUAL_STATES:
            bad_enum.append(f"第{i}行目视状态")
        if (r.get("视觉通道") or "").strip() not in CHANNELS:
            bad_enum.append(f"第{i}行视觉通道")
        if (r.get("复核状态") or "").strip() not in REVIEW_STATES:
            bad_enum.append(f"第{i}行复核状态")
        if (r.get("覆盖判定") or "").strip() not in COVER_STATES:
            bad_enum.append(f"第{i}行覆盖判定")
        if (r.get("目视状态") or "").strip() in ("未目视", "无法目视") and not (r.get("备注") or "").strip():
            errors.append(f"第{i}行「{r.get('图号','')}」未目视/无法目视须在备注写原因")
        n = int_or_none(r.get("视觉发现数"))
        if n is None or n < 0:
            errors.append(f"第{i}行「{r.get('图号','')}」视觉发现数须为非负整数")
            continue
        if n > 0 and (r.get("已入视觉疑似清单") or "").strip() != "是":
            errors.append(f"第{i}行「{r.get('图号','')}」有 {n} 处视觉发现但未登记视觉疑似清单")
        if n > 0 and (r.get("复核状态") or "").strip() == "已复核" and not (r.get("视觉证据位置") or "").strip():
            errors.append(f"第{i}行「{r.get('图号','')}」已复核视觉发现缺视觉证据位置")
        if n > 0 and (r.get("复核状态") or "").strip() == "已复核" and (r.get("覆盖判定") or "").strip() == "已覆盖" \
                and not (r.get("视觉证据位置") or "").strip():
            errors.append(f"第{i}行视觉证据位置缺失")
    if bad_enum:
        errors.append("枚举非法：" + "、".join(bad_enum[:8]))

    total = len(rows)
    seen = v_state.get("已目视", 0)
    unable = v_state.get("无法目视", 0)
    unseen = v_state.get("未目视", 0)
    # 分母：已收图总数剔除「无法目视且有原因」的图纸（单列受限）
    denom = total - unable
    visual_rate = round(seen / denom * 100, 1) if denom else 0.0
    cover_rate = round(c_state.get("已覆盖", 0) / total * 100, 1) if total else 0.0
    if unseen:
        errors.append(f"仍有 {unseen} 张已收图「未目视」，须补目视或改「无法目视」并写明原因")
    if seen == 0:
        errors.append("视觉目视覆盖率为 0，严禁宣称已做视觉审查")

    findings = sum(int_or_none(r.get("视觉发现数")) or 0 for r in rows)
    sus_rows: list[dict] = []
    sus_result = Counter()
    if suspicious and suspicious.is_file():
        sus_rows = data_rows(suspicious)
        sus_cols = read_csv(suspicious)[1]
        if "复核结果" in sus_cols:
            sus_result = Counter((r.get("复核结果") or "").strip() for r in sus_rows)
            bad_sr = sorted(set(sus_result) - SUSPICIOUS_RESULTS)
            if bad_sr:
                errors.append(f"视觉疑似清单复核结果枚举非法：{bad_sr}")
            for i, r in enumerate(sus_rows, 2):
                if (r.get("复核结果") or "").strip() == "误报" and not (r.get("误报归因") or "").strip():
                    errors.append(f"视觉疑似清单第{i}行误报缺归因")
                elif (r.get("复核结果") or "").strip() == "误报" \
                        and (r.get("误报归因") or "").strip() not in FALSE_POSITIVE_REASONS:
                    errors.append(f"视觉疑似清单第{i}行误报归因不在四类枚举内")
        if findings > 0 and len(sus_rows) < findings:
            errors.append(f"视觉发现 {findings} 处，视觉疑似清单仅 {len(sus_rows)} 行（须逐条登记）")
    elif findings > 0:
        errors.append(f"视觉发现 {findings} 处但未提供视觉疑似清单.csv")

    closed = sus_result.get("成立", 0) + sus_result.get("误报", 0)
    sus_close_rate = round(closed / len(sus_rows) * 100, 1) if sus_rows else 100.0

    # 回路覆盖率（M04）
    circuit_total = circuit_got = None
    circuit_rate = None
    if circuits and circuits.is_file() and calcs and calcs.is_file():
        crows = data_rows(circuits)
        arows = data_rows(calcs)
        want = {(r.get("图号", ""), r.get("电箱编号", ""), r.get("回路编号", "")) for r in crows}
        got = {(r.get("图号", ""), r.get("电箱编号", ""), r.get("回路编号", ""))
               for r in arows if "（箱级）" not in (r.get("计算项", "") or "")}
        circuit_total, circuit_got = len(want), len(got)
        circuit_rate = round(len(got & want) / len(want) * 100, 1) if want else 0.0
        if want - got:
            errors.append(f"回路覆盖率不足：清单 {len(want)} / 计算明细覆盖 {len(got)}，漏 {len(want - got)}")

    scope_total = main_total = None
    if scope and scope.is_file():
        scope_total = len(data_rows(scope))
    if ledger_main and ledger_main.is_file():
        main_total = len(data_rows(ledger_main))
        mrows, mcols = read_csv(ledger_main)
        for c in mcols:
            if "视觉粗数" in c and any((r.get(c) or "").strip() for r in mrows):
                errors.append("审查执行台账出现视觉粗数列有值（违反 G12 双通道分工）")

    m_items = {
        "M01": {"状态": "达标" if not unseen and visual_rate == 100.0 else "受限" if unable else "未达标",
                "说明": f"已收 {total} 张，已目视 {seen}，无法目视 {unable}，目视覆盖率 {visual_rate}%"},
        "M02": {"状态": "须按台账人工核对", "说明": "9 个电气专业逐组过强条，不适用/未覆盖写理由"},
        "M03": {"状态": "须按台账人工核对", "说明": "L0 26 项＋项目规范子集＋120 项＋143 项逐项标状态，未覆盖≠符合"},
        "M04": {"状态": "达标" if circuit_rate == 100.0 else ("未提供" if circuit_rate is None else "未达标"),
                "说明": f"回路覆盖率 {circuit_rate}%" if circuit_rate is not None else "未提供回路清单与计算明细"},
        "M05": {"状态": "须按 G10 核对", "说明": "全部配电箱编号与上下级关系树，需核实消项"},
        "M06": {"状态": "须按跨图纸关联表核对", "说明": "编号/负荷名称/功率/开关/导线五要素 7 类图纸对照"},
        "M07": {"状态": "须按 G13 核对", "说明": "A/B/C/D＋确定错误/疑似问题/资料不足逐条归类"},
        "M08": {"状态": "达标" if not errors else "未达标", "说明": "G14 同源对账与覆盖度汇总"},
    }

    summary = {
        "版本": VERSION,
        "视觉台账行数": total,
        "目视状态分布": dict(v_state),
        "视觉通道分布": dict(ch_state),
        "复核状态分布": dict(r_state),
        "覆盖判定分布": dict(c_state),
        "已收图目视覆盖率_pct": visual_rate,
        "全覆盖率_pct": cover_rate,
        "视觉发现总数": findings,
        "视觉疑似清单行数": len(sus_rows),
        "疑似复核结果分布": dict(sus_result),
        "疑似闭环率_pct": sus_close_rate,
        "回路清单数": circuit_total,
        "回路覆盖数": circuit_got,
        "回路覆盖率_pct": circuit_rate,
        "适用检查项数": scope_total,
        "主台账行数": main_total,
        "M01-M08": m_items,
    }
    return summary, errors


def render_report(summary: dict, errors: list[str]) -> str:
    s = summary
    lines = [
        "# 全范围视觉审查与全面性覆盖报告",
        "",
        f"> 版本 {s.get('版本', VERSION)}；来源 `全范围视觉审查台账.csv`，由 `visual_coverage_audit.py` 生成，与台账同源。",
        "",
        "## 一、视觉覆盖",
        "",
        "| 指标 | 值 |",
        "| --- | --- |",
        f"| 已收图纸数 | {s.get('视觉台账行数', 0)} |",
        f"| 目视状态分布 | {s.get('目视状态分布', {})} |",
        f"| 视觉通道分布 | {s.get('视觉通道分布', {})} |",
        f"| 已收图目视覆盖率 | **{s.get('已收图目视覆盖率_pct', 0)}%** |",
        f"| 覆盖判定分布 | {s.get('覆盖判定分布', {})} |",
        f"| 视觉发现总数 / 疑似清单行数 | {s.get('视觉发现总数', 0)} / {s.get('视觉疑似清单行数', 0)} |",
        f"| 视觉疑似闭环率 | {s.get('疑似闭环率_pct', 0)}%（{s.get('疑似复核结果分布', {})}） |",
        "",
        "## 二、全面性覆盖 M01～M08",
        "",
        "| 编号 | 状态 | 说明 |",
        "| --- | --- | --- |",
    ]
    for k, v in (s.get("M01-M08") or {}).items():
        lines.append(f"| {k} | {v['状态']} | {v['说明']} |")
    lines += [
        "",
        "## 三、阻断错误",
        "",
    ]
    if errors:
        lines += [f"- {e}" for e in errors]
        lines += ["", "**结论：G14 未通过，禁止出单。**"]
    else:
        lines += ["- 无", "", "**结论：G14 通过**（专业/规范/跨图纸类覆盖仍须按台账与 G9～G13 核对）。"]
    return "\n".join(lines) + "\n"


def write_outputs(summary: dict, errors: list[str], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "全范围视觉与覆盖度汇总.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "全范围视觉与覆盖度报告.md").write_text(
        render_report(summary, errors), encoding="utf-8")


def self_test() -> int:
    cols = ",".join(LEDGER_COLS)
    good = "DQ-X-01,低压配电系统图,供配电,系统图,全页+高倍局部,已目视,clip,3.5x,1,是,DQ-X-01 图框14,已复核,已覆盖,已放大复核"
    sus_cols = "图号,区块,位置描述,疑似类型,依据图例项,视觉粗数,复核方式,复核结果,误报归因,复核说明,关联检查项ID"
    sus_good = "DQ-X-01,X-01-01,进线开关标注,标注不清,图例A01,1,回原图放大,成立,,已核实,PD-0001"
    c_cols = "图号,电箱编号,回路编号"
    a_cols = "图号,电箱编号,回路编号,计算项"
    total = ok_n = 0

    def case(name: str, ledger_txt: str, expect_ok: bool, **kw) -> None:
        nonlocal total, ok_n
        total += 1
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d / "全范围视觉审查台账.csv").write_text(ledger_txt, encoding="utf-8-sig")
            for k in ("suspicious", "circuits", "calcs", "scope", "ledger_main"):
                if k in kw and kw[k]:
                    (d / f"{k}.csv").write_text(kw[k], encoding="utf-8-sig")
            s, errs = build_summary(
                d / "全范围视觉审查台账.csv",
                suspicious=d / "suspicious.csv" if "suspicious" in kw else None,
                circuits=d / "circuits.csv" if "circuits" in kw else None,
                calcs=d / "calcs.csv" if "calcs" in kw else None,
                scope=d / "scope.csv" if "scope" in kw else None,
                ledger_main=d / "ledger_main.csv" if "ledger_main" in kw else None,
            )
            write_outputs(s, errs, d)
            ok = ((len(errs) == 0) == expect_ok
                  and (d / "全范围视觉与覆盖度汇总.json").is_file()
                  and (d / "全范围视觉与覆盖度报告.md").is_file())
            ok_n += ok
            print(f"[{'PASS' if ok else 'FAIL'}] {name}（错误 {len(errs)} 条）")
            if not ok:
                for e in errs:
                    print("   ", e)

    case("正例·单张已目视+疑似成立", f"{cols}\n{good}\n", True,
         suspicious=f"{sus_cols}\n{sus_good}\n")
    case("负例·空台账", f"{cols}\n", False)
    case("负例·缺必需列", "图号,图名\nDQ-X-01,系统图\n", False)
    case("负例·未目视无原因", f"{cols}\n{good.replace('已目视,clip', '未目视,clip').replace(',已放大复核', '')}\n", False)
    case("负例·有视觉发现未入疑似清单", f"{cols}\n{good.replace(',是,', ',否,')}\n", False)
    case("负例·误报缺归因", f"{cols}\n{good}\n", False,
         suspicious=f"{sus_cols}\n{sus_good.replace('成立,,已核实', '误报,,已核实')}\n")
    case("负例·回路覆盖不足", f"{cols}\n{good}\n", False,
         suspicious=f"{sus_cols}\n{sus_good}\n",
         circuits=f"{c_cols}\nD1,AP1,w1\nD1,AP1,w2\n",
         calcs=f"{a_cols}\nD1,AP1,w1,C05\n")
    case("正例·回路覆盖100%", f"{cols}\n{good}\n", True,
         suspicious=f"{sus_cols}\n{sus_good}\n",
         circuits=f"{c_cols}\nD1,AP1,w1\nD1,AP1,w2\n",
         calcs=f"{a_cols}\nD1,AP1,w1,C05\nD1,AP1,w2,C05\n")
    print(f"视觉覆盖自测：{ok_n}/{total} 通过")
    return 0 if ok_n == total else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="全范围视觉审查与全面性覆盖汇总")
    ap.add_argument("--ledger", type=Path, help="全范围视觉审查台账.csv")
    ap.add_argument("--suspicious", type=Path, help="视觉疑似清单.csv")
    ap.add_argument("--circuits", type=Path, help="配电系统图-电箱回路清单.csv")
    ap.add_argument("--calcs", type=Path, help="配电箱深度审查-计算明细.csv")
    ap.add_argument("--scope", type=Path, help="适用检查项清单.csv")
    ap.add_argument("--ledger-main", type=Path, help="审查执行台账.csv")
    ap.add_argument("--out-dir", type=Path, help="输出目录")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if not args.ledger or not args.out_dir:
        ap.error("--ledger 与 --out-dir 必填（或使用 --self-test）")
    summary, errors = build_summary(args.ledger, args.suspicious, args.circuits,
                                   args.calcs, args.scope, args.ledger_main)
    write_outputs(summary, errors, args.out_dir)
    for e in errors:
        print(f"[ERROR] {e}")
    print(f"视觉覆盖汇总：台账 {summary.get('视觉台账行数',0)} 张，目视覆盖率 "
          f"{summary.get('已收图目视覆盖率_pct',0)}%，阻断错误 {len(errors)} 条")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
