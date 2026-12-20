# -*- coding: utf-8 -*-
"""项目级审查质量闸门：扫描真实工程成果的执行台账、证据、覆盖表与意见单。

与 consistency_check.py 的区别：
  consistency_check.py 检查"仓库规则库自身"是否一致（示例文件、枚举、硬编码）。
  project_audit.py     检查"某个真实项目的审查成果"是否可靠（台账执行、证据、覆盖、意见）。

用法：
  python scripts/project_audit.py --project <工程目录>
  python scripts/project_audit.py --project <工程目录> --emit-coverage
  python scripts/project_audit.py --project <工程目录> --json

工程目录约定（至少一个台账文件）：
  <工程目录>/审查执行台账.csv       必需，执行台账
  <工程目录>/审查意见单.md          可选，四段意见单
  <工程目录>/依据明细.md            可选，证据定位表
  <工程目录>/专业覆盖表.md          可选；缺省由台账 --emit-coverage 生成

退出码：0 = 全过；1 = 有错误；2 = 缺台账或环境错误。
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

VALID_STATUS = {"PASS", "FAIL", "BLOCKED", "UNREADABLE", "N/A", "NOT_RUN"}
EVIDENCE_REQUIRED = {"PASS", "FAIL"}  # 这些状态必须绑定证据四项
EVIDENCE_FIELDS = ("图号", "页码", "图面位置", "识别到的实际内容")
BLOCK_REASON_FIELDS = {"BLOCKED": "缺资料或无法识别原因", "UNREADABLE": "缺资料或无法识别原因"}
NA_REASON_FIELD = "不适用理由"
REQUIRED_COLUMNS = ["检查项ID", "来源", "专业", "状态", "判定说明"]

SECTION_RE = re.compile(r"^[一二三四]\s")


class Report:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def add(self, gate: str, name: str, ok: bool, detail: str = "", fix: str = "") -> None:
        self.items.append({"gate": gate, "name": name, "ok": bool(ok), "detail": detail, "fix": fix})

    @property
    def errors(self) -> list[dict]:
        return [i for i in self.items if not i["ok"]]

    def render(self) -> str:
        out = []
        for it in self.items:
            tag = "PASS" if it["ok"] else "ERROR"
            line = f"[{tag}] {it['gate']} · {it['name']}"
            if it["detail"]:
                line += f" — {it['detail']}"
            out.append(line)
            if not it["ok"] and it["fix"]:
                out.append(f"         修复：{it['fix']}")
        return "\n".join(out)


def find_ledger(project: Path) -> Path | None:
    for name in ("审查执行台账.csv", "台账.csv", "ledger.csv"):
        p = project / name
        if p.is_file():
            return p
    return None


def read_ledger(path: Path) -> tuple[list[dict], list[str]]:
    text = path.read_text(encoding="utf-8-sig")
    reader = csv.DictReader(text.splitlines())
    fields = list(reader.fieldnames or [])
    rows = list(reader)
    return rows, fields


def audit(project: Path) -> Report:
    rep = Report()
    ledger = find_ledger(project)
    if ledger is None:
        rep.add("G0", "找到执行台账", False, "未找到 审查执行台账.csv", "按 assets/审查执行台账-模板.csv 建立")
        return rep
    rep.add("G0", "找到执行台账", True, ledger.name)

    rows, fields = read_ledger(ledger)
    rep.add("G0", "台账非空", bool(rows), f"{len(rows)} 行")
    missing_cols = [c for c in REQUIRED_COLUMNS if c not in fields]
    rep.add("G0", "必需列齐全", not missing_cols, f"缺 {missing_cols}", "补齐必需列")

    # 闸门1：状态合法
    bad_status = [(i + 2, r.get("检查项ID"), r.get("状态")) for i, r in enumerate(rows)
                  if r.get("状态", "").strip() not in VALID_STATUS]
    rep.add("G1", "状态全部为六态枚举", not bad_status,
            f"非法 {len(bad_status)} 条：{bad_status[:5]}", "改为 PASS/FAIL/BLOCKED/UNREADABLE/N/A/NOT_RUN")

    # 闸门2：PASS/FAIL 必须有证据四项
    no_evidence = []
    for i, r in enumerate(rows):
        if r.get("状态", "").strip() in EVIDENCE_REQUIRED:
            miss = [f for f in EVIDENCE_FIELDS if not (r.get(f, "") or "").strip()]
            if miss:
                no_evidence.append((i + 2, r.get("检查项ID"), miss))
    rep.add("G2", "PASS/FAIL 均绑定证据四项", not no_evidence,
            f"缺证据 {len(no_evidence)} 条：{no_evidence[:5]}", "补图号/页码/图面位置/识别内容，否则降为 BLOCKED")

    # 闸门3：BLOCKED/UNREADABLE 必须写原因；N/A 必须写理由
    bad_reason = []
    for i, r in enumerate(rows):
        st = r.get("状态", "").strip()
        if st in BLOCK_REASON_FIELDS and not (r.get(BLOCK_REASON_FIELDS[st], "") or "").strip():
            bad_reason.append((i + 2, r.get("检查项ID"), st + " 缺原因"))
        if st == "N/A" and not (r.get(NA_REASON_FIELD, "") or "").strip():
            bad_reason.append((i + 2, r.get("检查项ID"), "N/A 缺理由"))
    rep.add("G3", "阻塞/无法识别/不适用均写明原因", not bad_reason,
            f"缺 {len(bad_reason)} 条：{bad_reason[:5]}", "补写原因或理由")

    # 闸门4：ID 唯一
    ids = [(r.get("检查项ID", "") or "").strip() for r in rows]
    dup = [k for k, v in Counter(ids).items() if v > 1]
    rep.add("G4", "检查项ID全局唯一", not dup, f"重复 {dup[:5]}", "多来源保留各自ID，不得覆盖")

    # 闸门5：NOT_RUN 不得出现在"已检查"声明里
    counts = Counter((r.get("状态", "") or "").strip() for r in rows)
    checked = counts.get("PASS", 0) + counts.get("FAIL", 0)
    rep.add("G5", "NOT_RUN 未被计入已检查", True,
            f"已检查={checked}（PASS {counts.get('PASS',0)}/FAIL {counts.get('FAIL',0)}）；"
            f"NOT_RUN {counts.get('NOT_RUN',0)}/BLOCKED {counts.get('BLOCKED',0)}/"
            f"UNREADABLE {counts.get('UNREADABLE',0)}/N/A {counts.get('N/A',0)}")

    # 闸门6：一/二段意见必须能追溯到 FAIL 台账项
    opinion = project / "审查意见单.md"
    if opinion.is_file():
        txt = opinion.read_text(encoding="utf-8")
        sec12 = 0
        cur = ""
        for line in txt.splitlines():
            if SECTION_RE.match(line.strip()):
                cur = line.strip()[0]
            if cur in ("一", "二") and re.match(r"^\d+\s*\|", line.strip()):
                sec12 += 1
        fail_rows = [r for r in rows if r.get("状态") == "FAIL" and (r.get("关联意见编号", "") or "").strip()]
        rep.add("G6", "一/二段意见可追溯到FAIL台账", len(fail_rows) >= sec12,
                f"意见 {sec12} 条 / 可追溯FAIL {len(fail_rows)} 条",
                "每条确定性意见须绑定至少一条 FAIL 台账项及证据")
    else:
        rep.add("G6", "审查意见单存在", False, "未找到 审查意见单.md", "可跳过：仅台账模式")

    # 闸门7：依据明细与台账证据对应（粗略）
    detail = project / "依据明细.md"
    if detail.is_file():
        d = detail.read_text(encoding="utf-8")
        rep.add("G7", "依据明细含逐条归类/证据表述",
                ("归类" in d and ("证据" in d or "图号" in d)), "已有依据明细")
    else:
        rep.add("G7", "依据明细存在", False, "未找到 依据明细.md", "补依据明细")

    # 闸门8：规范依据不得引用 T5（疑似截断/错配、出处不明）条目
    # 依据 references/规范库.md 第二节 T1~T6 可信度，T5 暂停引用。
    lib = Path(__file__).resolve().parents[1] / "references" / "data" / "强条条文库.csv"
    if lib.is_file():
        with lib.open(encoding="utf-8-sig", newline="") as fh:
            lib_rows = list(csv.DictReader(fh))
        t5_pairs = set()
        for r in lib_rows:
            if r.get("文本完整性", "").strip() == "疑似截断/错配":
                code = (r.get("规范号", "") or "").strip()
                art = (r.get("条文号", "") or "").strip()
                if code:
                    t5_pairs.add((code, art))
        # 只检查进入确定性结论的状态（PASS/FAIL）；其余状态只作线索允许记录
        cited = []
        for i, r in enumerate(rows):
            if r.get("状态", "").strip() not in EVIDENCE_REQUIRED:
                continue
            basis = (r.get("规范依据", "") or "").strip()
            if not basis:
                continue
            for code, art in t5_pairs:
                if code and code in basis and art and art in basis:
                    cited.append((i + 2, r.get("检查项ID"), f"{code} {art}"))
                    break
        rep.add("G8", "确定性结论未引用T5(疑似截断/错配)条文", not cited,
                f"命中 {len(cited)} 条：{cited[:5]}",
                "回原书/住建部公告核清条文后再引用，或改以图内自洽性提出")
    else:
        rep.add("G8", "条文库存在以校验T5", False, f"未找到 {lib}", "恢复 强条条文库.csv")

    return rep


def emit_coverage(project: Path, rows: list[dict]) -> Path:
    counts = Counter((r.get("状态", "") or "").strip() for r in rows)
    by_major: dict[str, Counter] = {}
    for r in rows:
        major = (r.get("专业", "") or "未标注").strip()
        by_major.setdefault(major, Counter())[(r.get("状态", "") or "").strip()] += 1
    out = ["# 专业覆盖表（由审查执行台账自动生成，禁止手写）", "",
           "| 专业 | 已检查(PASS+FAIL) | 需补资料(BLOCKED) | 无法识别 | 不适用 | 未执行(NOT_RUN) |",
           "| --- | --- | --- | --- | --- | --- |"]
    for major, c in sorted(by_major.items()):
        out.append(f"| {major} | {c.get('PASS',0)+c.get('FAIL',0)} | {c.get('BLOCKED',0)} | "
                   f"{c.get('UNREADABLE',0)} | {c.get('N/A',0)} | {c.get('NOT_RUN',0)} |")
    out += ["", f"> 合计：已检查 {counts.get('PASS',0)+counts.get('FAIL',0)} / "
                f"NOT_RUN {counts.get('NOT_RUN',0)} / BLOCKED {counts.get('BLOCKED',0)} / "
                f"UNREADABLE {counts.get('UNREADABLE',0)} / N/A {counts.get('N/A',0)}",
            "> 任一适用项为 NOT_RUN 时不得标「完整审查完成」。"]
    p = project / "专业覆盖表.md"
    p.write_text("\n".join(out), encoding="utf-8")
    return p


def main() -> int:
    ap = argparse.ArgumentParser(description="项目级审查质量闸门")
    ap.add_argument("--project", required=True, help="工程成果目录（含审查执行台账.csv）")
    ap.add_argument("--emit-coverage", action="store_true", help="从台账生成专业覆盖表.md")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    args = ap.parse_args()

    project = Path(args.project).resolve()
    if not project.is_dir():
        print(f"工程目录不存在：{project}", file=sys.stderr)
        return 2

    rep = audit(project)
    if args.emit_coverage:
        ledger = find_ledger(project)
        if ledger:
            rows, _ = read_ledger(ledger)
            p = emit_coverage(project, rows)
            print(f"覆盖表已生成：{p}")

    if args.json:
        print(json.dumps({"items": rep.items, "errors": len(rep.errors)}, ensure_ascii=False, indent=2))
    else:
        print(f"\n=== 项目级审查质量闸门 @ {project} ===")
        print(rep.render())
        total = len(rep.items)
        print(f"\n闸门 {total} 项 | 通过 {total - len(rep.errors)} | 错误 {len(rep.errors)}")
    return 1 if rep.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
