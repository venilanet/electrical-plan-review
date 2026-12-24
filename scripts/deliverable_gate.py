#!/usr/bin/env python3
"""阶段 7 成果闸门：成果三件 + 统一问题模型 + G15~G20 逐项可执行校验。

用法：
  python scripts/deliverable_gate.py --emit-01 --frames <图框清单.csv> --project <工程目录>
  python scripts/deliverable_gate.py --emit-model --project <工程目录>
  python scripts/deliverable_gate.py --check --project <工程目录>
  python scripts/deliverable_gate.py --self-test

纪律：
- 01 图纸目录图签检查表只从真实图框清单生成结构；目录页与图签字段须人工核，不编造「一致」。
- 统一问题模型 6 字段：问题编号、来源模块、证据、规范依据、状态、裁决记录；只做关联索引，
  不新增状态枚举、不合并删台账、不改四段四列意见单版式。
- 存疑待核 / BLOCKED 不得转 PASS；任一 ERROR 即闸门不过、禁止出单。
- 既有 G0~G14 由 project_audit.py 负责，本脚本不覆盖也不掩盖 G5 范围受限 ERROR。
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from build_coverage_summary import evidence_of, load_evidence_map  # noqa: E402

STATES = {"PASS", "FAIL", "BLOCKED", "UNREADABLE", "N/A", "NOT_RUN"}
SUSPECT_WORDS = ("存疑", "待核", "冲突待裁决", "资料不足", "范围受限")
PROFESSIONS = ("供配电", "照明", "消防配电", "火灾自动报警", "弱电", "防雷接地", "人防", "节能绿建", "机电抗震")
PROF_TAG = re.compile(r"【[^】]*(?:" + "|".join(PROFESSIONS) + r")[^】]*】")
SEGMENTS = ("违反建设工程强制性条文", "违反法律法规", "设计深度不足", "其他方面")
TABLE_HEADER = "| 序号 | 审查意见 (审查人填写) | 回复意见 (设计人填写) | 修改落实情况 (审查人填写) |"

MODEL_FIELDS = ["问题编号", "来源模块", "证据", "规范依据", "状态", "裁决记录"]
MANUAL_FIELDS = ["人工项ID", "类别", "对象", "来源依据", "核验动作", "负责人", "核验状态", "备注"]
MANUAL_CATEGORIES = ("目录页核对", "图签字段完整度", "未核实引用", "视觉分幅复核", "冲突裁决", "未覆盖专业")
MANUAL_STATES = {"已核", "无待裁决", "无需核", "待人工核", "待补齐"}


def load_csv(p: Path) -> list[dict]:
    return list(csv.DictReader(open(p, encoding="utf-8-sig")))


def write_csv(p: Path, fields: list[str], rows: list[dict]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})


def template_fields(name: str) -> list[str]:
    p = ROOT / "assets" / name
    return list(load_csv(p)[0].keys()) if p.is_file() else []


def _frames_from_file(p: Path) -> list[dict]:
    rows = load_csv(p)
    if not rows:
        return []
    if "图号" in rows[0] and "图名" in rows[0]:
        return rows
    if "图签图号" in rows[0]:
        return [{"图号": (r.get("图签图号") or r.get("目录图号") or "").strip(),
                 "图名": (r.get("图签图名") or r.get("目录图名") or "").strip(),
                 "图框块": r.get("图框序号", ""), "文件名": r.get("文件名", "")} for r in rows]
    raise SystemExit(f"图框清单缺少「图号/图名」或「图签图号/图签图名」列：{p}")


def emit_01(project: Path, frames: Path | list[Path]) -> dict:
    """从真实图框清单生成 01 图纸目录图签检查表；目录/图签字段留空标待人工核，不编造。"""
    files = frames if isinstance(frames, list) else [frames]
    src: list[dict] = []
    for f in files:
        for r in _frames_from_file(f):
            r["_来源文件"] = Path(f).name
            src.append(r)
    dir_rows: list[dict] = []
    title_rows: list[dict] = []
    has_catalog = any("目录" in str(r.get("图名", "")) for r in src)
    for i, r in enumerate(src, 1):
        no = (r.get("图号") or "").strip()
        name = (r.get("图名") or "").strip()
        dir_rows.append({
            "目录页文件": "待人工核（未提供目录页文件）" if not has_catalog else "",
            "目录框序号": "",
            "目录序号": "",
            "目录图号": "",
            "目录图名": "",
            "目录图纸大小": "",
            "目录版次": "",
            "对应drawing_id": f"F{i:03d}",
            "图签图号": no,
            "图签图名": name,
            "核对结果": "待人工核（缺目录页）",
            "异常编号": "",
            "备注": f"{r.get('_来源文件', '')} 行 {i}；图框块={r.get('图框块', '')}；目录核对须补目录页后执行",
        })
        title_rows.append({
            "drawing_id": f"F{i:03d}",
            "文件名": (r.get("文件名") or "").strip(),
            "图框序号": (r.get("图框块") or "").strip(),
            "图号": no,
            "图名": name,
            "图号来源": "图框清单（真实图号）",
            "图名来源": "图框清单（真实图名）",
            "建设单位": "", "工程名称": "", "子项名称": "", "设计号": "",
            "子项号": "", "版次": "", "设计阶段": "", "日期": "", "比例": "",
            "签字状态_审定": "待人工核", "签字状态_审核": "待人工核",
            "签字状态_项目负责人": "待人工核", "签字状态_专业负责人": "待人工核",
            "签字状态_校审": "待人工核", "签字状态_设计": "待人工核",
            "注册执业章": "待人工核", "模板类型": "待人工核", "字段抽取率": "",
            "文件名图号": (r.get("文件名") or "").strip() and "" or "",
            "文件名核对": "待人工核（图签字段须目视核对）",
            "目录核对": "待人工核（缺目录页）",
            "图签字段完整度": "待人工核（须目视核对图签栏）",
            "核对结论": "待人工核",
        })
    write_csv(project / "目录核对表.csv", template_fields("目录核对表-模板.csv"), dir_rows)
    write_csv(project / "图签核对表.csv", template_fields("图签核对表-模板.csv"), title_rows)
    return {"图框数": len(src), "目录核对表行数": len(dir_rows), "图签核对表行数": len(title_rows),
            "人工核": "目录页核对 + 图签字段完整度（程序不代填一致）"}


def _conflict_rows(project: Path) -> list[dict]:
    p = project / "双通道冲突清单.csv"
    return load_csv(p) if p.is_file() else []


def _manual_rows(project: Path, ledger: list[dict], conflicts: list[dict], opinion: str,
                 catalog: list[dict], title: list[dict]) -> list[dict]:
    p = project / "成果闸门-人工核项.csv"
    if p.is_file():
        return load_csv(p)
    unresolved = [c for c in conflicts if (c.get("裁决状态", "") or "").strip() != "已裁决"]
    rows = [
        {"人工项ID": "M01", "类别": "目录页核对", "对象": "目录核对表.csv",
         "来源依据": f"{len(catalog)} 行图框；目录页未提供" if catalog else "未提供目录核对表",
         "核验动作": "补目录页后逐行核目录图号/图名/图纸大小与图签一致", "负责人": "", "核验状态": "待人工核", "备注": ""},
        {"人工项ID": "M02", "类别": "图签字段完整度", "对象": "图签核对表.csv",
         "来源依据": f"{len(title)} 行图签待核" if title else "未提供图签核对表",
         "核验动作": "目视核工程名称/子项/阶段/日期/比例/签名栏齐全性", "负责人": "", "核验状态": "待人工核", "备注": ""},
        {"人工项ID": "M03", "类别": "未核实引用", "对象": "人工核查清单.json",
         "来源依据": "条文引用须核官方原书现行版本",
         "核验动作": "逐条核现行有效版本与原书条文号，勾选后销项", "负责人": "", "核验状态": "待人工核", "备注": ""},
        {"人工项ID": "M04", "类别": "视觉分幅复核", "对象": "视觉疑似清单.csv / 双通道冲突清单.csv",
         "来源依据": f"冲突 {len(conflicts)} 条（未裁决 {len(unresolved)} 条）",
         "核验动作": "程序通道未覆盖或疑似条目按图号+坐标分幅目视复核", "负责人": "", "核验状态": "待人工核", "备注": ""},
        {"人工项ID": "M05", "类别": "冲突裁决", "对象": "双通道冲突清单.csv",
         "来源依据": f"未裁决 {len(unresolved)} 条" if conflicts else "本轮无双通道冲突清单",
         "核验动作": "逐条裁决采纳程序/采纳视觉/补资料复测/撤销，回填裁决依据与日期", "负责人": "", "核验状态": "待人工核" if unresolved else "无待裁决",
         "备注": "裁决前对应台账只能 BLOCKED/NOT_RUN"},
        {"人工项ID": "M06", "类别": "未覆盖专业", "对象": "专业覆盖表 / 审查执行台账.csv",
         "来源依据": "人防/节能绿建/机电抗震正推规则 Z=0 或未固化平面",
         "核验动作": "标未覆盖 NOT_RUN 并注明专业与前置条件，不判通过", "负责人": "", "核验状态": "待人工核", "备注": "不因有文档冒充覆盖"},
    ]
    if not opinion:
        rows.append({"人工项ID": "M07", "类别": "未核实引用", "对象": "审查意见单.md",
                     "来源依据": "意见单缺失", "核验动作": "补齐四段四列意见单并附人工核查清单",
                     "负责人": "", "核验状态": "待补齐", "备注": ""})
    return rows


def emit_model(project: Path, ledger: list[dict], conflicts: list[dict]) -> list[dict]:
    """从台账＋意见单＋冲突清单＋人工复核记录生成统一问题模型 6 字段索引。"""
    conflict_by_id = {(c.get("检查项ID") or "").strip(): c for c in conflicts}
    by_opinion: dict[str, list[dict]] = {}
    for r in ledger:
        op = (r.get("关联意见编号") or "").strip()
        if op:
            by_opinion.setdefault(op, []).append(r)

    manual_rec = project / "人工复核记录.csv"
    manual_map: dict[str, str] = {}
    if manual_rec.is_file():
        for r in load_csv(manual_rec):
            key = (r.get("检查项ID") or r.get("回路编号") or r.get("问题编号") or "").strip()
            if key:
                manual_map[key] = "；".join(f"{k}={v}" for k, v in r.items() if v and k != key)

    rows: list[dict] = []
    seen: set[str] = set()
    for r in ledger:
        rid = (r.get("检查项ID") or "").strip()
        op = (r.get("关联意见编号") or "").strip()
        pid = op or rid
        if not pid or pid in seen:
            continue
        seen.add(pid)
        cf = conflict_by_id.get(rid) or conflict_by_id.get(pid)
        parts = []
        if cf:
            parts.append("冲突：" + "／".join(f"{k}={cf.get(k, '')}" for k in
                        ("裁决状态", "裁决结果", "裁决依据", "裁决日期") if cf.get(k, "")))
        if pid in manual_map:
            parts.append("人工复核：" + manual_map[pid])
        if r.get("需人工复核", "").strip() == "是" and not parts:
            parts.append("需人工复核（台账标注）")
        ev = "；".join(x for x in ((r.get("证据编号") or "").strip(),
                                  (r.get("图号") or "").strip(),
                                  (r.get("坐标") or "").strip()) if x)
        if not ev:
            ev = f"台账:{rid}／{r.get('缺资料或无法识别原因') or r.get('判定说明') or '见审查执行台账'}"[:200]
        basis = (r.get("规范依据") or "").strip()
        if not basis:
            basis = "—（BLOCKED/资料不足，无直接条号）" if (r.get("状态") or "").strip() in ("BLOCKED", "UNREADABLE", "NOT_RUN") else ""
        rows.append({
            "问题编号": pid,
            "来源模块": "／".join(x for x in ((r.get("来源") or "").strip(),
                                       (r.get("专业") or "").strip(),
                                       (r.get("来源通道") or "").strip()) if x),
            "证据": ev,
            "规范依据": basis,
            "状态": (r.get("状态") or "").strip(),
            "裁决记录": "；".join(parts) if parts else "无",
        })
    write_csv(project / "统一问题模型-索引.csv", MODEL_FIELDS, rows)
    return rows


def _check_01(project: Path) -> tuple[list[str], list[str]]:
    errs, info = [], []
    # 核心列取新旧模板交集（不含人名），保证 1.0.52 脱敏模板与旧产物均可通过 G15
    core = {
        "目录核对表.csv": ["目录页文件", "目录框序号", "目录序号", "目录图号", "目录图名",
                           "目录图纸大小", "对应drawing_id", "图签图号", "图签图名",
                           "核对结果", "异常编号", "备注"],
        "图签核对表.csv": ["drawing_id", "文件名", "图框序号", "图号", "图名",
                           "图号来源", "图名来源", "工程名称", "子项名称", "建设单位",
                           "设计阶段", "日期", "比例", "设计号", "文件名图号", "文件名核对",
                           "目录核对", "图签字段完整度", "核对结论"],
    }
    for name, need in core.items():
        p = project / name
        if not p.is_file():
            errs.append(f"G15 缺 01 成果：{name}")
            continue
        rows = load_csv(p)
        miss = [c for c in need if c not in (rows[0].keys() if rows else [])]
        if not rows or miss:
            errs.append(f"G15 {name} 为空或缺列 {miss}")
        else:
            info.append(f"{name} {len(rows)} 行")
    return errs, info


def _check_02(project: Path) -> tuple[list[str], list[str]]:
    errs, info = [], []
    md = project / "审查意见单.md"
    if not md.is_file():
        errs.append("G15/G16 缺 02 成果：审查意见单.md")
        return errs, info
    xlsx_candidates = [project / "审查意见单.xlsx", project / "电气专业审查意见单.xlsx",
                       md.with_suffix(".xlsx")]
    if not any(p.is_file() for p in xlsx_candidates):
        errs.append("G15 缺 02 成果：审查意见单.xlsx（或同名/电气专业审查意见单.xlsx）")
    ck = project / "人工核查清单.json"
    if not ck.is_file():
        errs.append("G15/G16 缺 人工核查清单.json")
    else:
        try:
            d = json.loads(ck.read_text(encoding="utf-8"))
            if "声明" not in d:
                errs.append("G16 人工核查清单.json 缺「声明」字段")
            items = d.get("全部") or d.get("条目") or d.get("核查条目") or []
            seg, strong_rows = "", 0
            for ln in md.read_text(encoding="utf-8").splitlines():
                if not ln.startswith("|"):
                    continue
                cells = [c.strip() for c in ln.strip().strip("|").split("|")]
                if len(cells) == 4 and cells[0] in ("一", "二", "三", "四"):
                    seg = cells[0]
                elif len(cells) == 4 and cells[0].isdigit() and seg in ("一", "二"):
                    strong_rows += 1
            if strong_rows and not items:
                errs.append("G16 人工核查清单.json 零条目但意见单含一/二段确定性依据（不得用空清单兜底）")
        except Exception as e:
            errs.append(f"G16 人工核查清单.json 无法解析：{e}")

    text = md.read_text(encoding="utf-8")
    if not text.lstrip().startswith("# 电气专业审查意见单"):
        errs.append("G16 意见单标题须为「# 电气专业审查意见单」且在表格之外")
    if TABLE_HEADER not in text:
        errs.append("G16 意见单表头非四段四列默认样表")
    for seg in SEGMENTS:
        if f"| {seg} |" not in text:
            errs.append(f"G16 意见单缺分类段「{seg}」")
    body_lines = [ln for ln in text.splitlines() if ln.startswith("|")]
    for ln in body_lines:
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) != 4:
            errs.append(f"G16 意见单存在非 4 列行：{ln[:60]}")
            continue
        c0, c1 = cells[0], cells[1]
        if c0 in ("一", "二", "三", "四"):
            continue
        if c0 == "序号" or set(c0) <= set("-: "):
            continue
        if not c0.isdigit():
            errs.append(f"G16 序号列须纯数字：{c0}")
        if PROF_TAG.search(c1) or any(f"【{p}】" in c1 for p in PROFESSIONS):
            errs.append(f"G16 意见单正文含专业标签：{c1[:50]}")
        if c1 != "无" and not c1.startswith("图号："):
            errs.append(f"G16 意见正文开头须「图号：」：{c1[:50]}")
    info.append(f"审查意见单.md {len(body_lines)} 行表格")
    return errs, info


def _check_03(project: Path) -> tuple[list[str], list[dict]]:
    errs = []
    ledger_p = project / "审查执行台账.csv"
    if not ledger_p.is_file():
        errs.append("G15/G17/G18 缺 03 成果：审查执行台账.csv")
        return errs, []
    rows = load_csv(ledger_p)
    if not rows:
        errs.append("G15 审查执行台账.csv 为空")
        return errs, []
    cov = project / "出单覆盖汇总.json"
    if not cov.is_file():
        errs.append("G15/G19 缺 出单覆盖汇总.json")
    return errs, rows


def _check_model(project: Path, ledger: list[dict], conflicts: list[dict]) -> tuple[list[str], list[dict]]:
    errs = []
    p = project / "统一问题模型-索引.csv"
    if not p.is_file():
        rows = emit_model(project, ledger, conflicts)
    else:
        rows = load_csv(p)
        if not rows or list(rows[0].keys()) != MODEL_FIELDS:
            errs.append(f"G17 统一问题模型 6 字段须为 {MODEL_FIELDS}")
    seen = set()
    ledger_state = {((r.get("检查项ID") or "").strip(), (r.get("关联意见编号") or "").strip()):
                    (r.get("状态") or "").strip() for r in ledger}
    for r in rows:
        pid = (r.get("问题编号") or "").strip()
        if not pid or pid in seen:
            errs.append(f"G17 问题编号为空或重复：{pid}")
        seen.add(pid)
        if not (r.get("来源模块") or "").strip():
            errs.append(f"G17 {pid} 缺来源模块")
        if not (r.get("证据") or "").strip():
            errs.append(f"G17 {pid} 缺证据")
        st = (r.get("状态") or "").strip()
        if st not in STATES:
            errs.append(f"G17/G18 {pid} 状态非法：{st}")
        expected = {v for (rid, op), v in ledger_state.items() if op == pid or rid == pid}
        if expected and st not in expected:
            errs.append(f"G17 {pid} 状态 {st} 与台账 {expected} 不一致")
        if st in ("PASS", "FAIL") and not (r.get("规范依据") or "").strip():
            errs.append(f"G17 {pid} PASS/FAIL 缺规范依据")
        if st in ("BLOCKED", "UNREADABLE") and (r.get("规范依据") or "").strip() in ("", "—"):
            pass  # BLOCKED 允许无直接条号，须有原因（G18 校验台账原因）
    return errs, rows


def _check_g18(ledger: list[dict], conflicts: list[dict]) -> list[str]:
    errs = []
    new_channel = any("来源通道" in r for r in ledger)
    for r in ledger:
        rid = (r.get("检查项ID") or "").strip()
        st = (r.get("状态") or "").strip()
        why = (r.get("判定说明") or "").strip()
        if st == "PASS" and any(w in why for w in SUSPECT_WORDS):
            errs.append(f"G18 存疑/待核却判 PASS：{rid}（{why[:40]}）")
        if st in ("BLOCKED", "UNREADABLE") and not (r.get("缺资料或无法识别原因") or "").strip():
            errs.append(f"G18 {rid} BLOCKED/UNREADABLE 未写缺什么")
        if st == "N/A" and not (r.get("不适用理由") or "").strip():
            errs.append(f"G18 {rid} N/A 未写理由")
        if new_channel:
            ch = (r.get("来源通道") or "").strip()
            if ch in ("视觉", "冲突待裁决") and st in ("PASS", "FAIL"):
                errs.append(f"G18 {rid} 来源通道={ch} 不得判 {st}")
            if ch and st in ("PASS", "FAIL") and ch not in ("程序", "双通道一致", "人工裁决"):
                errs.append(f"G18 {rid} 来源通道={ch} 非法")
    unresolved = {(c.get("检查项ID") or "").strip() for c in conflicts
                  if (c.get("裁决状态") or "").strip() != "已裁决"}
    for r in ledger:
        rid = (r.get("检查项ID") or "").strip()
        if rid in unresolved and (r.get("状态") or "").strip() in ("PASS", "FAIL"):
            errs.append(f"G18 未裁决冲突 {rid} 对应台账不得判 {r['状态']}")
    return errs


def compute_coverage(ledger: list[dict]) -> dict:
    """与 build_coverage_summary.py 同源口径，从台账重算覆盖五数。"""
    st = [(r.get("状态") or "").strip() for r in ledger]
    exp = {
        "NOT_RUN数": sum(1 for x in st if x == "NOT_RUN"),
        "BLOCKED数": sum(1 for x in st if x in ("BLOCKED", "UNREADABLE")),
        "N/A数": sum(1 for x in st if x == "N/A"),
    }
    ev_map = load_evidence_map()
    strong = [r for r in ledger if "强条" in (r.get("来源") or "")]
    s_exp = {
        "强条适用条数": sum(1 for r in strong if (r.get("状态") or "").strip() != "N/A"),
        "已审条数(PASS+FAIL)": sum(1 for r in strong if (r.get("状态") or "").strip() in ("PASS", "FAIL")),
        "NOT_RUN": sum(1 for r in strong if (r.get("状态") or "").strip() == "NOT_RUN"),
        "BLOCKED": sum(1 for r in strong if (r.get("状态") or "").strip() in ("BLOCKED", "UNREADABLE")),
        "N/A": sum(1 for r in strong if (r.get("状态") or "").strip() == "N/A"),
    }
    plan = [r for r in strong if "平面图元" in evidence_of(r, ev_map)]
    p_exp = {
        "平面类强条适用数": sum(1 for r in plan if (r.get("状态") or "").strip() != "N/A"),
        "已审数(PASS+FAIL)": sum(1 for r in plan if (r.get("状态") or "").strip() in ("PASS", "FAIL")),
        "未覆盖(NOT_RUN)": sum(1 for r in plan if (r.get("状态") or "").strip() == "NOT_RUN"),
        "BLOCKED": sum(1 for r in plan if (r.get("状态") or "").strip() in ("BLOCKED", "UNREADABLE")),
        "N/A": sum(1 for r in plan if (r.get("状态") or "").strip() == "N/A"),
    }
    return {"顶层": exp, "逐条提审五数": s_exp, "平面类五数": p_exp}


def _check_g19(project: Path, ledger: list[dict]) -> tuple[list[str], dict]:
    cov_p = project / "出单覆盖汇总.json"
    rec = compute_coverage(ledger)
    if not cov_p.is_file():
        return ["G19 缺 出单覆盖汇总.json"], rec
    try:
        d = json.loads(cov_p.read_text(encoding="utf-8"))
    except Exception as e:
        return [f"G19 覆盖五数 JSON 无法解析：{e}"], rec
    errs = []
    for k, v in rec["顶层"].items():
        if d.get(k) != v:
            errs.append(f"G19 覆盖五数 {k}：JSON={d.get(k)} / 台账重算={v}")
    for k, v in rec["逐条提审五数"].items():
        if d.get("逐条提审五数", {}).get(k) != v:
            errs.append(f"G19 逐条提审五数 {k}：JSON={d.get('逐条提审五数', {}).get(k)} / 台账重算={v}")
    for k, v in rec["平面类五数"].items():
        if d.get("平面类五数", {}).get(k) != v:
            errs.append(f"G19 平面类五数 {k}：JSON={d.get('平面类五数', {}).get(k)} / 台账重算={v}")
    return errs, rec


def _check_g20(project: Path, opinion: str, manual: list[dict]) -> list[str]:
    errs = []
    if not manual:
        return ["G20 缺 成果闸门-人工核项.csv"]
    if list(manual[0].keys()) != MANUAL_FIELDS:
        errs.append(f"G20 人工核项列须为 {MANUAL_FIELDS}")
    cats = {(r.get("类别") or "").strip() for r in manual}
    miss = [c for c in MANUAL_CATEGORIES if c not in cats]
    if miss:
        errs.append(f"G20 人工核项缺类别 {miss}")
    for r in manual:
        st = (r.get("核验状态") or "").strip()
        if st not in MANUAL_STATES:
            errs.append(f"G20 人工项核验状态非法：{r.get('人工项ID')}（{st}）")
        if st == "已核" and not (r.get("负责人") or "").strip():
            errs.append(f"G20 人工项自签「已核」但负责人留空：{r.get('人工项ID')}（不得无主自签）")
    pending = [r for r in manual if (r.get("核验状态") or "").strip() not in ("已核", "无待裁决", "无需核")]
    if pending and opinion and not any(w in opinion for w in ("范围受限", "待人工核")):
        errs.append("G20 人工项未清零时出单说明须带「范围受限」或「待人工核」")
    return errs


def check(project: Path) -> dict:
    ledger = load_csv(project / "审查执行台账.csv") if (project / "审查执行台账.csv").is_file() else []
    conflicts = _conflict_rows(project)
    errs: list[str] = []
    info: list[str] = []
    e1, i1 = _check_01(project)
    errs += e1; info += i1
    e2, i2 = _check_02(project)
    errs += e2; info += i2
    e3, ledger = _check_03(project)
    errs += e3
    catalog = load_csv(project / "目录核对表.csv") if (project / "目录核对表.csv").is_file() else []
    title = load_csv(project / "图签核对表.csv") if (project / "图签核对表.csv").is_file() else []
    opinion = (project / "审查意见单.md").read_text(encoding="utf-8") if (project / "审查意见单.md").is_file() else ""
    manual = _manual_rows(project, ledger, conflicts, opinion, catalog, title)
    if not (project / "成果闸门-人工核项.csv").is_file():
        write_csv(project / "成果闸门-人工核项.csv", MANUAL_FIELDS, manual)
    else:
        manual = load_csv(project / "成果闸门-人工核项.csv")
    if ledger:
        em, model = _check_model(project, ledger, conflicts)
        errs += em
        info.append(f"统一问题模型-索引.csv {len(model)} 行")
        errs += _check_g18(ledger, conflicts)
        eg19, recomputed = _check_g19(project, ledger)
        errs += eg19
        info.append("覆盖五数同源重算：" + json.dumps(recomputed, ensure_ascii=False))
    else:
        errs.append("G17/G18/G19 台账为空，无法校验")
    errs += _check_g20(project, opinion, manual)
    result = {
        "闸门范围": "G15~G20（成果三件 + 统一问题模型；G0~G14 见 project_audit.py）",
        "工程目录": str(project),
        "结论": "通过" if not errs else "不通过（禁止出单）",
        "通过项数": 6 - len({e.split()[0] for e in errs if e[:3] in ("G15", "G16", "G17", "G18", "G19", "G20")}),
        "总项数": 6,
        "错误数": len(errs),
        "错误明细": errs,
        "统计": info,
        "人工项": {"总数": len(manual), "未销项": sum(1 for r in manual if (r.get("核验状态") or "").strip() not in ("已核", "无待裁决", "无需核"))},
        "纪律": "存疑待核/BLOCKED 不得转 PASS；闸门不过不出单；G5 范围受限等既有 ERROR 须单独如实声明",
    }
    (project / "成果闸门校验.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def self_test() -> None:
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        write_csv(p / "目录核对表.csv", template_fields("目录核对表-模板.csv"),
                  [{"目录页文件": "待人工核", "图签图号": "DS-01", "图签图名": "首层平面", "核对结果": "待人工核（缺目录页）"}])
        write_csv(p / "图签核对表.csv", template_fields("图签核对表-模板.csv"),
                  [{"drawing_id": "F001", "图号": "DS-01", "图名": "首层平面", "核对结论": "待人工核"}])
        write_csv(p / "审查执行台账.csv",
                  ["检查项ID", "来源", "专业", "规范依据", "图号", "页码", "图面位置", "识别到的实际内容",
                   "状态", "判定说明", "缺资料或无法识别原因", "不适用理由", "需人工复核", "关联意见编号",
                   "证据类型", "识别等级", "来源通道", "证据编号"], [
                      {"检查项ID": "G001", "来源": "强条条文库", "专业": "供配电", "规范依据": "GB 55024-2022 4.1.1",
                       "图号": "DS-01", "页码": "1", "图面位置": "右下", "识别到的实际内容": "63A>60A",
                       "状态": "FAIL", "判定说明": "参数冲突", "需人工复核": "是", "关联意见编号": "OP-001",
                       "证据类型": "文字", "来源通道": "双通道一致", "证据编号": "EV-P-DS-01-001"},
                      {"检查项ID": "G002", "来源": "强条条文库", "专业": "照明", "规范依据": "",
                       "状态": "BLOCKED", "判定说明": "范围受限，未作确定性判定",
                       "缺资料或无法识别原因": "缺计算书", "需人工复核": "是", "证据类型": "平面图元",
                       "来源通道": "程序"},
                  ])
        md = ("# 电气专业审查意见单\n\n" + TABLE_HEADER + "\n"
              "| 一 | 违反建设工程强制性条文 | | |\n| 1 | 无 | | |\n"
              "| 二 | 违反法律法规 | | |\n| 1 | 图号：DS-01　63A大于60A | | |\n"
              "| 三 | 设计深度不足 | | |\n| 1 | 无 | | |\n"
              "| 四 | 其他方面 | | |\n| 1 | 无 | | |\n\n## 出单说明\n\n- 范围受限，须人工核\n")
        (p / "审查意见单.md").write_text(md, encoding="utf-8")
        (p / "审查意见单.xlsx").write_bytes(b"PK")
        (p / "人工核查清单.json").write_text(json.dumps(
            {"声明": "须核原书", "全部": [{"规范": "GB 55024-2022", "条文号": "4.1.3", "核验状态": "待人工核"}]},
            ensure_ascii=False), encoding="utf-8")
        # 覆盖五数用同源重算函数写入
        ledger = load_csv(p / "审查执行台账.csv")
        rec = compute_coverage(ledger)
        cov = {"NOT_RUN数": 0, "BLOCKED数": 1, "N/A数": 0,
               "逐条提审五数": rec["逐条提审五数"], "平面类五数": rec["平面类五数"]}
        (p / "出单覆盖汇总.json").write_text(json.dumps(cov, ensure_ascii=False), encoding="utf-8")
        r = check(p)
        assert r["错误数"] == 0, r["错误明细"]
        assert (p / "统一问题模型-索引.csv").is_file()
        assert len(load_csv(p / "统一问题模型-索引.csv")) == 2
        assert len(load_csv(p / "成果闸门-人工核项.csv")) == 6

        # 01 生成不编造
        frames = p / "frames.csv"
        write_csv(frames, ["图号", "图名", "图框块"], [{"图号": "DS-01", "图名": "首层平面", "图框块": "A1"}])
        g1 = emit_01(p, frames)
        assert g1["图框数"] == 1 and "待人工核" in load_csv(p / "目录核对表.csv")[0]["核对结果"]

        # 反例：意见单加专业标签（G16）
        (p / "审查意见单.md").write_text(md.replace("| 二 |", "| 二 |") .replace("63A大于60A", "【供配电】63A大于60A"), encoding="utf-8")
        assert any("G16" in e for e in check(p)["错误明细"])
        (p / "审查意见单.md").write_text(md, encoding="utf-8")

        # 反例：存疑却判 PASS（G18）
        bad = load_csv(p / "审查执行台账.csv")
        bad[0]["状态"] = "PASS"; bad[0]["判定说明"] = "资料不足，待核"
        write_csv(p / "审查执行台账.csv", list(bad[0].keys()), bad)
        (p / "统一问题模型-索引.csv").unlink()
        assert any("G18" in e for e in check(p)["错误明细"])
        bad[0]["状态"] = "FAIL"; bad[0]["判定说明"] = "参数冲突"
        write_csv(p / "审查执行台账.csv", list(bad[0].keys()), bad)

        # 反例：覆盖五数手写错（G19）
        cov["BLOCKED数"] = 99
        (p / "出单覆盖汇总.json").write_text(json.dumps(cov, ensure_ascii=False), encoding="utf-8")
        assert any("G19" in e for e in check(p)["错误明细"])
        cov["BLOCKED数"] = 1
        (p / "出单覆盖汇总.json").write_text(json.dumps(cov, ensure_ascii=False), encoding="utf-8")

        # 反例：冲突未裁决却判 FAIL（G18）
        write_csv(p / "双通道冲突清单.csv", ["冲突编号", "检查项ID", "裁决状态", "裁决结果"],
                  [{"冲突编号": "CF-001", "检查项ID": "G001", "裁决状态": "待裁决"}])
        assert any("G18 未裁决冲突" in e for e in check(p)["错误明细"])
        (p / "双通道冲突清单.csv").unlink()

        # MUSE 2026-12-24 补充实测：人工核查清单零条目 / G20 自签已核但负责人留空
        (p / "人工核查清单.json").write_text(json.dumps({"声明": "须核原书", "全部": []}, ensure_ascii=False), encoding="utf-8")
        assert any("零条目" in e for e in check(p)["错误明细"])
        (p / "人工核查清单.json").write_text(json.dumps(
            {"声明": "须核原书", "全部": [{"规范": "GB 55024-2022", "条文号": "4.1.3", "核验状态": "待人工核"}]},
            ensure_ascii=False), encoding="utf-8")
        manual_rows = load_csv(p / "成果闸门-人工核项.csv")
        manual_rows[0]["核验状态"] = "已核"
        manual_rows[0]["负责人"] = ""
        write_csv(p / "成果闸门-人工核项.csv", list(manual_rows[0].keys()), manual_rows)
        assert any("负责人留空" in e for e in check(p)["错误明细"])
    print("SELF-TEST OK (G15~G20 正反例 + emit-01 + emit-model)")


def main() -> int:
    ap = argparse.ArgumentParser(description="阶段 7 成果三件与质量闸门（G15~G20）")
    ap.add_argument("--project", type=Path, help="工程成果目录")
    ap.add_argument("--emit-01", action="store_true", help="从真实图框清单生成 01 目录图签检查表")
    ap.add_argument("--frames", type=Path, nargs="+", help="图框清单 CSV（可多份，含 图号/图名）")
    ap.add_argument("--emit-model", action="store_true", help="生成 统一问题模型-索引.csv")
    ap.add_argument("--check", action="store_true", help="执行 G15~G20 校验")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return 0
    if not args.project:
        ap.error("--project 必填（除 --self-test）")
    if args.emit_01:
        if not args.frames:
            ap.error("--emit-01 须提供 --frames <图框清单.csv>")
        print(json.dumps(emit_01(args.project, args.frames), ensure_ascii=False, indent=2))
    if args.emit_model or args.check:
        res = check(args.project)
        print(f"成果闸门 {res['结论']} | 通过 {res['通过项数']}/{res['总项数']} | 错误 {res['错误数']}")
        for e in res["错误明细"]:
            print("  [ERROR]", e)
        return 0 if res["错误数"] == 0 else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
