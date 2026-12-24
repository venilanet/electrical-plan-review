#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""证据三分离与证据编号（阶段 3 · shared/evidence-engine）。

三类事实分表记录，不得混表：
- 程序事实（EV-P-…）：解析/计算/图元事实，必须带源文件哈希、来源命令、原始值；
- 视觉事实（EV-V-…）：看图事实，必须带渲染编号（tiles_index.render_id）、裁切图路径、
  像素尺寸、渲染参数、观察描述；约数须标「约」；
- 规范判断（EV-J-…）：规范适用与判断，必须带检查项ID、规范号+条文号、引用资格、判断结果。

证据编号贯穿：台账 `证据编号` 列 → 本索引 → 意见单/依据明细（规范判断须在意见单/依据明细出现）。
校验 `check`：
1) 表头严格匹配模板（三表字段互不混入）；
2) 编号格式 EV-(P|V|J)-<图号>-<序号> 且全局唯一、前缀与表一致；
3) 各表必填项与取值约束；程序事实哈希 64 hex；视觉事实渲染编号/裁切图/像素；
4) 台账引用：编号须存在；来源通道与证据类型匹配（程序→EV-P，视觉→EV-V，双通道一致/冲突待裁决→P+V）；
5) 意见单引用：出现的 EV 编号须存在；带关联意见编号的规范判断，其编号须出现在意见单/依据明细。

用法：
  python scripts/evidence_split.py init --out <证据目录>
  python scripts/evidence_split.py check --dir <证据目录> [--ledger 审查执行台账.csv] [--opinion 意见单.md|.xlsx] [--out 报告.json]
  python scripts/evidence_split.py --self-test
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import tempfile
from pathlib import Path

PROG_FIELDS = ["证据编号", "图号", "文件名", "源文件哈希", "图元句柄", "坐标或范围", "事实描述",
               "原始值", "来源命令", "关联对象", "检查项ID", "异常编号", "采集时间"]
VIS_FIELDS = ["证据编号", "图号", "渲染编号", "裁切图路径", "坐标或范围", "像素尺寸", "渲染参数",
              "观察描述", "约数标记", "复核状态", "关联对象", "检查项ID", "异常编号", "采集时间"]
JUDGE_FIELDS = ["证据编号", "图号", "检查项ID", "规范号", "条文号", "引用资格", "判断内容",
                "判断结果", "规范原文摘录", "待人工核", "关联意见编号", "采集时间"]
INDEX_FIELDS = ["证据编号", "证据类型", "图号", "关联对象", "检查项ID", "异常编号",
                "关联意见编号", "复核状态"]
TABLES = {
    "P": ("证据-程序事实.csv", PROG_FIELDS, "程序事实"),
    "V": ("证据-视觉事实.csv", VIS_FIELDS, "视觉事实"),
    "J": ("证据-规范判断.csv", JUDGE_FIELDS, "规范判断"),
}
ID_RE = re.compile(r"^EV-(P|V|J)-[A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff-]{0,23}-\d{2,4}$")
ID_TOKEN_RE = re.compile(r"EV-[PVJ]-[A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff-]{0,23}-\d{2,4}")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
PX_RE = re.compile(r"^\d{2,5}x\d{2,5}$")
IMG_EXT = (".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff")
REVIEW_STATES = ("待复核", "已复核", "误报", "已复核-人工")
CHANNEL_NEEDS = {
    "程序": ("P",), "视觉": ("V",), "双通道一致": ("P", "V"),
    "冲突待裁决": ("P", "V"), "人工裁决": None,
}
# 三表禁止混入的字段（防止把规范判断塞进程序事实表）
FORBIDDEN = {
    "P": ("规范号", "条文号", "判断结果", "裁切图路径", "观察描述", "渲染编号"),
    "V": ("规范号", "条文号", "判断结果", "源文件哈希", "来源命令", "图元句柄"),
    "J": ("图元句柄", "裁切图路径", "像素尺寸", "观察描述", "渲染编号", "原始值", "来源命令"),
}


def new_id(kind: str, drawing_no: str, seq: int) -> str:
    """生成证据编号：EV-<P|V|J>-<图号>-<3位序号>。"""
    dn = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff-]+", "", str(drawing_no or "").strip()) or "NA"
    return f"EV-{kind}-{dn[:20]}-{int(seq):03d}"


def init_dir(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for _, (name, fields, _) in TABLES.items():
        p = out / name
        if not p.is_file():
            with p.open("w", encoding="utf-8-sig", newline="") as f:
                csv.DictWriter(f, fieldnames=fields).writeheader()
    with (out / "证据索引.csv").open("w", encoding="utf-8-sig", newline="") as f:
        csv.DictWriter(f, fieldnames=INDEX_FIELDS).writeheader()


def _read(path: Path, fields: list[str], errors: list[str], tag: str) -> list[dict]:
    if not path.is_file():
        errors.append(f"{tag}：缺少文件 {path.name}")
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        r = csv.reader(f)
        try:
            hdr = next(r)
        except StopIteration:
            errors.append(f"{tag}：空文件（无表头）")
            return []
        if hdr != fields:
            errors.append(f"{tag}：表头与模板不一致（实际 {hdr[:4]}…，应为 {fields[:4]}…）")
            return []
        rows = []
        for i, line in enumerate(r, 2):
            if not any(x.strip() for x in line):
                continue
            if len(line) != len(fields):
                errors.append(f"{tag} 第 {i} 行：列数 {len(line)} ≠ {len(fields)}")
                continue
            rows.append(dict(zip(fields, [x.strip() for x in line])))
        return rows


def _split_ids(s: str) -> list[str]:
    return [x for x in re.split(r"[;；,，、\s]+", s or "") if x.strip()]


def _read_opinion_text(path: Path) -> str:
    if path.suffix.lower() == ".xlsx":
        try:
            import openpyxl  # type: ignore
        except ImportError:
            raise RuntimeError("读 xlsx 意见单需要 openpyxl；可改传 .md 意见单")
        wb = openpyxl.load_workbook(str(path), data_only=True)
        parts = []
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                parts.extend(str(v) for v in row if v is not None)
        return "\n".join(parts)
    return path.read_text(encoding="utf-8", errors="replace")


def check_dir(evidence_dir: Path, ledger: Path | None = None, opinion: Path | None = None,
              write_index: bool = True) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    rows_by_kind: dict[str, list[dict]] = {}
    for kind, (name, fields, tag) in TABLES.items():
        rows = _read(evidence_dir / name, fields, errors, tag)
        rows_by_kind[kind] = rows
        hdr_hits = [c for c in fields if c in FORBIDDEN[kind]]
        if hdr_hits:
            errors.append(f"{tag}：表头混入其它类型字段 {hdr_hits}（三分离不得混表）")

    all_ids: dict[str, tuple[str, dict]] = {}
    for kind, rows in rows_by_kind.items():
        for i, r in enumerate(rows, 2):
            eid = r["证据编号"]
            tag = TABLES[kind][2]
            if not ID_RE.match(eid):
                errors.append(f"{tag} 第 {i} 行：证据编号格式非法 {eid!r}（应为 EV-{kind}-<图号>-<序号>）")
                continue
            prefix_ok = eid.split("-")[1] == kind
            if not prefix_ok:
                errors.append(f"{tag} 第 {i} 行：编号前缀与表不一致 {eid}（该表应为 EV-{kind}-…）")
            if eid in all_ids:
                errors.append(f"证据编号重复：{eid}（{all_ids[eid][0]} 与 {tag}）")
            if prefix_ok:
                all_ids[eid] = (kind, r)
            if kind == "P":
                if not HEX64.match(r["源文件哈希"]):
                    errors.append(f"{eid}：源文件哈希须为 64 位十六进制（当前 {r['源文件哈希'][:12]!r}）")
                if not r["事实描述"]:
                    errors.append(f"{eid}：程序事实缺 事实描述")
                if not r["来源命令"]:
                    errors.append(f"{eid}：程序事实缺 来源命令（不可回溯）")
                if not (r["检查项ID"] or r["异常编号"] or r["关联对象"]):
                    errors.append(f"{eid}：程序事实缺 关联对象/检查项ID/异常编号")
            elif kind == "V":
                if not r["渲染编号"].startswith("RD-"):
                    errors.append(f"{eid}：视觉事实缺有效 渲染编号（RD-…，来自 tiles_index）")
                if not r["裁切图路径"].lower().endswith(IMG_EXT):
                    errors.append(f"{eid}：视觉事实 裁切图路径须为图片（.jpg/.png…）")
                if not PX_RE.match(r["像素尺寸"]):
                    errors.append(f"{eid}：视觉事实 像素尺寸须为 宽x高（当前 {r['像素尺寸']!r}）")
                if not r["观察描述"]:
                    errors.append(f"{eid}：视觉事实缺 观察描述")
                if "约" in r["观察描述"] and r["约数标记"] != "是":
                    errors.append(f"{eid}：观察描述含「约」但 约数标记≠是（视觉约数不得冒充精确数）")
                if r["复核状态"] not in REVIEW_STATES:
                    errors.append(f"{eid}：复核状态非法 {r['复核状态']!r}（应为 {REVIEW_STATES}）")
            else:
                if not r["检查项ID"]:
                    errors.append(f"{eid}：规范判断缺 检查项ID")
                if not r["规范号"]:
                    errors.append(f"{eid}：规范判断缺 规范号")
                if not r["引用资格"]:
                    errors.append(f"{eid}：规范判断缺 引用资格")
                if not r["判断结果"]:
                    errors.append(f"{eid}：规范判断缺 判断结果")
                if r["待人工核"] not in ("是", "否"):
                    errors.append(f"{eid}：待人工核须为 是/否（当前 {r['待人工核']!r}）")
                if r["条文号"] in ("", "待核原书", "待核") and r["待人工核"] != "是":
                    errors.append(f"{eid}：条文号待核/缺失时 待人工核 必须为是")

    # 证据索引（由三表生成）
    index_rows = []
    for kind in ("P", "V", "J"):
        for r in rows_by_kind[kind]:
            if not ID_RE.match(r["证据编号"]):
                continue
            index_rows.append({
                "证据编号": r["证据编号"], "证据类型": TABLES[kind][2], "图号": r.get("图号", ""),
                "关联对象": r.get("关联对象", ""), "检查项ID": r.get("检查项ID", ""),
                "异常编号": r.get("异常编号", ""), "关联意见编号": r.get("关联意见编号", ""),
                "复核状态": r.get("复核状态", ""),
            })
    if write_index:
        with (evidence_dir / "证据索引.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=INDEX_FIELDS)
            w.writeheader()
            w.writerows(index_rows)

    # 台账引用校验
    if ledger:
        if not ledger.is_file():
            errors.append(f"台账不存在：{ledger}")
        else:
            with ledger.open(encoding="utf-8-sig", newline="") as f:
                lrows = list(csv.DictReader(f))
            has_col = bool(lrows) and "证据编号" in lrows[0]
            if not has_col:
                warnings.append("台账无 证据编号 列（旧产物兼容；1.0.41 起新审图应填）")
            for i, r in enumerate(lrows, 2):
                ids = _split_ids(r.get("证据编号", ""))
                if not ids:
                    continue
                for eid in ids:
                    if eid not in all_ids:
                        errors.append(f"台账第 {i} 行引用未登记证据编号：{eid}")
                ch = (r.get("来源通道") or "").strip()
                if ch in CHANNEL_NEEDS and CHANNEL_NEEDS[ch]:
                    have = {all_ids[eid][0] for eid in ids if eid in all_ids}
                    missing = [p for p in CHANNEL_NEEDS[ch] if p not in have]
                    if missing:
                        errors.append(f"台账第 {i} 行 来源通道={ch} 缺少 {['EV-' + p for p in missing]} 类证据")
                ex = (r.get("异常编号") or "").strip()
                if ex:
                    for eid in ids:
                        reg_ex = all_ids[eid][1].get("异常编号", "") if eid in all_ids else ""
                        if reg_ex and reg_ex not in ("", ex):
                            errors.append(f"台账第 {i} 行 异常编号={ex} 与 {eid} 登记不一致")

    # 意见单引用校验
    if opinion:
        if not opinion.is_file():
            errors.append(f"意见单/依据明细不存在：{opinion}")
        else:
            text = _read_opinion_text(opinion)
            tokens = set(ID_TOKEN_RE.findall(text))
            # 宽松抓 EV- 开头 token，检查是否有格式非法的残留
            for m in re.finditer(r"EV-[A-Za-z0-9\u4e00-\u9fff-]{1,40}", text):
                if m.group(0) not in tokens and not m.group(0).startswith(("EV-P-", "EV-V-", "EV-J-")):
                    errors.append(f"意见单出现非法证据编号：{m.group(0)}")
            for t in tokens:
                if t not in all_ids:
                    errors.append(f"意见单引用了未登记证据编号：{t}")
            for r in rows_by_kind["J"]:
                op = r.get("关联意见编号", "")
                if op and ID_RE.match(r["证据编号"]) and r["证据编号"] not in tokens:
                    errors.append(f"规范判断 {r['证据编号']}（意见 {op}）未出现在意见单/依据明细中")
            if rows_by_kind["J"] and not tokens:
                warnings.append("意见单/依据明细未出现任何证据编号（证据编号未贯穿意见单）")

    counts = {"程序事实": len(rows_by_kind["P"]), "视觉事实": len(rows_by_kind["V"]),
              "规范判断": len(rows_by_kind["J"]), "证据编号合计": len(index_rows)}
    return {"ok": not errors, "counts": counts, "errors": errors, "warnings": warnings,
            "index": index_rows}


def self_test() -> int:
    failures = 0

    def chk(name: str, ok: bool, detail: str = ""):
        nonlocal failures
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail and not ok else ""))
        if not ok:
            failures += 1

    def write_rows(path: Path, fields: list[str], rows: list[dict]):
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)

    with tempfile.TemporaryDirectory() as td:
        t = Path(td)

        def setup(name: str):
            d = t / name
            init_dir(d)
            return d

        # ---- 正例
        d = setup("ok")
        h = "a" * 64
        write_rows(d / "证据-程序事实.csv", PROG_FIELDS, [{
            "证据编号": new_id("P", "DS-T05", 1), "图号": "DS-T05", "文件名": "说明.dwg",
            "源文件哈希": h, "图元句柄": "1A2B", "坐标或范围": "2374484,-1653159,2458584,-1593759",
            "事实描述": "图签图名为「消防应急照明和疏散指示系统设计技术要求」", "原始值": "x",
            "来源命令": "inspect --json", "关联对象": "EX-001", "检查项ID": "", "异常编号": "EX-001",
            "采集时间": "2026-12-24"}])
        write_rows(d / "证据-视觉事实.csv", VIS_FIELDS, [{
            "证据编号": new_id("V", "DS-T05", 1), "图号": "DS-T05", "渲染编号": "RD-12345678-F-010",
            "裁切图路径": "frames/F010_DS-T05.jpg", "坐标或范围": "2374484,-1653159,2458584,-1593759",
            "像素尺寸": "2200x1554", "渲染参数": "color/max_px=2200", "观察描述": "图签栏可见图名文字（约 12 字）",
            "约数标记": "是", "复核状态": "待复核", "关联对象": "EX-001", "检查项ID": "",
            "异常编号": "EX-001", "采集时间": "2026-12-24"}])
        write_rows(d / "证据-规范判断.csv", JUDGE_FIELDS, [{
            "证据编号": new_id("J", "DS-T05", 1), "图号": "DS-T05", "检查项ID": "S001",
            "规范号": "GB 50016-2014", "条文号": "待核原书", "引用资格": "待核原书", "判断内容": "测试判断",
            "判断结果": "BLOCKED", "规范原文摘录": "", "待人工核": "是", "关联意见编号": "1-1",
            "采集时间": "2026-12-24"}])
        (d / "台账.csv").write_text(
            "检查项ID,来源通道,证据编号,异常编号\nS001,双通道一致,EV-P-DS-T05-001;EV-V-DS-T05-001;EV-J-DS-T05-001,EX-001\n",
            encoding="utf-8-sig")
        (d / "意见单.md").write_text("一、1-1 图号：DS-T05 证据编号 EV-J-DS-T05-001 依据明细 EV-P-DS-T05-001\n",
                                    encoding="utf-8")
        r = check_dir(d, ledger=d / "台账.csv", opinion=d / "意见单.md")
        chk("正例：三表 + 台账 + 意见单贯穿通过", r["ok"], str(r["errors"][:3]))
        chk("索引行数 = 三表合计 3", len(r["index"]) == 3 and (d / "证据索引.csv").is_file())
        chk("视觉约数已标「是」通过", r["ok"])

        # ---- 负例 1：编号前缀错 + 缺哈希
        d2 = setup("bad_prog")
        write_rows(d2 / "证据-程序事实.csv", PROG_FIELDS, [{
            "证据编号": new_id("V", "DS-T05", 1), "图号": "DS-T05", "文件名": "a", "源文件哈希": "xyz",
            "图元句柄": "", "坐标或范围": "", "事实描述": "", "原始值": "", "来源命令": "",
            "关联对象": "", "检查项ID": "", "异常编号": "", "采集时间": ""}])
        r2 = check_dir(d2)
        chk("负例：前缀错/缺哈希/缺描述/缺来源命令 被拦", not r2["ok"] and len(r2["errors"]) >= 4,
            str(r2["errors"]))

        # ---- 负例 2：视觉缺像素、含约未标
        d3 = setup("bad_vis")
        write_rows(d3 / "证据-视觉事实.csv", VIS_FIELDS, [{
            "证据编号": new_id("V", "DS-01", 1), "图号": "DS-01", "渲染编号": "X1",
            "裁切图路径": "a.txt", "坐标或范围": "", "像素尺寸": "big", "渲染参数": "",
            "观察描述": "约 3 只", "约数标记": "否", "复核状态": "随便", "关联对象": "S1",
            "检查项ID": "", "异常编号": "", "采集时间": ""}])
        r3 = check_dir(d3)
        chk("负例：视觉缺渲染编号/图片/像素/复核状态/约数未标 被拦", not r3["ok"] and len(r3["errors"]) >= 5)

        # ---- 负例 3：规范判断缺规范号/意见单未贯穿
        d4 = setup("bad_judge")
        write_rows(d4 / "证据-规范判断.csv", JUDGE_FIELDS, [{
            "证据编号": new_id("J", "DS-01", 1), "图号": "DS-01", "检查项ID": "S001",
            "规范号": "", "条文号": "", "引用资格": "", "判断内容": "", "判断结果": "",
            "规范原文摘录": "", "待人工核": "否", "关联意见编号": "1-2", "采集时间": ""}])
        (d4 / "意见单.md").write_text("1-2 无编号\n", encoding="utf-8")
        r4 = check_dir(d4, opinion=d4 / "意见单.md")
        chk("负例：规范判断缺件 + 意见单未贯穿 被拦",
            not r4["ok"] and any("未出现在意见单" in e for e in r4["errors"]),
            str(r4["errors"]))

        # ---- 负例 4：台账引用未知编号 + 来源通道证据类型不匹配
        d5 = setup("bad_ledger")
        write_rows(d5 / "证据-程序事实.csv", PROG_FIELDS, [{
            "证据编号": new_id("P", "DS-01", 1), "图号": "DS-01", "文件名": "a", "源文件哈希": h,
            "图元句柄": "", "坐标或范围": "", "事实描述": "x", "原始值": "", "来源命令": "inspect",
            "关联对象": "S1", "检查项ID": "S001", "异常编号": "", "采集时间": ""}])
        (d5 / "台账.csv").write_text(
            "检查项ID,来源通道,证据编号\nS001,双通道一致,EV-P-DS-01-001\nS002,视觉,EV-P-DS-01-001;EV-V-NOPE-001\n",
            encoding="utf-8-sig")
        r5 = check_dir(d5, ledger=d5 / "台账.csv")
        chk("负例：台账未知编号 + 双通道缺 V + 视觉仅证据 P 被拦",
            not r5["ok"] and any("未登记" in e for e in r5["errors"])
            and any("双通道一致 缺少" in e for e in r5["errors"])
            and any("视觉 缺少" in e for e in r5["errors"]), str(r5["errors"]))

        # ---- 负例 5：混表（程序事实表头塞入规范号）+ 编号重复
        d6 = setup("bad_mix")
        write_rows(d6 / "证据-程序事实.csv", PROG_FIELDS + ["规范号"], [{
            **{k: "" for k in PROG_FIELDS}, "规范号": "GB 50016"}])
        r6 = check_dir(d6)
        chk("负例：程序事实表头混入规范号（混表）被拦", not r6["ok"] and any("表头" in e for e in r6["errors"]))
        d7 = setup("dup")
        row = {"证据编号": new_id("P", "DS-01", 1), "图号": "DS-01", "文件名": "a", "源文件哈希": h,
               "图元句柄": "", "坐标或范围": "", "事实描述": "x", "原始值": "", "来源命令": "inspect",
               "关联对象": "S1", "检查项ID": "S001", "异常编号": "", "采集时间": ""}
        write_rows(d7 / "证据-程序事实.csv", PROG_FIELDS, [row, row])
        r7 = check_dir(d7)
        chk("负例：证据编号重复被拦", not r7["ok"] and any("重复" in e for e in r7["errors"]))

    print("自测结果：" + ("全部通过" if failures == 0 else f"{failures} 项失败"))
    return 1 if failures else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="证据三分离（程序事实/视觉事实/规范判断）与证据编号校验")
    sub = ap.add_subparsers(dest="cmd")
    i = sub.add_parser("init")
    i.add_argument("--out", type=Path, required=True)
    c = sub.add_parser("check")
    c.add_argument("--dir", type=Path, required=True)
    c.add_argument("--ledger", type=Path)
    c.add_argument("--opinion", type=Path)
    c.add_argument("--out", type=Path)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if args.cmd == "init":
        init_dir(args.out)
        print(f"已建证据三分离目录：{args.out}（程序事实/视觉事实/规范判断 + 证据索引）")
        return 0
    if args.cmd == "check":
        rep = check_dir(args.dir, ledger=args.ledger, opinion=args.opinion)
        if args.out:
            args.out.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"证据三分离：程序事实 {rep['counts']['程序事实']} / 视觉事实 {rep['counts']['视觉事实']} / "
              f"规范判断 {rep['counts']['规范判断']}；错误 {len(rep['errors'])}；警告 {len(rep['warnings'])}")
        for w in rep["warnings"]:
            print("  warn:", w)
        for e in rep["errors"]:
            print("  err:", e)
        return 0 if rep["ok"] else 1
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
