# -*- coding: utf-8 -*-
"""项目级审查质量闸门：扫描真实工程成果的执行台账、证据、覆盖表与意见单。

与 consistency_check.py 的区别：
  consistency_check.py 检查"仓库规则库自身"是否一致（示例文件、枚举、硬编码）。
  project_audit.py     检查"某个真实项目的审查成果"是否可靠（台账执行、证据、覆盖、意见、规范引用）。

用法：
  python scripts/project_audit.py --project <工程目录>
  python scripts/project_audit.py --project <工程目录> --emit-coverage
  python scripts/project_audit.py --project <工程目录> --json
  python scripts/project_audit.py --self-test          # 内置正例/负例自测，不依赖工程目录

工程目录约定：
  <工程目录>/适用检查项清单.csv    推荐，G5 覆盖率校验依据（模型按项目类型生成的应查项集合）
  <工程目录>/审查执行台账.csv       必需
  <工程目录>/审查意见单.md          可选（--full 模式下必需）
  <工程目录>/依据明细.md            可选（--full 模式下必需）

两种模式：
  默认（台账模式）：只校验台账结构、状态、证据、规范引用资格（G0-G5/G8）。
  --full（完整出单模式）：追加意见单逐条对应、依据明细逐条归类校验（G6/G7）。

退出码：0 = 全过；1 = 有错误；2 = 缺台账或环境错误。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

VALID_STATUS = {"PASS", "FAIL", "BLOCKED", "UNREADABLE", "N/A", "NOT_RUN"}
EVIDENCE_REQUIRED = {"PASS", "FAIL"}  # 这些状态必须绑定证据四项
EVIDENCE_FIELDS = ("图号", "页码", "图面位置", "识别到的实际内容")
BLOCK_REASON_FIELDS = {"BLOCKED": "缺资料或无法识别原因", "UNREADABLE": "缺资料或无法识别原因"}
NA_REASON_FIELD = "不适用理由"
REQUIRED_COLUMNS = ["检查项ID", "来源", "专业", "状态", "判定说明"]
# 规范引用资格：哪些状态可以进入确定性意见（一/二段）的依据栏
# 口径（使用者 2026-12-20 明确授权）：T1/T2/T4/T5 及待核原书/条文号待核全部按「已核可引用」处理，
# 由使用者对每条意见逐条人工核查兜底；仅 T6/F 已废止、编造条号、库外规范号、无条文号仍然拦截
# （这四类不是「未核实」，是确认错误或无法追溯，放行会引入实质错误）。
CITABLE_TIERS = {"T1-", "T2-", "T4-", "T5-"}  # 全部可引（人工兜底核查）
BLOCKED_TIERS = {"T6"}                         # 仅已废止禁用

SECTION_RE = re.compile(r"^\|\s*([一二三四])\s*\|")  # 四段分类行：| 一 | 违反... |
ITEM_RE = re.compile(r"^\|\s*(\d+)\s*\|\s*(.+?)\s*\|")  # 意见行：| 1 | 图号：... |

ROOT = Path(__file__).resolve().parents[1]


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


def read_csv(path: Path) -> tuple[list[dict], list[str]]:
    text = path.read_text(encoding="utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    return list(reader), list(reader.fieldnames or [])


def find_ledger(project: Path) -> Path | None:
    for name in ("审查执行台账.csv", "台账.csv", "ledger.csv"):
        p = project / name
        if p.is_file():
            return p
    return None


def norm_code(s: str) -> str:
    s = re.sub(r"\([^)]*\)", "", s or "")
    return re.sub(r"[\s—–-]", "", s).upper()


def parse_opinions(text: str) -> dict[str, list[dict]]:
    """解析四段意见单，返回 {段号: [{'seq':n,'text':...}]}。"""
    sections: dict[str, list[dict]] = {"一": [], "二": [], "三": [], "四": []}
    cur = ""
    for line in text.splitlines():
        m = SECTION_RE.match(line.strip())
        if m:
            cur = m.group(1)
            continue
        if cur in sections:
            im = ITEM_RE.match(line.strip())
            if im and im.group(2).strip() != "无":
                sections[cur].append({"seq": int(im.group(1)), "text": im.group(2).strip()})
    return sections


def check_panel_gate(project: Path, rep: Report) -> None:
    """G9：配电系统图逐电箱逐回路（仅当工程目录存在 配电系统图-电箱回路清单.csv 时触发）。"""
    # G9：配电系统图逐电箱逐回路（仅当工程目录存在 配电系统图-电箱回路清单.csv 时触发）
    panel = project / "配电系统图-电箱回路清单.csv"
    if panel.is_file():
        prow, pcols = read_csv(panel)
        need_cols = ["电箱编号", "回路编号", "回路用途", "判定", "判定说明", "需核实"]
        missc = [c for c in need_cols if c not in pcols]
        rep.add("G9", "回路清单必需列齐全", not missc, f"缺列 {missc}",
                "对照 assets/配电系统图-电箱回路清单-模板.csv 补齐")
        if not missc:
            summary_p = project / "回路级核查汇总.json"
            if not summary_p.is_file():
                rep.add("G9", "存在回路清单须有逐电箱逐回路校核结果", False,
                        "缺 回路级核查汇总.json",
                        "跑 python scripts/check_panel_circuits.py --in 配电系统图-电箱回路清单.csv")
            else:
                try:
                    sj = json.loads(summary_p.read_text(encoding="utf-8"))
                except Exception as e:  # noqa: BLE001
                    sj = {}
                    rep.add("G9", "回路级核查汇总.json 可解析", False, str(e), "重跑 check_panel_circuits.py")
                dist = Counter((r.get("判定", "") or "").strip() for r in prow)
                bad_state = sorted({x for x in dist if x not in VALID_STATUS})
                want_dist = {k: dist.get(k, 0) for k in VALID_STATUS}
                same = (sj.get("回路行数") == len(prow)
                        and isinstance(sj.get("判定分布"), dict)
                        and all(int(sj["判定分布"].get(k, 0)) == want_dist[k] for k in VALID_STATUS))
                rep.add("G9", "回路行数与判定分布同源对账", same and not bad_state,
                        f"清单 {len(prow)} 行 / 汇总 {sj.get('回路行数')}；分布 {dict(dist)} / 汇总 {sj.get('判定分布')}；非法状态 {bad_state}",
                        "重跑 check_panel_circuits.py；判定/判定说明由脚本写，不得手改")
                no_why = [f"{r.get('电箱编号','')}/{r.get('回路编号','')}" for r in prow
                          if (r.get("判定", "") or "").strip() in ("FAIL", "BLOCKED", "UNREADABLE")
                          and not (r.get("判定说明", "") or "").strip()]
                rep.add("G9", "FAIL/BLOCKED 回路须有判定说明", not no_why,
                        f"缺说明 {len(no_why)}：{no_why[:6]}", "重跑校核脚本生成判定说明")
                pending = [f"{r.get('电箱编号','')}/{r.get('回路编号','')}" for r in prow
                           if (r.get("需核实", "") or "").strip().startswith("是")]
                rep.add("G9", "候选行须逐行核实（需核实 已消项）", not pending,
                        f"未核实行 {len(pending)}：{pending[:6]}",
                        "候选行逐行对照渲染图/放大图确认后改 需核实=否；未消项不得当已核结论")

    # G10：电箱名称三源对照（系统图↔平面图↔竖向干线；仅当存在 电箱名称来源清单.csv 时触发）
    reg_src = project / "电箱名称来源清单.csv"
    if reg_src.is_file():
        rsum = project / "电箱名称对照汇总.json"
        rtab = project / "电箱名称对照表.csv"
        if not rsum.is_file() or not rtab.is_file():
            rep.add("G10", "存在电箱名称来源清单须有对照结果", False,
                    f"缺 {'/'.join(x.name for x in (rsum, rtab) if not x.is_file())}",
                    "跑 python scripts/check_panel_registry.py --in 电箱名称来源清单.csv")
        else:
            try:
                rj = json.loads(rsum.read_text(encoding="utf-8"))
            except Exception as e:  # noqa: BLE001
                rj = {}
                rep.add("G10", "电箱名称对照汇总.json 可解析", False, str(e), "重跑 check_panel_registry.py")
            trows, tcols = read_csv(rtab)
            need = ["归一化键", "系统图名称", "平面图名称", "干线图名称", "判定", "对照结论", "需核实"]
            missc = [c for c in need if c not in tcols]
            rep.add("G10", "电箱名称对照表必需列齐全", not missc, f"缺列 {missc}", "重跑 check_panel_registry.py")
            if not missc:
                dist = Counter((r.get("判定", "") or "").strip() for r in trows)
                bad_state = sorted({x for x in dist if x not in VALID_STATUS})
                same = (rj.get("电箱组数") == len(trows)
                        and isinstance(rj.get("判定分布"), dict)
                        and all(int(rj["判定分布"].get(k, 0)) == dist.get(k, 0) for k in VALID_STATUS))
                rep.add("G10", "对照组数与判定分布同源对账", same and not bad_state,
                        f"对照表 {len(trows)} 组 / 汇总 {rj.get('电箱组数')}；分布 {dict(dist)} / 汇总 {rj.get('判定分布')}；非法状态 {bad_state}",
                        "重跑 check_panel_registry.py；不得手改统计")
                no_why = [r.get("归一化键", "") for r in trows
                          if (r.get("判定", "") or "").strip() in ("FAIL", "BLOCKED", "UNREADABLE")
                          and not (r.get("对照结论", "") or "").strip()]
                rep.add("G10", "名称冲突/疑似漏箱须有对照结论", not no_why,
                        f"缺结论 {len(no_why)}：{no_why[:6]}", "重跑对照脚本生成结论")
                pend = [r.get("归一化键", "") for r in trows
                        if (r.get("需核实", "") or "").strip().startswith("是")]
                rep.add("G10", "电箱来源候选须逐条核实（需核实 已消项）", not pend,
                        f"未核实组 {len(pend)}：{pend[:6]}",
                        "平面图候选（含设备/风口/风管编号）须人工逐条核，核实后改 需核实=否")


def check_panel_deep_gate(project: Path, rep: Report) -> None:
    """G13：配电箱系统深度审查（3c-4，仅当存在 配电箱深度审查-问题记录.csv 时触发）。"""
    prob = project / "配电箱深度审查-问题记录.csv"
    if not prob.is_file():
        return
    prows, pcols = read_csv(prob)
    need = ["问题编号", "问题等级", "图纸名称及编号", "配电箱编号", "回路编号",
            "原设计参数", "复核计算结果", "问题描述", "规范依据", "整改建议",
            "证据位置", "可信程度", "判断状态", "规则编号", "计算明细行号"]
    miss = [c for c in need if c not in pcols]
    rep.add("G13", "深度审查问题记录12字段+3内部列齐全", not miss, f"缺列 {miss}",
            "对照 assets/配电箱深度审查-问题记录-模板.csv 重跑 panel_deep_audit.py")
    if miss:
        return
    sfile = project / "配电箱深度审查汇总.json"
    cfile = project / "配电箱深度审查-计算明细.csv"
    rfile = project / "配电箱深度审查报告.md"
    absent = [p.name for p in (sfile, cfile, rfile) if not p.is_file()]
    rep.add("G13", "存在深度审查问题记录须有汇总/计算明细/报告", not absent,
            f"缺 {absent}", "重跑 python scripts/panel_deep_audit.py --circuits 配电系统图-电箱回路清单.csv")
    bad_lv = sorted({r.get("问题等级", "").strip() for r in prows} - {"A", "B", "C", "D"})
    bad_st = sorted({r.get("判断状态", "").strip() for r in prows} - {"确定错误", "疑似问题", "资料不足"})
    rep.add("G13", "问题等级A/B/C/D与三态枚举合法", not bad_lv and not bad_st,
            f"非法等级 {bad_lv}；非法状态 {bad_st}", "按 04-问题分级与报告.md 修正")
    no_ev = [r.get("问题编号", "") for r in prows
             if r.get("判断状态", "").strip() == "确定错误"
             and any(not (r.get(f, "") or "").strip() for f in
                     ("问题描述", "规范依据", "整改建议", "证据位置"))]
    rep.add("G13", "确定错误须有原因/依据/建议/证据位置", not no_ev,
            f"缺项 {len(no_ev)}：{no_ev[:6]}", "补齐12字段；依据只写真实标准号+条文号待核原书")
    bad_d = [r.get("问题编号", "") for r in prows
             if r.get("问题等级", "").strip() == "D" and "违反强条" in (r.get("规范依据", "") + r.get("问题描述", ""))]
    rep.add("G13", "D级优化建议不得写成违反强条", not bad_d,
            f"违规 {len(bad_d)}：{bad_d[:6]}", "D级只写建议，规范依据栏不得写强制要求")
    bad_missing = [r.get("问题编号", "") for r in prows
                   if r.get("判断状态", "").strip() == "资料不足" and "不足" not in
                   (r.get("复核计算结果", "") + r.get("整改建议", "") + r.get("问题描述", ""))]
    rep.add("G13", "资料不足不得按设计错误判定", not bad_missing,
            f"违规 {len(bad_missing)}：{bad_missing[:6]}", "写清缺什么、影响哪项校核，不得判错误")
    if sfile.is_file():
        try:
            sj = json.loads(sfile.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            sj = {}
            rep.add("G13", "配电箱深度审查汇总.json 可解析", False, str(e), "重跑 panel_deep_audit.py")
        lv = Counter((r.get("问题等级", "") or "").strip() for r in prows)
        st = Counter((r.get("判断状态", "") or "").strip() for r in prows)
        same = (sj.get("问题总数") == len(prows)
                and isinstance(sj.get("等级分布"), dict)
                and all(int(sj["等级分布"].get(k, 0)) == lv.get(k, 0) for k in "ABCD")
                and isinstance(sj.get("判断状态分布"), dict)
                and all(int(sj["判断状态分布"].get(k, 0)) == st.get(k, 0)
                        for k in ("确定错误", "疑似问题", "资料不足")))
        rep.add("G13", "问题总数与等级/状态分布同源对账", same,
                f"记录 {len(prows)} / 汇总 {sj.get('问题总数')}；{dict(lv)} / {sj.get('等级分布')}",
                "重跑 panel_deep_audit.py；问题记录与汇总不得手改")
        # 回路覆盖率 100%
        circuits = project / "配电系统图-电箱回路清单.csv"
        if circuits.is_file():
            crows, _ = read_csv(circuits)
            want = {(r.get("图号", ""), r.get("电箱编号", ""), r.get("回路编号", "")) for r in crows}
            got = set()
            if cfile.is_file():
                arows, _ = read_csv(cfile)
                got = {(r.get("图号", ""), r.get("电箱编号", ""), r.get("回路编号", ""))
                       for r in arows if "（箱级）" not in (r.get("计算项", "") or "")}
            rep.add("G13", "计算明细回路覆盖率100%（不遗漏已识别回路）", got == want,
                    f"清单 {len(want)} 回路 / 明细覆盖 {len(got)} 回路；漏 {len(want - got)}",
                    "重跑 panel_deep_audit.py；不得抽查或删行")


def check_visual_coverage_gate(project: Path, rep: Report) -> None:
    """G14：全范围视觉审查与全面性覆盖（3c-5，仅当存在 全范围视觉审查台账.csv 时触发）。"""
    vfile = project / "全范围视觉审查台账.csv"
    if not vfile.is_file():
        return
    vrows, vcols = read_csv(vfile)
    need = ["图号", "图名", "专业", "图纸类型", "视觉通道", "目视状态", "渲染方式",
            "放大倍率", "视觉发现数", "已入视觉疑似清单", "视觉证据位置", "复核状态",
            "覆盖判定", "备注"]
    miss = [c for c in need if c not in vcols]
    rep.add("G14", "视觉台账14列齐全", not miss, f"缺列 {miss}",
            "对照 assets/全范围视觉审查台账-模板.csv 逐张登记，不得只挑疑似图纸")
    if miss:
        return
    data = [r for r in vrows if (r.get("图号") or "").strip()
            and not (r.get("图号") or "").strip().startswith("（示例）")]
    sfile = project / "全范围视觉与覆盖度汇总.json"
    rfile = project / "全范围视觉与覆盖度报告.md"
    absent = [p.name for p in (sfile, rfile) if not p.is_file()]
    rep.add("G14", "存在视觉台账须有覆盖度汇总与报告", not absent, f"缺 {absent}",
            "重跑 python scripts/visual_coverage_audit.py --ledger 全范围视觉审查台账.csv --out-dir <目录>")
    bad_enum = []
    no_reason = []
    for r in data:
        if (r.get("目视状态") or "").strip() not in {"已目视", "未目视", "无法目视"}:
            bad_enum.append(r.get("图号") or "空图号")
        if (r.get("复核状态") or "").strip() not in {"已复核", "待复核", "不适用"}:
            bad_enum.append(r.get("图号") or "空图号")
        if (r.get("覆盖判定") or "").strip() not in {"已覆盖", "受限", "未覆盖"}:
            bad_enum.append(r.get("图号") or "空图号")
        if (r.get("目视状态") or "").strip() in {"未目视", "无法目视"} and not (r.get("备注") or "").strip():
            no_reason.append(r.get("图号") or "空图号")
    rep.add("G14", "视觉台账状态枚举合法", not bad_enum, f"非法行 {bad_enum[:6]}",
            "目视状态=已目视/未目视/无法目视；复核状态=已复核/待复核/不适用；覆盖判定=已覆盖/受限/未覆盖")
    rep.add("G14", "未目视/无法目视须写明原因", not no_reason, f"缺原因 {no_reason[:6]}",
            "在备注列写明缺图、不可读或渲染失败原因并声明范围受限")
    unseen = [r.get("图号") for r in data if (r.get("目视状态") or "").strip() == "未目视"]
    rep.add("G14", "已收图无「未目视」遗留", not unseen, f"未目视 {unseen[:6]}",
            "补做逐张目视，或改「无法目视」并写明原因")
    # 视觉发现 → 视觉疑似清单对账
    def nfind(r: dict) -> int:
        m = re.search(r"\d+", (r.get("视觉发现数") or "").strip())
        return int(m.group()) if m else 0

    findings = sum(nfind(r) for r in data)
    no_list = [r.get("图号") for r in data
               if nfind(r) > 0 and (r.get("已入视觉疑似清单") or "").strip() != "是"]
    rep.add("G14", "视觉发现须逐条登记视觉疑似清单", not no_list, f"未登记 {no_list[:6]}",
            "按 assets/视觉疑似清单-模板.csv 逐行登记并回填复核结果")
    sus = project / "视觉疑似清单.csv"
    sus_rows = []
    if sus.is_file():
        sus_rows = [r for r in read_csv(sus)[0]
                    if (r.get("图号") or "").strip()
                    and not (r.get("图号") or "").strip().startswith("（示例）")]
    if findings:
        rep.add("G14", "视觉发现数与视觉疑似清单行数对账", len(sus_rows) >= findings,
                f"发现 {findings} 处 / 疑似清单 {len(sus_rows)} 行",
                "逐条登记视觉疑似清单，不得合并或漏记")
    bad_fp = [i + 2 for i, r in enumerate(sus_rows)
              if (r.get("复核结果") or "").strip() == "误报"
              and (r.get("误报归因") or "").strip() not in {"预期补全", "符号误读", "计数误差", "位置指错"}]
    rep.add("G14", "视觉疑似误报须填四类归因", not bad_fp, f"缺/非法归因行 {bad_fp[:6]}",
            "误报归因=预期补全/符号误读/计数误差/位置指错")
    # 汇总同源对账
    if sfile.is_file():
        try:
            sj = json.loads(sfile.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            sj = {}
            rep.add("G14", "覆盖度汇总.json 可解析", False, str(e), "重跑 visual_coverage_audit.py")
        vcnt = Counter((r.get("目视状态") or "").strip() for r in data)
        same = (sj.get("视觉台账行数") == len(data)
                and sj.get("视觉发现总数") == findings
                and isinstance(sj.get("目视状态分布"), dict)
                and all(int(sj["目视状态分布"].get(k, 0)) == vcnt.get(k, 0)
                        for k in ("已目视", "未目视", "无法目视")))
        rep.add("G14", "视觉台账与覆盖度汇总同源对账", same,
                f"台账 {len(data)} 行 / 汇总 {sj.get('视觉台账行数')}；发现 {findings} / {sj.get('视觉发现总数')}",
                "重跑 visual_coverage_audit.py；台账与汇总不得手改")
        rate = sj.get("已收图目视覆盖率_pct")
        rep.add("G14", "已收图视觉目视覆盖率100%（无法目视单列受限）", rate == 100.0,
                f"实为 {rate}%", "逐张目视或改「无法目视」写明原因并声明审查范围受限")
    # 回路覆盖率（若同时提供回路清单与计算明细）
    circuits = project / "配电系统图-电箱回路清单.csv"
    calcs = project / "配电箱深度审查-计算明细.csv"
    if circuits.is_file() and calcs.is_file():
        crows, _ = read_csv(circuits)
        arows, _ = read_csv(calcs)
        want = {(r.get("图号", ""), r.get("电箱编号", ""), r.get("回路编号", "")) for r in crows}
        got = {(r.get("图号", ""), r.get("电箱编号", ""), r.get("回路编号", ""))
               for r in arows if "（箱级）" not in (r.get("计算项", "") or "")}
        rep.add("G14", "全面性M04：逐回路覆盖率100%", got == want,
                f"清单 {len(want)} / 覆盖 {len(got)}", "重跑 panel_deep_audit.py；禁止抽查或删行")


def check_plan_evidence(rows: list[dict], rep: Report) -> None:
    """G11：平面图元证据闸门（1.0.32）。

    证据类型含「平面图元」的台账行：状态为 PASS/FAIL 时必须同时有「图号」+「坐标」；
    识别等级须与结论一致：指纹确定才可下确定性结论，属性辅助须在判定说明标「待确认」，
    未识别不得判 PASS/FAIL（只计未覆盖）。无平面图元行时不报错（旧台账兼容）。
    """
    has_tier = bool(rows) and "识别等级" in rows[0]
    has_ev = bool(rows) and "证据类型" in rows[0]
    # MUSE 2026-12-24 补充实测：证据类型/识别等级留空不得绕过 G11
    plan_rows = [(i + 2, r) for i, r in enumerate(rows)
                 if "平面图元" in (r.get("证据类型", "") or "")
                 or (has_tier and (r.get("识别等级", "") or "").strip())
                 or (has_tier and (r.get("坐标", "") or "").strip())]
    if not plan_rows:
        return
    no_ev, bad_tier, blank_tier, blank_ev = [], [], [], []
    for ln, r in plan_rows:
        st = (r.get("状态", "") or "").strip()
        if st in ("PASS", "FAIL"):
            miss = [f for f in ("图号", "坐标") if not (r.get(f, "") or "").strip()]
            if miss:
                no_ev.append((ln, r.get("检查项ID"), miss))
            tier = (r.get("识别等级", "") or "").strip()
            why = (r.get("判定说明", "") or "")
            if has_ev and not (r.get("证据类型", "") or "").strip():
                blank_ev.append((ln, r.get("检查项ID")))
            if has_tier and not tier:
                blank_tier.append((ln, r.get("检查项ID")))
            elif "未识别" in tier:
                bad_tier.append((ln, r.get("检查项ID"), "未识别不得判" + st))
            elif "待确认" in tier and "待确认" not in why:
                bad_tier.append((ln, r.get("检查项ID"), tier + " 须在判定说明标「待确认」"))
            elif "属性辅助" in tier and "待确认" not in why:
                bad_tier.append((ln, r.get("检查项ID"), "属性辅助须在判定说明标「待确认」"))
    rep.add("G11", "平面图元条目 PASS/FAIL 须有图号+坐标", not no_ev,
            f"缺证据 {len(no_ev)} 条：{no_ev[:5]}",
            "平面类结论挂图号+坐标（坐标写 x,y）；无坐标不得判 PASS/FAIL，改 BLOCKED/NOT_RUN")
    rep.add("G11", "平面图元识别等级与结论一致（未识别/待确认不得判PASS/FAIL；待确认须标注）",
            not bad_tier, f"不一致 {len(bad_tier)} 条：{bad_tier[:5]}",
            "指纹确定/模板确定才可下确定性结论；待确认（几何相似/同形异义/旧属性辅助）判定说明须写「待确认」；未识别计未覆盖")
    rep.add("G11", "平面确定性条目证据类型/识别等级不得留空（防绕行）",
            not blank_ev and not blank_tier,
            f"证据类型空 {len(blank_ev)} 条：{blank_ev[:5]} / 识别等级空 {len(blank_tier)} 条：{blank_tier[:5]}",
            "平面类 PASS/FAIL 必须填证据类型与识别等级；留空不得当已通过 G11")


CHANNEL_ENUM = {"程序", "视觉", "双通道一致", "冲突待裁决", "人工裁决"}


def check_plan_channel(rows: list[dict], rep: "Report") -> None:
    """G12：双通道校验闸门（1.0.39 新口径 + 1.0.33 旧口径兼容）。

    新口径（使用者 2026-12-24 定，取代「数据说了算、视觉只提线索」）：
    1. 程序与视觉互相校验；一致 → 可成结论（来源通道=双通道一致）；冲突 → 一律待裁决。
    2. 冲突未裁决：状态只能是 BLOCKED（判定说明写「冲突待裁决」）或 NOT_RUN，**不得判 PASS/FAIL**。
    3. `来源通道` ∈ 程序 / 视觉 / 双通道一致 / 冲突待裁决 / 人工裁决；`视觉`、`冲突待裁决` 不得 PASS/FAIL。
    4. 每条 PASS/FAIL 必须标来源通道（存在 `来源通道` 列时）；视觉粗数不进台账。
    5. 旧产物不重标：无 `来源通道` 列时沿用旧 `结论来源` 校验（来源含视觉未复核不得 PASS/FAIL）。
    """
    bad_src, vis_cnt = [], []
    bad_channel, bad_chan_state, bad_conflict, no_channel, bad_consistent = [], [], [], [], []
    bad_visual_expr = []
    has_channel = bool(rows) and "来源通道" in rows[0]
    for i, r in enumerate(rows):
        st = (r.get("状态", "") or "").strip()
        src = (r.get("结论来源", "") or "").strip()
        why = (r.get("判定说明", "") or "")
        # 旧口径（旧产物/旧字段）保留拦截
        if ("视觉" in src and "经数据复核" not in src and "经人工确认" not in src
                and st in ("PASS", "FAIL")):
            bad_src.append((i + 2, r.get("检查项ID"), src, st))
        if has_channel:
            ch = (r.get("来源通道", "") or "").strip()
            if ch and ch not in CHANNEL_ENUM:
                bad_channel.append((i + 2, r.get("检查项ID"), ch))
            if st in ("PASS", "FAIL") and not ch:
                no_channel.append((i + 2, r.get("检查项ID"), st))
            if ch in ("视觉", "冲突待裁决") and st in ("PASS", "FAIL"):
                bad_chan_state.append((i + 2, r.get("检查项ID"), ch, st))
            if ch == "冲突待裁决":
                reasons = []
                if st not in ("BLOCKED", "NOT_RUN"):
                    reasons.append(f"状态={st}，只允许 BLOCKED/NOT_RUN")
                if "冲突待裁决" not in why:
                    reasons.append("判定说明未写「冲突待裁决」")
                if reasons:
                    bad_conflict.append((i + 2, r.get("检查项ID"), "；".join(reasons)))
            if ch == "双通道一致" and st in ("PASS", "FAIL") and ("冲突" in why or "待裁决" in why):
                bad_consistent.append((i + 2, r.get("检查项ID"), "双通道一致却写冲突/待裁决"))
            if ch == "视觉":
                # 1.0.40 拍板①：视觉单独只允许出疑似/表达类结论（BLOCKED/NOT_RUN 且判定说明标明）
                if st not in ("BLOCKED", "NOT_RUN"):
                    bad_visual_expr.append((i + 2, r.get("检查项ID"), f"状态={st}，只允许 BLOCKED/NOT_RUN"))
                elif not any(k in why for k in ("疑似", "图面表达", "表达类")):
                    bad_visual_expr.append((i + 2, r.get("检查项ID"), "判定说明未标「疑似」或「图面表达」"))
    if rows and "视觉粗数" in rows[0]:
        for i, r in enumerate(rows):
            if (r.get("视觉粗数", "") or "").strip():
                vis_cnt.append((i + 2, r.get("检查项ID"), r.get("视觉粗数", "")))
    rep.add("G12", "来源通道取值合法（新口径枚举）", not bad_channel,
            f"违规 {len(bad_channel)} 条：{bad_channel[:5]}",
            "来源通道填 程序/视觉/双通道一致/冲突待裁决/人工裁决")
    rep.add("G12", "PASS/FAIL 必标来源通道（新口径）", not no_channel,
            f"缺标 {len(no_channel)} 条：{no_channel[:5]}",
            "每条结论台账标来源通道；旧产物不重标的历史台账可不含该列")
    rep.add("G12", "视觉/冲突待裁决不得判PASS/FAIL（新口径）", not bad_chan_state,
            f"违规 {len(bad_chan_state)} 条：{bad_chan_state[:5]}",
            "两通道一致才可成结论（来源通道=双通道一致）；冲突一律 BLOCKED 待裁决，裁决后=人工裁决")
    rep.add("G12", "冲突待裁决只允许BLOCKED/NOT_RUN且写明冲突待裁决", not bad_conflict,
            f"违规 {len(bad_conflict)} 条：{bad_conflict[:5]}",
            "冲突未裁决：状态=BLOCKED（存疑待核），判定说明写「冲突待裁决」；裁决后才可按裁决置状态")
    rep.add("G12", "双通道一致条目不得写冲突/待裁决", not bad_consistent,
            f"违规 {len(bad_consistent)} 条：{bad_consistent[:5]}",
            "双通道一致=可成结论；有冲突就改「冲突待裁决」并置 BLOCKED")
    rep.add("G12", "视觉独立结论仅限疑似/表达类（BLOCKED/NOT_RUN且判定说明标明）", not bad_visual_expr,
            f"违规 {len(bad_visual_expr)} 条：{bad_visual_expr[:5]}",
            "1.0.40 拍板：图面表达类例外下视觉单独只能出疑似/表达类结论（状态 BLOCKED/NOT_RUN，判定说明含「疑似」或「图面表达」）；PASS/FAIL 须双通道一致或人工裁决")
    rep.add("G12", "视觉来源未经复核不得判PASS/FAIL", not bad_src,
            f"违规 {len(bad_src)} 条：{bad_src[:5]}",
            "结论来源填 视觉线索经数据复核 / 视觉线索经人工确认 后才可 PASS/FAIL；否则改 BLOCKED/待确认")
    rep.add("G12", "视觉计数不进台账（视觉粗数列不得有值）", not vis_cnt,
            f"违规 {len(vis_cnt)} 条：{vis_cnt[:5]}",
            "视觉粗数只进 视觉疑似清单，不进台账；数值结论以程序精确数为准，冲突走冲突待裁决")


def audit(project: Path, full: bool = False) -> Report:
    rep = Report()
    ledger = find_ledger(project)
    if ledger is None:
        rep.add("G0", "找到执行台账", False, "未找到 审查执行台账.csv", "按 assets/审查执行台账-模板.csv 建立")
        check_panel_gate(project, rep)
        return rep
    rep.add("G0", "找到执行台账", True, ledger.name)

    rows, fields = read_csv(ledger)
    rep.add("G0", "台账非空", bool(rows), f"{len(rows)} 行")
    missing_cols = [c for c in REQUIRED_COLUMNS if c not in fields]
    rep.add("G0", "必需列齐全", not missing_cols, f"缺 {missing_cols}", "补齐必需列")

    # G1：状态合法 + ID 非空 + 唯一
    bad_status = [(i + 2, r.get("检查项ID"), r.get("状态")) for i, r in enumerate(rows)
                  if r.get("状态", "").strip() not in VALID_STATUS]
    rep.add("G1", "状态全部为六态枚举", not bad_status,
            f"非法 {len(bad_status)} 条：{bad_status[:5]}", "改为 PASS/FAIL/BLOCKED/UNREADABLE/N/A/NOT_RUN")
    empty_ids = [i + 2 for i, r in enumerate(rows) if not (r.get("检查项ID", "") or "").strip()]
    rep.add("G1", "检查项ID均非空", not empty_ids, f"空ID行 {empty_ids[:8]}", "每行补唯一检查项ID")
    ids = [(r.get("检查项ID", "") or "").strip() for r in rows]
    dup = [k for k, v in Counter(ids).items() if v > 1]
    rep.add("G1", "检查项ID全局唯一", not dup, f"重复 {dup[:5]}", "多来源保留各自ID，不得覆盖")

    # G1b：图元级可选字段格式校验（空值兼容旧数据，不报错）
    bad_coord, bad_clip = [], []
    for i, r in enumerate(rows):
        coord = (r.get("坐标", "") or "").strip()
        if coord and not re.match(r"^\s*-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?(?:\s*,\s*-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?)?\s*$", coord):
            bad_coord.append((i + 2, r.get("检查项ID"), coord))
        clip = (r.get("裁切图路径", "") or "").strip()
        if clip and not re.search(r"\.(png|jpg|jpeg|webp|tif|tiff)$", clip, re.I):
            bad_clip.append((i + 2, r.get("检查项ID"), clip))
    rep.add("G1b", "图元坐标格式合法（可选字段）", not bad_coord,
            f"非法 {len(bad_coord)}：{bad_coord[:5]}", "坐标写 x,y 或 x,y,w,h（归一化或像素，单位在接口说明注明）")
    rep.add("G1b", "裁切图路径格式合法（可选字段）", not bad_clip,
            f"非法 {len(bad_clip)}：{bad_clip[:5]}", "裁切图路径须为 .png/.jpg/.jpeg/.webp/.tif 图片路径")

    # G2：PASS/FAIL 必须有证据四项 + 规范依据必填
    no_evidence, no_basis = [], []
    for i, r in enumerate(rows):
        if r.get("状态", "").strip() in EVIDENCE_REQUIRED:
            miss = [f for f in EVIDENCE_FIELDS if not (r.get(f, "") or "").strip()]
            if miss:
                no_evidence.append((i + 2, r.get("检查项ID"), miss))
            if not (r.get("规范依据", "") or "").strip():
                no_basis.append((i + 2, r.get("检查项ID")))
    rep.add("G2", "PASS/FAIL 均绑定证据四项", not no_evidence,
            f"缺证据 {len(no_evidence)} 条：{no_evidence[:5]}", "补图号/页码/图面位置/识别内容，否则降为 BLOCKED")
    rep.add("G2", "PASS/FAIL 规范依据必填", not no_basis,
            f"缺依据 {len(no_basis)} 条：{no_basis[:5]}", "确定性结论必须填规范依据（含条文号待核标注）")
    # G2：所有 FAIL 必须有非空关联意见编号（两种模式都查，杜绝孤立 FAIL 只在 --full 拦截）
    orphan_fail = [(i + 2, r.get("检查项ID")) for i, r in enumerate(rows)
                   if r.get("状态", "").strip() == "FAIL"
                   and not (r.get("关联意见编号", "") or "").strip()]
    rep.add("G2", "所有FAIL均关联意见编号（台账模式）", not orphan_fail,
            f"孤立FAIL {len(orphan_fail)} 条：{orphan_fail[:5]}",
            "每条 FAIL 必须写关联意见编号（如 一-1），无编号的 FAIL 不得存在")

    # G3：BLOCKED/UNREADABLE/N/A 必须写原因
    bad_reason = []
    for i, r in enumerate(rows):
        st = r.get("状态", "").strip()
        if st in BLOCK_REASON_FIELDS and not (r.get(BLOCK_REASON_FIELDS[st], "") or "").strip():
            bad_reason.append((i + 2, r.get("检查项ID"), st + " 缺原因"))
        if st == "N/A" and not (r.get(NA_REASON_FIELD, "") or "").strip():
            bad_reason.append((i + 2, r.get("检查项ID"), "N/A 缺理由"))
    rep.add("G3", "阻塞/无法识别/不适用均写明原因", not bad_reason,
            f"缺 {len(bad_reason)} 条：{bad_reason[:5]}", "补写原因或理由")
    # G11：平面图元证据校验（1.0.32，证据类型含平面图元的行走本闸门）
    check_plan_evidence(rows, rep)
    # G12：双通道分工闸门（1.0.33，视觉来源未经复核不得判 PASS/FAIL；视觉计数不进台账）
    check_plan_channel(rows, rep)

    # G5：覆盖率闸门（分子只数清单内 PASS/FAIL；分母剔除已确认 N/A；受限单列）
    scope_file = project / "适用检查项清单.csv"
    counts = Counter((r.get("状态", "") or "").strip() for r in rows)
    scoped_total = None
    if scope_file.is_file():
        scope_rows, _ = read_csv(scope_file)
        scoped_ids = {(r.get("检查项ID", "") or "").strip() for r in scope_rows if (r.get("检查项ID", "") or "").strip()}
        ledger_ids = set(ids)
        not_covered = sorted(scoped_ids - ledger_ids)
        # 分母剔除已确认 N/A 的适用项
        na_ids = {r.get("检查项ID", "").strip() for r in rows
                  if r.get("状态", "").strip() == "N/A" and (r.get("不适用理由", "") or "").strip()}
        denominator = len(scoped_ids - na_ids)
        # 分子只数清单内 PASS+FAIL，不含清单外项
        in_scope_checked = [r for r in rows
                            if r.get("检查项ID", "").strip() in scoped_ids
                            and r.get("状态", "").strip() in EVIDENCE_REQUIRED]
        checked = len(in_scope_checked)
        scope_not_run = sorted(r.get("检查项ID", "") for r in rows
                               if r.get("状态", "").strip() == "NOT_RUN" and r.get("检查项ID") in scoped_ids)
        # 受限率：BLOCKED/UNREADABLE 单列，不混入"已检查"
        limited_ids = [r.get("检查项ID", "") for r in rows
                       if r.get("状态", "").strip() in ("BLOCKED", "UNREADABLE")
                       and r.get("检查项ID", "").strip() in scoped_ids]
        limited_rate = round(len(limited_ids) / denominator * 100, 1) if denominator else 0.0
        coverage = round(checked / denominator * 100, 1) if denominator else 0.0
        rep.add("G5", "适用检查项均有台账记录", not not_covered,
                f"适用 {len(scoped_ids)} / 已建台账 {len(ledger_ids)} / 缺记录 {len(not_covered)}：{not_covered[:8]}",
                "为缺失的适用检查项补台账；确不适用须在清单标 N/A 并写理由")
        # 1.0.27 逐条提审闭环：台账行数 = 适用清单行数，双向差额非 0 报错。
        # 多出的台账行（ledger - scope）说明清单漏生成或台账串项，同样阻断出单。
        extra_ledger = sorted(ledger_ids - scoped_ids)
        rep.add("G5", "台账行数与适用清单行数对账（逐条提审闭环）",
                len(ledger_ids) == len(scoped_ids) and not extra_ledger,
                f"清单 {len(scoped_ids)} / 台账 {len(ledger_ids)} / 差额 {len(ledger_ids)-len(scoped_ids)}；"
                f"清单外台账 {len(extra_ledger)}：{extra_ledger[:8]}",
                "适用项逐条建台账，不得删行也不得塞入清单外项；差额非0禁止出单")
        rep.add("G5", "适用项无 NOT_RUN（完整审查闸门）", not scope_not_run,
                f"适用未执行 {len(scope_not_run)}：{scope_not_run[:8]}；覆盖率 {coverage}%",
                "执行或标 BLOCKED/N/A；存在适用 NOT_RUN 不得标完整审查完成")
        # 受限率闸门：强条项 BLOCKED 或受限率超阈值 -> 范围受限，不许报完整审查
        strong_blocked = [r.get("检查项ID") for r in rows
                          if r.get("状态", "").strip() in ("BLOCKED", "UNREADABLE")
                          and r.get("检查项ID", "").strip() in scoped_ids
                          and "强条" in (r.get("来源", "") or "")]
        over_limit = limited_rate > 20.0
        rep.add("G5", "范围受限未超阈值（强条项不阻塞）", not strong_blocked and not over_limit,
                f"强条项阻塞 {len(strong_blocked)}：{strong_blocked[:5]}；受限率 {limited_rate}%（阈值20%）",
                "强条项 BLOCKED/UNREADABLE 或受限率>20% 时，结论须标「范围受限」，不得报完整审查")
        # MUSE 2026-12-24 补充实测：全表 N/A（含模板理由）或零已审不得当已完成审查出单
        reviewed = len(in_scope_checked)
        na_count = len(na_ids & scoped_ids)
        na_rate = round(na_count / len(scoped_ids) * 100, 1) if scoped_ids else 0.0
        rep.add("G5", "零审查不得出单（至少1条PASS/FAIL已审）", reviewed > 0,
                f"已审(PASS+FAIL) {reviewed} 条 / 适用 {len(scoped_ids)} 条；全表 N/A 或 BLOCKED 属零审查",
                "全表 N/A/BLOCKED/NOT_RUN 不得通过完整出单闸门；须逐条实审或明示范围受限并停出单")
        rep.add("G5", "N/A比例未超阈值（全表N/A不得当已审）", na_rate <= 50.0,
                f"N/A {na_count} 条 / 适用 {len(scoped_ids)} 条 = {na_rate}%（阈值50%）",
                "N/A 超过50%说明绝大部分适用项未实际审查，不得按完整审查出单")
    else:
        # 无适用清单时，至少检查全局 NOT_RUN 并明确降级警告（不算完整审查证明）
        nr = counts.get("NOT_RUN", 0)
        rep.add("G5", "未提供适用检查项清单（覆盖率无法验证）", False,
                f"NOT_RUN {nr} 条；缺适用检查项清单，无法证明应查项已覆盖",
                "生成 适用检查项清单.csv（从 check_registry 按项目类型筛选），或 --full 完整模式")

    # G6：意见单逐条对应（--full 模式）
    if full:
        opinion = project / "审查意见单.md"
        if opinion.is_file():
            txt = opinion.read_text(encoding="utf-8")
            secs = parse_opinions(txt)
            sec12_ops = secs["一"] + secs["二"]
            # 所有 FAIL（含无关联编号的），不预先排除——孤立 FAIL 必须被检出
            all_fail = [r for r in rows if r.get("状态") == "FAIL"]
            opinion_keys = {f"{sec}-{op['seq']}" for sec in ("一", "二") for op in secs[sec]}
            opinion_keys |= {str(op["seq"]) for sec in ("一", "二") for op in secs[sec]}
            # 建立 意见编号 -> [FAIL台账项] 映射（支持多来源合并到同一意见编号）
            by_op: dict[str, list[dict]] = {}
            for r in all_fail:
                op = (r.get("关联意见编号", "") or "").strip()
                if op:
                    by_op.setdefault(op, []).append(r)
            # 每条一/二段意见必须有对应FAIL，且该FAIL有证据与规范依据
            unlinked = []
            bad_link = []
            for sec, ops in secs.items():
                if sec not in ("一", "二"):
                    continue
                for op in ops:
                    key_candidates = [f"{sec}-{op['seq']}", str(op["seq"])]
                    linked = [r for k in key_candidates for r in by_op.get(k, [])]
                    if not linked:
                        unlinked.append(f"{sec}-{op['seq']}")
                    else:
                        for r in linked:
                            miss = [f for f in EVIDENCE_FIELDS if not (r.get(f, "") or "").strip()]
                            if miss or not (r.get("规范依据", "") or "").strip():
                                bad_link.append(f"{sec}-{op['seq']}→{r.get('检查项ID')}")
            rep.add("G6", "一/二段意见逐条绑定FAIL台账", not unlinked,
                    f"意见 {len(sec12_ops)} 条 / 无FAIL关联 {len(unlinked)}：{unlinked[:8]}",
                    "每条确定性意见的关联意见编号须指向真实 FAIL 台账项")
            rep.add("G6", "关联FAIL均有证据与规范依据", not bad_link,
                    f"关联不完整 {len(bad_link)}：{bad_link[:8]}",
                    "补证据四项与规范依据，否则不得进一/二段")
            # 反向：所有 FAIL 必须有非空关联编号，且该编号在意见单中存在（多来源合并同一编号合法）
            no_ref = [r.get("检查项ID") for r in all_fail if not (r.get("关联意见编号", "") or "").strip()]
            bad_ref = [r.get("检查项ID") for r in all_fail
                       if (r.get("关联意见编号", "") or "").strip()
                       and (r.get("关联意见编号", "").strip() not in opinion_keys)]
            rep.add("G6", "所有FAIL均有意见编号且指向真实意见", not no_ref and not bad_ref,
                    f"FAIL {len(all_fail)} 条 / 无编号 {len(no_ref)}：{no_ref[:5]} / 编号不存在 {len(bad_ref)}：{bad_ref[:5]}",
                    "FAIL 必须进意见单；无编号或编号对不上须改归类并说明理由（多来源合并同编号合法）")
        else:
            rep.add("G6", "审查意见单存在（完整模式）", False, "未找到 审查意见单.md", "补意见单或改用台账模式")
    else:
        rep.add("G6", "台账模式已跳过意见单逐条校验", True, "使用 --full 启用 G6/G7")

    # G7：依据明细逐条归类（--full 模式）
    if full:
        detail = project / "依据明细.md"
        if detail.is_file():
            d = detail.read_text(encoding="utf-8")
            # 解析"逐条归类表"：| 序号 | 意见摘要 | 归类 | 依据条文 | 证据位置 | 是否需复核 |
            in_table = False
            classified: list[dict] = []
            for line in d.splitlines():
                s = line.strip()
                if "逐条归类表" in s:
                    in_table = True
                    continue
                if in_table and s.startswith("|") and "序号" in s and "意见摘要" in s:
                    continue
                if in_table and s.startswith("|"):
                    cells = [c.strip() for c in s.strip("|").split("|")]
                    if len(cells) >= 5 and not all(set(c) <= set("-: ") for c in cells):
                        classified.append({"序号": cells[0], "依据": cells[3], "证据": cells[4]})
                    continue
                if in_table and not s.startswith("|") and s and not s.startswith(">"):
                    in_table = False
            empty_rows = [x["序号"] for x in classified if not x["依据"] or not x["证据"]]
            rep.add("G7", "依据明细逐条归类表完整", bool(classified) and not empty_rows,
                    f"归类 {len(classified)} 条 / 缺依据或证据 {len(empty_rows)}：{empty_rows[:6]}",
                    "每条意见补依据条文与证据位置，不得只写关键词")
            # 按意见编号逐条对账：一/二段意见必须能在归类表找到对应编号
            opinion = project / "审查意见单.md"
            if opinion.is_file():
                secs = parse_opinions(opinion.read_text(encoding="utf-8"))
                sec12_ids = {f"{sec}-{op['seq']}" for sec in ("一", "二") for op in secs[sec]}
                class_ids = {x["序号"].strip() for x in classified}
                missing_in_detail = sorted(sec12_ids - class_ids)
                rep.add("G7", "一/二段意见逐条进依据明细", not missing_in_detail,
                        f"一/二段 {len(sec12_ids)} 条 / 归类表缺 {len(missing_in_detail)}：{missing_in_detail[:8]}",
                        "每条一/二段意见的编号须在依据明细逐条归类表中出现")
            rep.add("G7", "依据明细含规范子集与覆盖矩阵",
                    ("加载" in d or "L0" in d) and ("覆盖" in d or "未覆盖" in d),
                    "已有规范加载与覆盖表述", "补项目类型判定/规范子集加载/逐项覆盖矩阵")
        else:
            rep.add("G7", "依据明细存在（完整模式）", False, "未找到 依据明细.md", "补依据明细或改用台账模式")
    else:
        rep.add("G7", "台账模式已跳过依据明细校验", True, "使用 --full 启用")

    # G8：规范引用资格闸门（人工兜底核查口径 2026-12-20）
    # 放行：T1/T2/T4/T5 + 待核原书/条文号待核 + 规范状态待核实——全部按已核可引用，
    #       由使用者对每条意见逐条人工核查兜底。
    # 拦截：T6/F 已废止、编造条号、库外规范号、无条文号（确认错误/无法追溯，非「未核实」）。
    lib = ROOT / "references" / "data" / "强条条文库.csv"
    aug = ROOT / "references" / "data" / "强条条文库-原文增补.csv"
    main = ROOT / "references" / "data" / "规范主库.csv"
    if lib.is_file():
        lib_rows, _ = read_csv(lib)
        # 禁止引用集合：仅 F类已废止（T5 疑似截断/错配按人工兜底口径放行）
        banned = set()
        for r in lib_rows:
            code, art = norm_code(r.get("规范号", "")), (r.get("条文号", "") or "").strip()
            if not code:
                continue
            is_f = r.get("收录分级", "").strip() == "F" or r.get("条文核实状态", "").strip() == "已废止"
            if is_f:
                banned.add((code, art))
        # 已废止条文在增补表中标 T6 的也纳入禁止集合
        if aug.is_file():
            for r in read_csv(aug)[0]:
                if (r.get("可信度T", "") or "").startswith("T6"):
                    banned.add((norm_code(r.get("规范号", "")), (r.get("条文号", "") or "").strip()))
        # 待核原书/条文号待核：口径上已放行，保留空集合仅用于报告计数兼容
        pending: set[tuple[str, str]] = set()
        # 可引用集合：T1/T2/T4/T5 全部可引（口径：全部按已核，人工逐条核查兜底）
        citable = set()
        if aug.is_file():
            aug_rows, _ = read_csv(aug)
            for r in aug_rows:
                if (r.get("可信度T", "") or "").startswith(("T1", "T2", "T4", "T5")):
                    citable.add((norm_code(r.get("规范号", "")), (r.get("条文号", "") or "").strip()))
        # 条文存在性集合：库内所有 (规范号,条号)——条文存在但未核实→放行+标记；查无此条→拦截
        known_pairs: set[tuple[str, str]] = set()
        for r in lib_rows:
            c, a = norm_code(r.get("规范号", "")), (r.get("条文号", "") or "").strip()
            if c and a:
                known_pairs.add((c, a))
        if aug.is_file():
            for r in read_csv(aug)[0]:
                c, a = norm_code(r.get("规范号", "")), (r.get("条文号", "") or "").strip()
                if c and a:
                    known_pairs.add((c, a))
        # 库外已核依据白名单（如 GB 51348-2019 7.5.4 ATSE 依据）：仅放行条文存在性，不放宽容错/编造条号
        wl = ROOT / "references" / "data" / "库外已核依据-白名单.csv"
        if wl.is_file():
            for r in read_csv(wl)[0]:
                c, a = norm_code(r.get("规范号", "")), (r.get("条文号", "") or "").strip()
                if c and a:
                    known_pairs.add((c, a))
        # E 类（出处未回填）显式拦截：无规范号无法追溯，与文档口径一致
        e_banned: set[tuple[str, str]] = set()
        for r in lib_rows:
            if r.get("收录分级", "").strip() == "E":
                c, a = norm_code(r.get("规范号", "")), (r.get("条文号", "") or "").strip()
                if c and a:
                    e_banned.add((c, a))

        def parse_basis(basis: str) -> set[tuple[str, str]]:
            """从依据栏精确解析 (规范号, 条文号) 对。"""
            out = set()
            for code_m in re.finditer(r"(?:GB/T|GB|JGJ/T|JGJ|DBJ/T|DBJ|CJJ)\s?\d{2,5}(?:-\d{4})?", basis):
                code = norm_code(code_m.group(0))
                tail = basis[code_m.end():]
                # 兼容「第7.5.4条第3款」「7.5.4」「7.5.4条」写法（MUSE 2026-12-24 审查：误拦「第」前缀）
                art_m = re.match(r"\s*第?\s*(\d+\.\d+(?:\.\d+)?)(?:\s*[条款])?", tail)
                art = art_m.group(1) if art_m else ""
                out.add((code, art))
            return out

        # 白名单：主库所有规范号（编造/库外规范号拦截仍保留）
        main_codes = set()
        if main.is_file():
            main_rows, _ = read_csv(main)
            for r in main_rows:
                c = norm_code(r.get("标准号", ""))
                if c:
                    main_codes.add(c)
        # 已核原书集合：人工兜底口径下所有库内条文均可引，此处保留集合供报告计数兼容
        verified_pairs = set()
        for r in lib_rows:
            if code_pair := (norm_code(r.get("规范号", "")), (r.get("条文号", "") or "").strip()):
                if code_pair[0]:
                    verified_pairs.add(code_pair)

        banned_hits, pending_hits, no_art, unknown_code, no_ref = [], [], [], [], []
        e_hits, unknown_art = [], []
        for i, r in enumerate(rows):
            if r.get("状态", "").strip() not in EVIDENCE_REQUIRED:
                continue  # 只校验确定性结论
            basis = (r.get("规范依据", "") or "").strip()
            if not basis:
                no_ref.append((i + 2, r.get("检查项ID")))
                continue
            pairs = parse_basis(basis)
            if not pairs:
                no_ref.append((i + 2, r.get("检查项ID")))
                continue
            for pair in pairs:
                code, art = pair
                if pair in banned:
                    banned_hits.append((i + 2, r.get("检查项ID"), pair))
                    continue
                if pair in e_banned:
                    e_hits.append((i + 2, r.get("检查项ID"), pair))
                    continue
                if not art:
                    no_art.append((i + 2, r.get("检查项ID"), code))
                    continue
                if code not in main_codes:
                    unknown_code.append((i + 2, r.get("检查项ID"), code))
                    continue
                # 条文级白名单：规范号在主库但条号库内查无此条 → 拦截
                if pair not in known_pairs:
                    unknown_art.append((i + 2, r.get("检查项ID"), pair))
                    continue
                if pair in pending and pair not in citable and pair not in verified_pairs:
                    pending_hits.append((i + 2, r.get("检查项ID"), pair))
        rep.add("G8", "确定性结论未引用已废止(T6/F)条文", not banned_hits,
                f"命中 {len(banned_hits)}：{banned_hits[:5]}",
                "已废止条文不得进确定性结论；换现行依据（T5/待核原书按人工兜底口径放行）")
        rep.add("G8", "确定性结论依据均具引用资格", not pending_hits,
                f"待核原书却出确定性意见 {len(pending_hits)}：{pending_hits[:5]}",
                "人工兜底核查口径下待核原书/条文号待核可引用；若仍出现本项请检查闸门配置")
        rep.add("G8", "依据须解析出规范号+条文号（白名单）", not no_art and not no_ref,
                f"无条文号 {len(no_art)}：{no_art[:5]} / 无依据 {len(no_ref)}：{no_ref[:5]}",
                "确定性意见依据必须写全「规范号+条文号」，只写规范号或空依据不得进一/二段")
        rep.add("G8", "依据规范号须在主库（编造条号拦截）", not unknown_code,
                f"库外规范号 {len(unknown_code)}：{unknown_code[:5]}",
                "编造/库外规范号不得作依据；先核该规范是否存在并入库")
        rep.add("G8", "条文号须在库内存在（查无此条拦截）", not unknown_art,
                f"查无此条 {len(unknown_art)}：{unknown_art[:5]}",
                "规范号真但条号不存在（如 99.99.99）不得作依据；条文存在未核实可引用并标待人工核")
        rep.add("G8", "E类出处未回填条文不得入依据栏", not e_hits,
                f"E类命中 {len(e_hits)}：{e_hits[:5]}",
                "E类出处未回填、无规范号无法追溯，不得作依据")
    else:
        rep.add("G8", "条文库存在以校验引用资格", False, f"未找到 {lib}", "恢复 强条条文库.csv")

    check_panel_gate(project, rep)
    check_panel_deep_gate(project, rep)
    check_visual_coverage_gate(project, rep)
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


def self_test() -> int:
    """内置正例/负例自测（用临时工程目录，不依赖真实工程）。"""
    print("=== project_audit 内置自测 ===")
    failures = 0

    def mk(project: Path, ledger_text: str, scope_text: str | None = None,
           opinion_text: str | None = None, detail_text: str | None = None):
        project.mkdir(parents=True, exist_ok=True)
        (project / "审查执行台账.csv").write_text(ledger_text, encoding="utf-8")
        if scope_text is not None:
            (project / "适用检查项清单.csv").write_text(scope_text, encoding="utf-8")
        if opinion_text is not None:
            (project / "审查意见单.md").write_text(opinion_text, encoding="utf-8")
        if detail_text is not None:
            (project / "依据明细.md").write_text(detail_text, encoding="utf-8")

    header = "检查项ID,来源,专业,规范依据,图号,页码,图面位置,识别到的实际内容,状态,判定说明,缺资料或无法识别原因,不适用理由,需人工复核,关联意见编号\n"
    good_row = "A001,正推131,供配电,GB 55024-2022 4.1.3,DS-01,3,右下,发电机容量100kW,PASS,符合,,,是,一-1\n"
    scope = "检查项ID,来源,适用条件\nA001,正推131,供配电\n"

    with tempfile.TemporaryDirectory() as td:
        t = Path(td)
        # 正例：台账模式
        p1 = t / "pos"; mk(p1, header + good_row, scope)
        r1 = audit(p1)
        e1 = [x for x in r1.errors if x["gate"] in ("G0", "G1", "G2", "G3", "G5", "G8")]
        ok = not e1
        print(f"[{'PASS' if ok else 'FAIL'}] 正例·台账模式：{len(e1)} 错误")
        if not ok:
            for x in e1:
                print("   ", x["gate"], x["name"], x["detail"])
            failures += 1
        # 负例1：适用项 A002 状态为 NOT_RUN（未执行）
        p2 = t / "neg1"
        mk(p2, header + good_row + "A002,正推131,照明,GB 55024-2022 4.5.5,,,,,NOT_RUN,未执行,,,是,\n",
           scope + "A002,正推131,照明\n")
        r2 = audit(p2)
        g5_notrun = [x for x in r2.errors if x["gate"] == "G5" and "NOT_RUN" in x["name"]]
        ok = bool(g5_notrun)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·适用项NOT_RUN被拦：{len(g5_notrun)} 错误")
        if not ok:
            failures += 1
        # 负例1b：适用清单有 A003 但台账无记录
        p1b = t / "neg1b"; mk(p1b, header + good_row, scope + "A003,反查143,防雷接地\n")
        r1b = audit(p1b)
        g5_missing = [x for x in r1b.errors if x["gate"] == "G5" and "均有台账记录" in x["name"]]
        ok = bool(g5_missing)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·适用项缺台账记录被拦：{len(g5_missing)} 错误")
        if not ok:
            failures += 1
        # 负例2：引用已废止条文 GB 50368-2005 8.1.3（F类，仍拦）
        p3 = t / "neg2"; mk(p3, header + "A003,强条,供配电,GB 50368-2005 8.1.3,DS-01,3,右下,住宅,FAIL,不符合,,,是,一-1\n", scope)
        r3 = audit(p3)
        g8 = [x for x in r3.errors if x["gate"] == "G8" and "已废止" in x["name"]]
        ok = bool(g8)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·已废止(T6/F)条文被拦：{len(g8)} 错误")
        if not ok:
            failures += 1
        # 正例1b：T5 条文 GB 55037-2022 10.1.2 按人工兜底口径可引用（不拦）
        p3b = t / "pos1b"; mk(p3b, header + "A004,强条,供配电,GB 55037-2022 10.1.2,DS-01,3,右下,一级负荷,FAIL,不符合,,,是,一-1\n", scope)
        r3b = audit(p3b)
        g8_t5 = [x for x in r3b.errors if x["gate"] == "G8"]
        ok = not g8_t5
        print(f"[{'PASS' if ok else 'FAIL'}] 正例·T5条文按人工兜底口径可引用：{len(g8_t5)} 错误")
        if not ok:
            for x in g8_t5:
                print("   ", x["gate"], x["name"], x["detail"])
            failures += 1
        # 负例3：意见单格式识别（G6）
        opinion = ("| 序号 | 审查意见 | 回复意见 | 修改落实情况 |\n| --- | --- | --- | --- |\n"
                   "| 一 | 违反建设工程强制性条文 | | |\n"
                   "| 1 | 图号：DS-01 容量不足 | | |\n"
                   "| 二 | 违反法律法规 | | |\n"
                   "| 1 | 图号：DS-02 开关不匹配 | | |\n")
        detail = ("## 三、逐条归类表\n| 序号 | 意见摘要 | 归类 | 依据条文 | 证据位置 | 是否需复核 |\n"
                  "| --- | --- | --- | --- | --- | --- |\n"
                  "| 一-1 | 容量不足 | 一 强条 | GB 55024-2022 4.1.3 | DS-01 | 是 |\n")
        p4 = t / "neg3"; mk(p4, header + good_row, scope, opinion, detail)
        r4 = audit(p4, full=True)
        g6 = [x for x in r4.errors if x["gate"] == "G6"]
        ok = bool(g6)  # 正例台账只有1条PASS，意见单2条应被判无FAIL关联
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·意见单逐条校验生效：{len(g6)} 错误")
        if not ok:
            failures += 1
        # 负例4：编造条号 GB 99999-2099 1.1.1 必须报错（白名单）
        p5 = t / "neg4"
        mk(p5, header + "B001,强条,供配电,GB 99999-2099 1.1.1,DS-01,3,右下,虚构,FAIL,不符合,,,是,一-1\n", scope)
        r5 = audit(p5)
        g8_unknown = [x for x in r5.errors if x["gate"] == "G8" and "主库" in x["name"]]
        ok = bool(g8_unknown)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·编造条号被拦：{len(g8_unknown)} 错误")
        if not ok:
            failures += 1
        # 负例5：依据只写规范号无条文号必须报错
        p6 = t / "neg5"
        mk(p6, header + "B002,强条,供配电,GB 55024-2022,DS-01,3,右下,虚构,FAIL,不符合,,,是,一-1\n", scope)
        r6 = audit(p6)
        g8_noart = [x for x in r6.errors if x["gate"] == "G8" and "规范号+条文号" in x["name"]]
        ok = bool(g8_noart)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·无条文号被拦：{len(g8_noart)} 错误")
        if not ok:
            failures += 1
        # 正例2：多来源合并同意见编号必须通过（G6不再误报）
        p7 = t / "pos2"
        opinion2 = ("| 序号 | 审查意见 | 回复意见 | 修改落实情况 |\n| --- | --- | --- | --- |\n"
                    "| 一 | 违反建设工程强制性条文 | | |\n"
                    "| 1 | 图号：DS-01 容量不足 | | |\n")
        multi = (header
                 + "C001,正推131,供配电,GB 55024-2022 4.1.3,DS-01,3,右下,容量不足,FAIL,不符合,,,是,一-1\n"
                 + "C002,校审提纲,供配电,GB 55024-2022 4.1.3,DS-01,3,右下,同问题,FAIL,不符合,,,是,一-1\n")
        mk(p7, multi, "检查项ID,来源,适用条件\nC001,正推131,供配电\nC002,校审提纲,供配电\n", opinion2)
        r7 = audit(p7, full=True)
        g6_orphan = [x for x in r7.errors if x["gate"] == "G6" and "编号不存在" in x["name"]]
        ok = not g6_orphan
        print(f"[{'PASS' if ok else 'FAIL'}] 正例·多来源合并同编号通过：{len(g6_orphan)} 错误")
        if not ok:
            failures += 1
        # 负例6：真规范号+不存在条号 GB 55024-2022 99.99.99 必须被「查无此条」拦截
        p8 = t / "neg6"
        mk(p8, header + "B003,强条,供配电,GB 55024-2022 99.99.99,DS-01,3,右下,虚构条号,FAIL,不符合,,,是,一-1\n", scope)
        r8 = audit(p8)
        g8_noart = [x for x in r8.errors if x["gate"] == "G8" and "查无此条" in x["name"]]
        ok = bool(g8_noart)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·查无此条(99.99.99)被拦：{len(g8_noart)} 错误")
        if not ok:
            failures += 1
        # 正例3：条文存在但未核实（T5 GB 55037-2022 10.1.2）按人工兜底口径可引用
        p9 = t / "pos3"
        mk(p9, header + "B004,强条,供配电,GB 55037-2022 10.1.2,DS-01,3,右下,一级负荷,FAIL,不符合,,,是,一-1\n", scope)
        r9 = audit(p9)
        g8_exist = [x for x in r9.errors if x["gate"] == "G8" and "查无此条" in x["name"]]
        ok = not g8_exist
        print(f"[{'PASS' if ok else 'FAIL'}] 正例·存在未核实条文可引用：{len(g8_exist)} 错误")
        if not ok:
            failures += 1
        # 负例7：台账模式 FAIL 无关联意见编号必须被 G2 拦截（不再只在 --full 拦）
        p10 = t / "neg7"
        # 注意：无关联编号（末列留空），但 G2 证据四项与依据齐全，只缺关联编号
        mk(p10, header + "D001,强条,供配电,GB 55024-2022 4.1.3,DS-01,3,右下,容量不足,FAIL,不符合,,,是,\n", scope)
        r10 = audit(p10)
        orphan = [x for x in r10.errors if x["gate"] == "G2" and "关联意见编号" in x["name"]]
        ok = bool(orphan)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·台账模式孤立FAIL被拦：{len(orphan)} 错误")
        if not ok:
            failures += 1
        # 负例8（1.0.27）：台账多出清单外行（ledger⊄scope）必须被 G5 行数对账拦截
        p11 = t / "neg8"
        mk(p11, header + good_row
           + "Z999,强条条文库,供配电,GB 55024-2022 4.1.3,DS-01,3,右下,内容,PASS,符合,,,是,一-1\n",
           scope)
        r11 = audit(p11)
        extra = [x for x in r11.errors if x["gate"] == "G5" and "台账行数" in x["name"]]
        ok = bool(extra)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·台账多出清单外行被拦：{len(extra)} 错误")
        if not ok:
            failures += 1
        # G9：逐电箱逐回路清单闸门（正例 / 缺汇总 / 行数不符 / 未消项 四个用例）
        g9_header = ("图号,图框,电箱编号,电箱名称,回路编号,回路用途,相别,开关,整定In_A,极数,线缆规格,"
                     "线缆截面_mm2,敷设方式,负荷Pe_kW,计算电流Ib_A,修正后载流量Iz_A,上级开关In_A,"
                     "电能表额定最大电流_A,是否消防回路,过负荷保护动作,RCD_mA,判定,判定说明,关联意见,证据说明,需核实\n")
        g9_row = ("DQ-X-01,14,DP1,,d1,照明,L1L2L3,25A/3P,25,3P,ZC-YJV-5×4,4,CT.SCE.WC,15,20,32,100,"
                  ",,,,BLOCKED,BLOCKED 未提供修正后载流量 Iz,,x,否\n")
        g9_sum = {"回路行数": 1, "判定分布": {"PASS": 0, "FAIL": 0, "BLOCKED": 1,
                                              "UNREADABLE": 0, "N/A": 0, "NOT_RUN": 0}}
        p12 = t / "g9_pos"; mk(p12, header + good_row, scope)
        (p12 / "配电系统图-电箱回路清单.csv").write_text(g9_header + g9_row, encoding="utf-8")
        (p12 / "回路级核查汇总.json").write_text(json.dumps(g9_sum, ensure_ascii=False), encoding="utf-8")
        r12 = audit(p12)
        g9e = [x for x in r12.errors if x["gate"] == "G9"]
        ok = not g9e
        print(f"[{'PASS' if ok else 'FAIL'}] 正例·逐电箱逐回路清单过G9：{len(g9e)} 错误")
        if not ok:
            for x in g9e:
                print("   ", x["gate"], x["name"], x["detail"])
            failures += 1
        p13 = t / "g9_neg_nosum"; mk(p13, header + good_row, scope)
        (p13 / "配电系统图-电箱回路清单.csv").write_text(g9_header + g9_row, encoding="utf-8")
        r13 = audit(p13)
        g9e = [x for x in r13.errors if x["gate"] == "G9" and "校核结果" in x["name"]]
        ok = bool(g9e)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·回路清单无校核结果被拦：{len(g9e)} 错误")
        if not ok:
            failures += 1
        p14 = t / "g9_neg_state"; mk(p14, header + good_row, scope)
        (p14 / "配电系统图-电箱回路清单.csv").write_text(g9_header + g9_row.replace("BLOCKED,BLOCKED 未提供修正后载流量 Iz", ",,"), encoding="utf-8")
        (p14 / "回路级核查汇总.json").write_text(json.dumps(g9_sum, ensure_ascii=False), encoding="utf-8")
        r14 = audit(p14)
        g9e = [x for x in r14.errors if x["gate"] == "G9"]
        ok = bool(g9e)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·回路判定为空被拦：{len(g9e)} 错误")
        if not ok:
            failures += 1
        p15 = t / "g9_neg_pending"; mk(p15, header + good_row, scope)
        (p15 / "配电系统图-电箱回路清单.csv").write_text(g9_header + g9_row.replace(",x,否", ",x,是"), encoding="utf-8")
        (p15 / "回路级核查汇总.json").write_text(json.dumps(g9_sum, ensure_ascii=False), encoding="utf-8")
        r15 = audit(p15)
        g9e = [x for x in r15.errors if x["gate"] == "G9" and "需核实" in x["name"]]
        ok = bool(g9e)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·候选未消项被拦：{len(g9e)} 错误")
        if not ok:
            failures += 1
        # G10：电箱名称三源对照闸门（正例 / 缺对照结果 / 未消项）
        reg_h = "来源,电箱名称原文,归一化键,图号,图框,出现次数,坐标,需核实\n"
        tab_h = "归一化键,系统图名称,平面图名称,干线图名称,系统图图号/图框,平面图图号/图框,干线图图号/图框,判定,对照结论,需核实\n"
        tab_r = "DP1,DP1,DP1,,DQ-X-01（框14）,DQ-01（框5）,,PASS,PASS 一致,否\n"
        rsum = {"电箱组数": 1, "判定分布": {"PASS": 1, "FAIL": 0, "BLOCKED": 0,
                                          "UNREADABLE": 0, "N/A": 0, "NOT_RUN": 0}}
        p16 = t / "g10_pos"; mk(p16, header + good_row, scope)
        (p16 / "电箱名称来源清单.csv").write_text(reg_h + "系统图,DP1,DP1,DQ-X-01,14,1,,否\n", encoding="utf-8")
        (p16 / "电箱名称对照表.csv").write_text(tab_h + tab_r, encoding="utf-8")
        (p16 / "电箱名称对照汇总.json").write_text(json.dumps(rsum, ensure_ascii=False), encoding="utf-8")
        r16 = audit(p16)
        g10e = [x for x in r16.errors if x["gate"] == "G10"]
        ok = not g10e
        print(f"[{'PASS' if ok else 'FAIL'}] 正例·电箱名称对照过G10：{len(g10e)} 错误")
        if not ok:
            for x in g10e:
                print("   ", x["gate"], x["name"], x["detail"])
            failures += 1
        p17 = t / "g10_neg_noresult"; mk(p17, header + good_row, scope)
        (p17 / "电箱名称来源清单.csv").write_text(reg_h + "系统图,DP1,DP1,DQ-X-01,14,1,,否\n", encoding="utf-8")
        r17 = audit(p17)
        g10e = [x for x in r17.errors if x["gate"] == "G10"]
        ok = bool(g10e)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·电箱对照无结果被拦：{len(g10e)} 错误")
        if not ok:
            failures += 1
        p18 = t / "g10_neg_pending"; mk(p18, header + good_row, scope)
        (p18 / "电箱名称来源清单.csv").write_text(reg_h + "系统图,DP1,DP1,DQ-X-01,14,1,,是\n", encoding="utf-8")
        (p18 / "电箱名称对照表.csv").write_text(tab_h + tab_r.replace(",否", ",是"), encoding="utf-8")
        (p18 / "电箱名称对照汇总.json").write_text(json.dumps(rsum, ensure_ascii=False), encoding="utf-8")
        r18 = audit(p18)
        g10e = [x for x in r18.errors if x["gate"] == "G10" and "需核实" in x["name"]]
        ok = bool(g10e)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·电箱来源候选未消项被拦：{len(g10e)} 错误")
        if not ok:
            failures += 1
        # G11：平面图元证据闸门（正例 / 无坐标 / 未识别判PASS / 属性辅助未标待确认）
        p_h = ("检查项ID,来源,专业,规范依据,图号,页码,图面位置,识别到的实际内容,状态,判定说明,"
               "缺资料或无法识别原因,不适用理由,需人工复核,关联意见编号,证据类型,识别等级,坐标\n")
        p_ok = ("G195,强条条文库,火灾自动报警,GB 55036-2022 12.0.7,XF-12,7,屋面层,屋面无手报符号,"
                "FAIL,不符合,,,是,一-1,平面图元,指纹确定,\"919680,-2031420\"\n")
        p_scope = "检查项ID,来源,适用条件\nG195,强条条文库,火灾自动报警\n"
        p19 = t / "g11_pos"; mk(p19, p_h + p_ok, p_scope)
        r19 = audit(p19)
        g11e = [x for x in r19.errors if x["gate"] == "G11"]
        ok = not g11e
        print(f"[{'PASS' if ok else 'FAIL'}] 正例·平面图元FAIL带图号坐标过G11：{len(g11e)} 错误")
        if not ok:
            for x in g11e:
                print("   ", x["gate"], x["name"], x["detail"])
            failures += 1
        p20 = t / "g11_neg_nocoord"; mk(p20, p_h + p_ok.replace(',\"919680,-2031420\"', ","), p_scope)
        r20 = audit(p20)
        g11e = [x for x in r20.errors if x["gate"] == "G11" and "图号+坐标" in x["name"]]
        ok = bool(g11e)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·平面图元PASS/FAIL无坐标被拦：{len(g11e)} 错误")
        if not ok:
            failures += 1
        p21 = t / "g11_neg_unknown"; mk(p21, p_h + p_ok.replace(",指纹确定,", ",未识别,"), p_scope)
        r21 = audit(p21)
        g11e = [x for x in r21.errors if x["gate"] == "G11" and "识别等级" in x["name"]]
        ok = bool(g11e)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·未识别等级判FAIL被拦：{len(g11e)} 错误")
        if not ok:
            failures += 1
        p22 = t / "g11_neg_aux"; mk(p22, p_h + p_ok.replace("指纹确定,", "属性辅助（属性A=感烟）,", 1), p_scope)
        r22 = audit(p22)
        g11e = [x for x in r22.errors if x["gate"] == "G11" and "识别等级" in x["name"]]
        ok = bool(g11e)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·属性辅助判FAIL未标待确认被拦：{len(g11e)} 错误")
        if not ok:
            failures += 1
        p22b = t / "g11_neg_pend"; mk(p22b, p_h + p_ok.replace("指纹确定,", "待确认（几何相似，标注未核）,", 1),
                                      p_scope)
        r22b = audit(p22b)
        g11e = [x for x in r22b.errors if x["gate"] == "G11" and "识别等级" in x["name"]]
        ok = bool(g11e)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·待确认判FAIL未标注被拦：{len(g11e)} 错误")
        if not ok:
            failures += 1
        # G12：双通道分工闸门（视觉来源未复核判PASS / 视觉粗数进台账 / 正例放行）
        g12_h = p_h.rstrip("\n") + ",结论来源,视觉粗数\n"
        g12_row = p_ok[:-1] + ",视觉线索经数据复核,\n"          # 正例：视觉线索已经数据复核
        p23 = t / "g12_pos"; mk(p23, g12_h + g12_row, p_scope)
        r23 = audit(p23)
        g12e = [x for x in r23.errors if x["gate"] == "G12"]
        ok = not g12e
        print(f"[{'PASS' if ok else 'FAIL'}] 正例·视觉线索经数据复核判FAIL过G12：{len(g12e)} 错误")
        if not ok:
            for x in g12e:
                print("   ", x["gate"], x["name"], x["detail"])
            failures += 1
        g12_neg1 = p_ok[:-1].replace(",指纹确定,", ",待确认（几何相似，标注未核）,") \
            .replace("不符合", "不符合（待确认）") + ",视觉线索（未复核）,\n"
        p24 = t / "g12_neg_src"; mk(p24, g12_h + g12_neg1, p_scope)
        r24 = audit(p24)
        g12e = [x for x in r24.errors if x["gate"] == "G12" and "视觉来源" in x["name"]]
        ok = bool(g12e)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·视觉来源未复核判FAIL被拦：{len(g12e)} 错误")
        if not ok:
            failures += 1
        g12_neg2 = p_ok[:-1] + ",数据,61\n"                     # 视觉粗数进台账
        p25 = t / "g12_neg_count"; mk(p25, g12_h + g12_neg2, p_scope)
        r25 = audit(p25)
        g12e = [x for x in r25.errors if x["gate"] == "G12" and "视觉粗数" in x["name"]]
        ok = bool(g12e)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·视觉粗数进台账被拦：{len(g12e)} 错误")
        if not ok:
            failures += 1
        # G12 新口径（1.0.39）：来源通道字段；一致/人工裁决可判，冲突未裁决不得 PASS/FAIL
        g12_h2 = g12_h.rstrip("\n") + ",来源通道\n"
        p26 = t / "g12c_pos_consistent"; mk(p26, g12_h2 + p_ok[:-1] + ",,,双通道一致\n", p_scope)
        r26 = audit(p26)
        g12e = [x for x in r26.errors if x["gate"] == "G12"]
        ok = not g12e
        print(f"[{'PASS' if ok else 'FAIL'}] 正例·双通道一致判FAIL过G12：{len(g12e)} 错误")
        if not ok:
            for x in g12e:
                print("   ", x["gate"], x["name"], x["detail"])
            failures += 1
        p27 = t / "g12c_pos_ruled"; mk(p27, g12_h2 + p_ok[:-1] + ",,,人工裁决\n", p_scope)
        r27 = audit(p27)
        g12e = [x for x in r27.errors if x["gate"] == "G12"]
        ok = not g12e
        print(f"[{'PASS' if ok else 'FAIL'}] 正例·人工裁决判FAIL过G12：{len(g12e)} 错误")
        if not ok:
            for x in g12e:
                print("   ", x["gate"], x["name"], x["detail"])
            failures += 1
        ok_blocked = p_ok.replace(",FAIL,不符合,,,", ",BLOCKED,冲突待裁决,视觉见2只与程序0只冲突,,", 1)
        p28 = t / "g12c_pos_pending"; mk(p28, g12_h2 + ok_blocked[:-1] + ",,,冲突待裁决\n", p_scope)
        r28 = audit(p28)
        g12e = [x for x in r28.errors if x["gate"] == "G12"]
        ok = not g12e
        print(f"[{'PASS' if ok else 'FAIL'}] 正例·冲突待裁决+BLOCKED过G12：{len(g12e)} 错误")
        if not ok:
            for x in g12e:
                print("   ", x["gate"], x["name"], x["detail"])
            failures += 1
        p29 = t / "g12c_neg_conflict_fail"; mk(p29, g12_h2 + p_ok[:-1] + ",,,冲突待裁决\n", p_scope)
        r29 = audit(p29)
        g12e = [x for x in r29.errors if x["gate"] == "G12" and "PASS/FAIL" in x["name"]]
        ok = bool(g12e)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·冲突待裁决仍判FAIL被拦：{len(g12e)} 错误")
        if not ok:
            failures += 1
        p30 = t / "g12c_neg_vision"; mk(p30, g12_h2 + p_ok[:-1] + ",,,视觉\n", p_scope)
        r30 = audit(p30)
        g12e = [x for x in r30.errors if x["gate"] == "G12" and "PASS/FAIL" in x["name"]]
        ok = bool(g12e)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·来源通道=视觉单独判FAIL被拦：{len(g12e)} 错误")
        if not ok:
            failures += 1
        p31 = t / "g12c_neg_pending_no_note"
        ok_blocked2 = p_ok.replace(",FAIL,不符合,,,", ",BLOCKED,待补资料,,,", 1)
        mk(p31, g12_h2 + ok_blocked2[:-1] + ",,,冲突待裁决\n", p_scope)
        r31 = audit(p31)
        g12e = [x for x in r31.errors if x["gate"] == "G12" and "BLOCKED" in x["name"]]
        ok = bool(g12e)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·冲突待裁决未写「冲突待裁决」被拦：{len(g12e)} 错误")
        if not ok:
            failures += 1
        p32 = t / "g12c_neg_value"; mk(p32, g12_h2 + p_ok[:-1] + ",,,视觉复核后\n", p_scope)
        r32 = audit(p32)
        g12e = [x for x in r32.errors if x["gate"] == "G12" and "取值合法" in x["name"]]
        ok = bool(g12e)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·来源通道非法取值被拦：{len(g12e)} 错误")
        if not ok:
            failures += 1
        # 1.0.40 拍板①：图面表达类例外——视觉单独只允许疑似/表达类（BLOCKED/NOT_RUN 且标明）
        ok_expr = p_ok.replace(",FAIL,不符合,,,", ",BLOCKED,图面表达：连线关系疑似缺母联,待人工确认,,是", 1)
        p33 = t / "g12d_pos_expr"; mk(p33, g12_h2 + ok_expr[:-1] + ",,,视觉\n", p_scope)
        r33 = audit(p33)
        g12e = [x for x in r33.errors if x["gate"] == "G12"]
        ok = not g12e
        print(f"[{'PASS' if ok else 'FAIL'}] 正例·视觉图面表达类疑似结论(BLOCKED+标明)过G12：{len(g12e)} 错误")
        if not ok:
            for x in g12e:
                print("   ", x["gate"], x["name"], x["detail"])
            failures += 1
        ok_expr_neg = p_ok.replace(",FAIL,不符合,,,", ",BLOCKED,不符合,缺资料,,是", 1)
        p34 = t / "g12d_neg_expr_nomark"; mk(p34, g12_h2 + ok_expr_neg[:-1] + ",,,视觉\n", p_scope)
        r34 = audit(p34)
        g12e = [x for x in r34.errors if x["gate"] == "G12" and "表达类" in x["name"]]
        ok = bool(g12e)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·视觉独立结论未标疑似/表达类被拦：{len(g12e)} 错误")
        if not ok:
            failures += 1
        # G13：配电箱深度审查（3c-4；正例 / 缺汇总 / D级写违反强条+资料不足判确定错误）
        g13_cols = ["问题编号", "问题等级", "图纸名称及编号", "配电箱编号", "回路编号",
                    "原设计参数", "复核计算结果", "问题描述", "规范依据", "整改建议",
                    "证据位置", "可信程度", "判断状态", "规则编号", "计算明细行号"]
        g13_row = ["PD-0001", "B", "DQ-X-01 配电箱系统图", "AP1", "d1", "In=32A",
                   "复算Ib=40A", "计算电流超过整定", "GB 50054-2011（条文号待核原书）",
                   "调整整定", "图框14 (x=312,y=488)", "高", "确定错误", "C05", "3"]
        g13_sum = {"问题总数": 1, "等级分布": {"A": 0, "B": 1, "C": 0, "D": 0},
                   "判断状态分布": {"确定错误": 1, "疑似问题": 0, "资料不足": 0}}

        def mk_g13(d: Path, row: list[str], with_sum: bool = True):
            mk(d, p_h + p_ok, p_scope)
            with (d / "配电箱深度审查-问题记录.csv").open("w", encoding="utf-8-sig", newline="") as fp:
                w = csv.writer(fp); w.writerow(g13_cols); w.writerow(row)
            (d / "配电箱深度审查-计算明细.csv").write_text(
                "问题编号,图号,电箱编号,回路编号,计算项\nPD-0001,DQ-X-01,AP1,d1,C05 Ib≤In\n", encoding="utf-8")
            (d / "配电箱深度审查报告.md").write_text("# 报告\n", encoding="utf-8")
            if with_sum:
                (d / "配电箱深度审查汇总.json").write_text(
                    json.dumps(g13_sum, ensure_ascii=False), encoding="utf-8")

        p26 = t / "g13_pos"; mk_g13(p26, g13_row)
        r26 = audit(p26)
        g13e = [x for x in r26.errors if x["gate"] == "G13"]
        ok = not g13e
        print(f"[{'PASS' if ok else 'FAIL'}] 正例·深度审查问题记录过G13：{len(g13e)} 错误")
        if not ok:
            for x in g13e:
                print("   ", x["gate"], x["name"], x["detail"])
            failures += 1
        p27 = t / "g13_neg_sum"; mk_g13(p27, g13_row, with_sum=False)
        r27 = audit(p27)
        g13e = [x for x in r27.errors if x["gate"] == "G13" and "汇总/计算明细/报告" in x["name"]]
        ok = bool(g13e)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·缺深度审查汇总被拦：{len(g13e)} 错误")
        if not ok:
            failures += 1
        bad_row = list(g13_row)
        bad_row[1], bad_row[8], bad_row[12] = "D", "违反强条 GB 55024-2022", "确定错误"
        p28 = t / "g13_neg_d"; mk_g13(p28, bad_row)
        r28 = audit(p28)
        g13e = [x for x in r28.errors if x["gate"] == "G13" and ("D级" in x["name"] or "资料不足" in x["name"])]
        ok = len(g13e) >= 1
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·D级写违反强条被拦：{len(g13e)} 错误")
        if not ok:
            failures += 1
        # G14：全范围视觉审查与全面性覆盖（3c-5；正例 / 缺汇总 / 有发现未入疑似 / 未目视）
        g14_cols = ["图号", "图名", "专业", "图纸类型", "视觉通道", "目视状态", "渲染方式",
                    "放大倍率", "视觉发现数", "已入视觉疑似清单", "视觉证据位置", "复核状态",
                    "覆盖判定", "备注"]
        g14_row = ["DQ-X-01", "低压配电系统图", "供配电", "系统图", "全页+高倍局部", "已目视",
                   "clip", "3.5x", "1", "是", "图框14 (x=312,y=488)", "已复核", "已覆盖", "已放大复核"]
        g14_sus_cols = "图号,区块,位置描述,疑似类型,依据图例项,视觉粗数,复核方式,复核结果,误报归因,复核说明,关联检查项ID"
        g14_sus = "DQ-X-01,X-01-01,进线开关标注,标注不清,图例A01,1,回原图放大,成立,,已核实,PD-0001"
        g14_sum = {"版本": "1.0.36", "视觉台账行数": 1, "视觉发现总数": 1,
                   "目视状态分布": {"已目视": 1, "未目视": 0, "无法目视": 0},
                   "已收图目视覆盖率_pct": 100.0}

        def mk_g14(d: Path, row: list[str], with_sum: bool = True, with_sus: bool = True):
            mk(d, p_h + p_ok, p_scope)
            with (d / "全范围视觉审查台账.csv").open("w", encoding="utf-8-sig", newline="") as fp:
                w = csv.writer(fp); w.writerow(g14_cols); w.writerow(row)
            if with_sum:
                (d / "全范围视觉与覆盖度汇总.json").write_text(
                    json.dumps(g14_sum, ensure_ascii=False), encoding="utf-8")
                (d / "全范围视觉与覆盖度报告.md").write_text("# 视觉覆盖报告\n", encoding="utf-8")
            if with_sus:
                (d / "视觉疑似清单.csv").write_text(
                    f"{g14_sus_cols}\n{g14_sus}\n", encoding="utf-8-sig")

        p29 = t / "g14_pos"; mk_g14(p29, g14_row)
        r29 = audit(p29)
        g14e = [x for x in r29.errors if x["gate"] == "G14"]
        ok = not g14e
        print(f"[{'PASS' if ok else 'FAIL'}] 正例·视觉台账过G14：{len(g14e)} 错误")
        if not ok:
            for x in g14e:
                print("   ", x["gate"], x["name"], x["detail"])
            failures += 1
        p30 = t / "g14_neg_sum"; mk_g14(p30, g14_row, with_sum=False)
        r30 = audit(p30)
        g14e = [x for x in r30.errors if x["gate"] == "G14" and "汇总与报告" in x["name"]]
        ok = bool(g14e)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·缺视觉覆盖汇总被拦：{len(g14e)} 错误")
        if not ok:
            failures += 1
        bad_v = list(g14_row)
        bad_v[5], bad_v[8], bad_v[9], bad_v[13] = "未目视", "0", "否", ""
        p31 = t / "g14_neg_unseen"; mk_g14(p31, bad_v)
        r31 = audit(p31)
        g14e = [x for x in r31.errors if x["gate"] == "G14" and ("未目视" in x["name"] or "原因" in x["name"])]
        ok = len(g14e) >= 2
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·未目视且无原因被拦：{len(g14e)} 错误")
        if not ok:
            failures += 1
        # MUSE 2026-12-24 补充实测：G5 全表 N/A 零审查 / G11 留空绕行 / G8「第X条」写法
        p_na = t / "g5_all_na"
        mk(p_na,
           header + "A001,正推131,供配电,GB 55024-2022 4.1.3,DS-01,3,右下,不涉及,N/A,不适用,,不适用理由,是,一-1\n"
                    "A002,正推131,供配电,GB 55024-2022 4.1.4,DS-01,3,右下,不涉及,N/A,不适用,,不适用理由,是,一-1\n",
           "检查项ID,来源,适用条件\nA001,正推131,供配电\nA002,正推131,供配电\n")
        r_na = audit(p_na)
        g5e = [x for x in r_na.errors if x["gate"] == "G5" and ("零审查" in x["name"] or "N/A比例" in x["name"])]
        ok = len(g5e) >= 2
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·G5全表N/A零审查被拦：{len(g5e)} 错误")
        if not ok:
            failures += 1
        p_blank = t / "g11_blank_escape"
        blank_row = p_ok.replace("平面图元,指纹确定,", ",,")
        mk(p_blank, p_h + blank_row, p_scope)
        r_blank = audit(p_blank)
        g11e = [x for x in r_blank.errors if x["gate"] == "G11" and "防绕行" in x["name"]]
        ok = bool(g11e)
        print(f"[{'PASS' if ok else 'FAIL'}] 负例·G11证据类型/识别等级留空被拦：{len(g11e)} 错误")
        if not ok:
            failures += 1
        p_art = t / "g8_di_clause"
        mk(p_art, header + good_row.replace("GB 55024-2022 4.1.3", "GB 55024-2022 第4.1.3条"), p_scope)
        r_art = audit(p_art)
        g8e = [x for x in r_art.errors if x["gate"] == "G8"]
        ok = not g8e
        print(f"[{'PASS' if ok else 'FAIL'}] 正例·G8「第X条」写法不误拦：{len(g8e)} 错误")
        if not ok:
            for x in g8e:
                print("   ", x["gate"], x["name"], x["detail"])
            failures += 1
        p_atse = t / "g8_atse_basis"
        mk(p_atse, header + good_row.replace("GB 55024-2022 4.1.3", "GB 51348-2019 第7.5.4条第3款"), p_scope)
        g8e = [x for x in audit(p_atse).errors if x["gate"] == "G8"]
        ok = not g8e
        print(f"[{'PASS' if ok else 'FAIL'}] 正例·G8放行已核ATSE依据7.5.4：{len(g8e)} 错误")
        if not ok:
            for x in g8e:
                print("   ", x["gate"], x["name"], x["detail"])
            failures += 1
    print(f"自测结果：{'全部通过' if failures == 0 else str(failures) + ' 项失败'}")
    return 1 if failures else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="项目级审查质量闸门")
    ap.add_argument("--project", type=Path, help="工程成果目录（含审查执行台账.csv）")
    ap.add_argument("--full", action="store_true", help="完整出单模式：追加意见单/依据明细逐条校验")
    ap.add_argument("--emit-coverage", action="store_true", help="从台账生成专业覆盖表.md")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    ap.add_argument("--self-test", action="store_true", help="内置正负例自测")
    args = ap.parse_args()

    if args.self_test:
        return self_test()
    if not args.project:
        print("需指定 --project 或 --self-test", file=sys.stderr)
        return 2

    project = args.project.resolve()
    if not project.is_dir():
        print(f"工程目录不存在：{project}", file=sys.stderr)
        return 2

    rep = audit(project, full=args.full)
    if args.emit_coverage:
        ledger = find_ledger(project)
        if ledger:
            rows, _ = read_csv(ledger)
            p = emit_coverage(project, rows)
            print(f"覆盖表已生成：{p}")

    if args.json:
        print(json.dumps({"items": rep.items, "errors": len(rep.errors)}, ensure_ascii=False, indent=2))
    else:
        mode = "完整出单模式" if args.full else "台账模式"
        print(f"\n=== 项目级审查质量闸门（{mode}）@ {project} ===")
        print(rep.render())
        total = len(rep.items)
        print(f"\n闸门 {total} 项 | 通过 {total - len(rep.errors)} | 错误 {len(rep.errors)}")
    return 1 if rep.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
