# -*- coding: utf-8 -*-
"""安装自检：结构、链接、脚本语法、依赖、敏感信息，并可选跑一次冒烟测试。

用法：
    python scripts/verify_install.py            # 完整自检 + 冒烟
    python scripts/verify_install.py --no-smoke  # 只做静态检查

退出码 0 = 全部通过；非 0 = 有 FAIL 项，请按提示修复。
"""
from __future__ import annotations

import argparse
import ast
import importlib.util
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"

REQUIRED_FILES = [
    "SKILL.md", "README.md", "LICENSE", "requirements.txt", "CHANGELOG.md",
    "assets/意见单模板-B.md", "assets/意见单模板-A.md",
    "assets/电气专业审查意见单-空白模板.md",
    "references/00-导航.md", "references/审查要点.md", "references/审查要点-细化.md",
    "references/项目类型映射.md", "references/强条索引.md", "references/规范库.md",
    "references/旧规范禁用清单.md", "references/意见归类.md",
    "references/意见单规范.md", "references/意见措辞.md", "references/条文回链.md",
    "references/强条清单接入.md", "references/载流量核查.md",
    "references/常见问题审查清单.md",
    # 1.0.13/1.0.14 新增核心文件（执行可靠性架构）
    "references/审查执行台账.md", "references/跨专业接口审查.md",
    "references/规范体系对照表.md",
    "references/审查防漏与流程优化.md", "references/图元级核查接口说明.md",
    "references/本地规范库接入.md",
    "references/配电系统图逐电箱逐回路核查.md", "assets/配电系统图-电箱回路清单-模板.csv",
    # 1.0.35 配电箱系统深度审查（3c-4）
    "references/配电箱深度审查/00-模块总览.md",
    "references/配电箱深度审查/01-审查规则.md",
    "references/配电箱深度审查/02-计算规则.md",
    "references/配电箱深度审查/03-跨图纸关联.md",
    "references/配电箱深度审查/04-问题分级与报告.md",
    "assets/配电箱深度审查-问题记录-模板.csv",
    "assets/配电箱深度审查-计算明细-模板.csv",
    "assets/配电箱深度审查-补充参数-模板.csv",
    "assets/配电箱深度审查-跨图纸关联-模板.csv",
    "docs/架构重构任务书-最终版-20261220.md", "docs/架构改造实施方案.md",
    "assets/审查执行台账-模板.csv", "assets/适用检查项清单-模板.csv",
    "references/data/规范主库.csv", "references/data/强条条文库.csv",
    "references/data/强条条文库-原文增补.csv",
    "references/data/规范清单-用户提供基准.txt",
    "references/data/网盘原文/供配电.txt", "references/data/网盘原文/弱电.txt",
    "references/data/网盘原文/火灾自动报警.txt", "references/data/网盘原文/照明.txt",
    "references/data/网盘原文/防雷接地.txt", "references/data/网盘原文/人防.txt",
    "references/data/网盘原文/节能绿建.txt",
    "references/data/开关导线匹配表-示例.csv",
    "references/data/载流量修正-示例.csv", "references/data/强条清单-模板.csv",
    "references/data/README.md",
    "scripts/render_vector_pdf.py", "scripts/build_opinion_xlsx.py",
    "scripts/ingest_opinions.py", "scripts/verify_install.py",
    "scripts/consistency_check.py", "scripts/project_audit.py",
    "scripts/build_fulltext_augment.py", "scripts/build_spec_matrix.py", "scripts/sync_spec_stats.py",
    "scripts/check_spec_coverage.py", "scripts/build_scope.py", "scripts/benchmark_eval.py",
    "scripts/search_local_spec.py", "scripts/build_review_checklist.py", "scripts/baseline_probe.py",
    "scripts/build_funnel.py", "scripts/build_coverage_summary.py",
    "scripts/build_checklist_sheets.py", "scripts/extract_panel_circuits.py",
    "scripts/check_panel_circuits.py", "scripts/panel_deep_audit.py",
    "scripts/extract_panel_registry.py",
    "scripts/check_panel_registry.py",
    "references/平面图审查.md", "references/data/强条索引26项-证据类型.csv",
    "references/data/证据类型分布.json", "scripts/tag_evidence_type.py",
    "scripts/plan_sheets.py", "scripts/plan_legend.py", "scripts/plan_mapping.py",
    "scripts/plan_devices.py", "scripts/plan_counts.py", "scripts/plan_template_match.py",
    "assets/视觉疑似清单-模板.csv",
    # 1.0.36 全范围视觉审查与全面性覆盖（3c-5）
    "references/全范围视觉审查与全面性覆盖.md", "references/视觉审查清单.md",
    "assets/全范围视觉审查台账-模板.csv", "scripts/visual_coverage_audit.py",
    # 1.0.37 文字漏检差集（图元文字 × 视觉文字，3c-5 补充校验）
    "scripts/text_vision_diff.py",
    "scripts/extract_titleblock.py", "scripts/register_ledger.py",
    "scripts/titleblock_injection_test.py",
    "assets/图纸注册表-模板.csv", "assets/目录核对表-模板.csv",
    "assets/图签核对表-模板.csv", "assets/图纸异常清单-模板.csv",
    # 1.0.41 阶段 3 解析输出标准化 / 渲染标准化 / 证据三分离
    "scripts/normalize_cad.py", "scripts/completeness_report.py",
    "scripts/render_std.py", "scripts/evidence_split.py",
    "assets/证据-程序事实-模板.csv", "assets/证据-视觉事实-模板.csv",
    "assets/证据-规范判断-模板.csv", "assets/证据索引-模板.csv",
    # 1.0.42 阶段 4 配电箱深度审查补缺口：19DX101-1 表库/查表/复核/拓扑/金标
    "scripts/lookup_19dx101.py", "scripts/validate_19dx101_tables.py",
    "scripts/recalc_circuits_19dx101.py",
    "scripts/lookup_conduit.py", "scripts/panel_topology.py",
    "references/19DX101-1查表与计算口径.md",
    "references/配电箱深度审查/05-错漏检查清单与拓扑.md",
    "references/data/19DX101-1/README.md", "references/data/19DX101-1/meta.json",
    "references/data/19DX101-1/校验结果.json",
    "references/data/19DX101-1/表6.1-BV电线持续载流量.csv",
    "references/data/19DX101-1/表6-9-YJV三芯电缆持续载流量.csv",
    "references/data/19DX101-1/表6.27-多回路降低系数.csv",
    "references/data/19DX101-1/表6.2-住宅需要系数.csv",
    "references/data/19DX101-1/表7.2-电动机直接启动.csv",
    "references/data/19DX101-1/表7.3-电机YΔ启动.csv",
    "references/data/19DX101-1/表6-39-电线外径与总截面积.csv",
    "references/data/19DX101-1/表6.56-电力电缆外径与截面积.csv",
    "references/data/19DX101-1/表6.43-电力电缆穿SC管最小管径.csv",
    "references/data/19DX101-1/表6.44-电力电缆穿PC管最小管径.csv",
    # 1.0.43 阶段 4 补表：表9.3-16 WDZ-BYJ 穿管载流量
    "references/data/19DX101-1/表9.3-16-电线穿管载流量及管径.csv",
    "references/data/19DX101-1/人工复核记录.csv",
    "references/data/保护管选择-使用者整理版.csv",
    "references/data/穿管.pdf",
    "benchmark/case-02-配电箱金标/答案集.csv",
    "benchmark/case-02-配电箱金标/说明.md",
    # 1.0.39 模块索引（逻辑分离，14 份模块说明）+ 双通道冲突清单模板
    "modules/README.md",
    "modules/drawing-register/README.md",
    "modules/electrical-specialty/README.md",
    "modules/panel-deep-audit/README.md",
    "modules/drawing-coordination/README.md",
    "modules/shared/cad-parser/README.md",
    "modules/shared/drawing-registry/README.md",
    "modules/shared/project-data/README.md",
    "modules/shared/render-engine/README.md",
    "modules/shared/calculation-engine/README.md",
    "modules/shared/standards-engine/README.md",
    "modules/shared/evidence-engine/README.md",
    "modules/shared/report-engine/README.md",
    "modules/tests/README.md",
    "assets/双通道冲突清单-模板.csv",
    "config/本地规范库路径.example.json", "examples/示例-反向检索回链.md",
    "examples/示例-审查意见单.md", "examples/示例-依据明细.md", "examples/README.md",
    # 1.0.47 阶段 5 九专业规则包（文档层，不重组目录）
    "references/专业规则包-00-总表与规则归属映射.md",
    "references/专业规则包-01-供配电.md", "references/专业规则包-02-照明.md",
    "references/专业规则包-03-消防配电.md", "references/专业规则包-04-火灾自动报警.md",
    "references/专业规则包-05-弱电智能化.md", "references/专业规则包-06-防雷接地.md",
    "references/专业规则包-07-人防.md", "references/专业规则包-08-节能绿建.md",
    "references/专业规则包-09-机电抗震.md",
    # 1.0.48 阶段 6 平面固化与跨专业对撞
    "scripts/plan_disposition.py", "scripts/plan_lighting_solidify.py",
    "scripts/cross_discipline_collision.py",
    "references/专业平面固化-照明与应急疏散.md", "references/跨专业关联与对撞表.md",
    "references/data/平面未匹配块处置清单-源.csv", "references/data/平面未匹配块处置清单.csv",
    "references/data/平面未匹配块处置汇总.json",
    "references/data/照明平面固化-实测基准/照明平面未匹配块处置清单.csv",
    "references/data/照明平面固化-实测基准/照明平面图错漏检查清单.csv",
    "references/data/照明平面固化-实测基准/照明平面固化-覆盖五数.json",
    "references/data/跨专业对撞表-基准.csv",
    # 1.0.49 阶段 6 批次 3~5：供配电/消防配电、防雷接地、弱电与空规则包边界
    "scripts/plan_power_solidify.py", "scripts/plan_grounding_solidify.py",
    "scripts/plan_weak_solidify.py",
    "references/专业平面固化-供配电与消防配电.md", "references/专业平面固化-防雷接地.md",
    "references/专业平面固化-弱电与未覆盖专业边界.md",
    "references/data/配电平面固化-实测基准/配电平面未匹配块处置清单.csv",
    "references/data/配电平面固化-实测基准/配电平面箱号绑定核对清单.csv",
    "references/data/配电平面固化-实测基准/配电平面图错漏检查清单.csv",
    "references/data/配电平面固化-实测基准/配电平面固化-覆盖五数.json",
    "references/data/配电平面固化-实测基准/火报平面双通道复核清单.csv",
    "references/data/防雷平面固化-实测基准/防雷平面未匹配块处置清单.csv",
    "references/data/防雷平面固化-实测基准/防雷平面引下线间距筛查明细.csv",
    "references/data/防雷平面固化-实测基准/防雷平面图错漏检查清单.csv",
    "references/data/防雷平面固化-实测基准/防雷平面固化-覆盖五数.json",
    "references/data/弱电平面固化-实测基准/弱电平面未匹配块处置清单.csv",
    "references/data/弱电平面固化-实测基准/弱电平面管槽标注核对清单.csv",
    "references/data/弱电平面固化-实测基准/弱电平面图错漏检查清单.csv",
    "references/data/弱电平面固化-实测基准/弱电平面固化-覆盖五数.json",
    "references/data/弱电平面固化-实测基准/空规则包与未覆盖专业边界清单.csv",
    # 1.0.50 阶段 7 成果三件与质量闸门（benchmark 等金标）
    "scripts/deliverable_gate.py", "references/成果三件与质量闸门.md",
    "benchmark/case-02-配电箱金标/14行逐行核清单.csv",
]

# 必需依赖（缺任一则功能不可用，FAIL）；可选依赖（仅增强，WARN）
DEPS_REQUIRED = ["openpyxl"]  # 出单脚本必需
DEPS_OPTIONAL = ["fitz", "bs4", "lxml", "olefile"]  # PDF渲染/旧doc解析增强
DEPS = DEPS_REQUIRED + DEPS_OPTIONAL

# 隐私扫描只写通用模式，绝不写入任何具体人名、账号、编号或本机路径。
# 如需追加本机专属词，请在 scripts/private_patterns.txt 自行填写（该文件已被 .gitignore 忽略）。
BANNED_COMMON = re.compile(
    r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}"
    r"|(?<!\d)1[3-9]\d{9}(?!\d)"
    r"|(?<!\d)\d{15,}(?!\d)"
    r"|BEGIN [A-Z ]*PRIVATE KEY"
    r"|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|access_token\s*[:=]|refresh_token\s*[:=]|client_secret\s*[:=]",
    re.I,
)
BANNED_ABS = re.compile(r"[A-Za-z]:\\|/Users/[A-Za-z0-9_.-]+/|/home/[A-Za-z0-9_.-]+/")


def extra_patterns() -> list[re.Pattern]:
    p = SCRIPTS / "private_patterns.txt"
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            try:
                out.append(re.compile(line, re.I))
            except re.error:
                pass
    return out

LINK = re.compile(r"(?<![\w/.-])((?:references|assets|scripts|examples)/[\w./一-龥-]+)")

# 文档里以「可选自备」身份出现的路径，缺省属正常状态，不算断链
OPTIONAL_TARGETS = {
    "references/data/强条清单.csv",
    "references/data/_private/",
    "scripts/private_patterns.txt",
}

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, bool(ok), detail))


def static_checks() -> None:
    missing = [f for f in REQUIRED_FILES if not (ROOT / f).is_file()]
    check("必需文件齐全", not missing, "缺失：" + ", ".join(missing) if missing else f"{len(REQUIRED_FILES)} 个")

    sk = (ROOT / "SKILL.md").read_text(encoding="utf-8")
    check("SKILL.md frontmatter", sk.startswith("---\n") and "\nname:" in sk[:400]
          and "\ndescription:" in sk[:2000], "")

    # 语法检查
    bad_syntax = []
    for f in sorted(SCRIPTS.glob("*.py")):
        try:
            ast.parse(f.read_text(encoding="utf-8"), filename=str(f))
        except SyntaxError as e:
            bad_syntax.append(f"{f.name}: {e}")
    check("脚本语法", not bad_syntax, "; ".join(bad_syntax))

    # 包内链接检查
    broken: list[str] = []
    for f in sorted(ROOT.rglob("*.md")):
        if ".git" in f.parts:
            continue
        for m in LINK.finditer(f.read_text(encoding="utf-8")):
            target = m.group(1).rstrip(".,;`)：、")
            if target in OPTIONAL_TARGETS:
                continue
            if target.endswith("/"):
                p = ROOT / target
            else:
                p = ROOT / target
            if not p.exists() and not any((ROOT / target).with_suffix(ext).exists()
                                          for ext in (".md", ".py", ".csv")):
                broken.append(f"{f.relative_to(ROOT)} -> {target}")
    check("文档内相对链接", not broken, "; ".join(broken[:8]))

    # 敏感信息扫描（跳过规则定义自身，避免模式字面量误报）
    hits: list[str] = []
    extra = extra_patterns()
    for f in sorted(ROOT.rglob("*")):
        if not f.is_file() or ".git" in f.parts or "__pycache__" in f.parts:
            continue
        if f.name in ("verify_install.py", "private_patterns.txt", "README.md"):
            # README 与安装说明里的示例路径为通用占位符，单独豁免绝对路径检查
            if f.name != "README.md":
                continue
        if f.suffix.lower() not in (".md", ".py", ".csv", ".txt", ".json", ".yml", ".yaml"):
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if BANNED_COMMON.search(line) or any(p.search(line) for p in extra):
                hits.append(f"{f.relative_to(ROOT)}:{i} 敏感信息")
            elif f.name != "README.md" and BANNED_ABS.search(line):
                hits.append(f"{f.relative_to(ROOT)}:{i} 绝对路径")
    check("无私有资料/绝对路径残留", not hits, "; ".join(hits[:8]))

    # 依赖：必需缺失 FAIL，可选缺失 WARN（不再无条件 PASS）
    status = {d: ("OK" if importlib.util.find_spec(d) else "MISSING") for d in DEPS}
    miss_req = [d for d in DEPS_REQUIRED if status.get(d) == "MISSING"]
    miss_opt = [d for d in DEPS_OPTIONAL if status.get(d) == "MISSING"]
    check("Python 必需依赖", not miss_req,
          "全部可用" if not miss_req else "必需依赖缺失：" + ", ".join(miss_req) +
          "（执行 pip install -r requirements.txt）")
    if miss_opt:
        # 可选依赖只提示，不计入失败；用 check(name, True) 保持计数但标明 WARN
        check("Python 可选依赖", True, "WARN 缺失（仅增强功能）：" + ", ".join(miss_opt))


def smoke() -> dict[str, bool | None]:
    """返回 {name: True/False/None}；None = 可选依赖缺失而跳过，不计入 PASS 分母。"""
    out: dict[str, bool | None] = {}
    with tempfile.TemporaryDirectory(prefix="epr-smoke-") as td:
        tmp = Path(td)
        # 1) 出单链路
        xlsx = tmp / "smoke.xlsx"
        r = subprocess.run(
            [sys.executable, str(SCRIPTS / "build_opinion_xlsx.py"),
             str(ROOT / "examples" / "示例-审查意见单.md"), str(xlsx), "--force"],
            capture_output=True, text=True, encoding="utf-8", errors="replace")
        ok1 = r.returncode == 0 and xlsx.is_file() and "回读校验通过" in r.stdout
        out["出单链路"] = ok1
        if not ok1:
            print("  build_opinion_xlsx 输出：", (r.stdout + r.stderr).strip()[:600])

        # 2) 转曲 PDF 诊断 + 渲染（合成无文字层 PDF）
        try:
            import fitz
            pdf = tmp / "vector_sample.pdf"
            doc = fitz.open()
            page = doc.new_page(width=420, height=297)
            for i in range(6):
                page.draw_rect(fitz.Rect(20 + i * 60, 30, 60 + i * 60, 120),
                               color=(0, 0, 0), width=0.8)
            for i in range(4):
                page.draw_line(fitz.Point(20, 150 + i * 25),
                               fitz.Point(400, 150 + i * 25), color=(0, 0, 0))
            doc.save(str(pdf))
            doc.close()

            d = subprocess.run(
                [sys.executable, str(SCRIPTS / "render_vector_pdf.py"),
                 str(pdf), "--diagnose"],
                capture_output=True, text=True, encoding="utf-8", errors="replace")
            ok_diag = d.returncode == 0 and "文字字符" in d.stdout
            out["转曲诊断"] = ok_diag

            render_out = tmp / "render"
            r2 = subprocess.run(
                [sys.executable, str(SCRIPTS / "render_vector_pdf.py"),
                 str(pdf), "--page", "1", "--clip", "0.05,0.05,0.5,0.5",
                 "--scale", "3.0", "--gray", "--out", str(render_out)],
                capture_output=True, text=True, encoding="utf-8", errors="replace")
            pngs = list(render_out.glob("*.png")) if render_out.exists() else []
            out["分区渲染"] = r2.returncode == 0 and len(pngs) == 1
        except ImportError:
            # 可选依赖缺失：SKIP（不计 FAIL），consistency/project_audit 实跑保持必跑
            out["转曲诊断"] = None
            out["分区渲染"] = None
            print("  跳过转曲测试：未安装 PyMuPDF（可选依赖，SKIP 不计 FAIL）")

        # 3) 子进程实跑两个自检脚本（AST 语法解析无法发现运行时崩溃，如旧版 newline 参数）
        for nm, script, arg in [("consistency实跑", "consistency_check.py", "--self-test"),
                                ("project_audit实跑", "project_audit.py", "--self-test"),
                                ("逐回路校核自测", "check_panel_circuits.py", "--self-test"),
                                ("深度审查引擎自测", "panel_deep_audit.py", "--self-test"),
                                ("视觉覆盖引擎自测", "visual_coverage_audit.py", "--self-test"),
                                ("文字视觉差集自测", "text_vision_diff.py", "--self-test"),
                                ("电箱对照校核自测", "check_panel_registry.py", "--self-test"),
                                ("模板匹配自测", "plan_template_match.py", "--self-test"),
                                ("122/40处置清单自测", "plan_disposition.py", "--self-test"),
                                ("122/40处置清单校验", "plan_disposition.py", "--check"),
                                ("照明固化基准自测", "plan_lighting_solidify.py", "--self-test"),
                                ("跨专业对撞表自测", "cross_discipline_collision.py", "--self-test"),
                                ("跨专业对撞表校验", "cross_discipline_collision.py", "--check"),
                                ("供配电/消防配电固化自测", "plan_power_solidify.py", "--self-test"),
                                ("防雷接地固化自测", "plan_grounding_solidify.py", "--self-test"),
                                ("弱电与空规则包边界自测", "plan_weak_solidify.py", "--self-test"),
                                ("成果三件与G15~G20闸门自测", "deliverable_gate.py", "--self-test"),
                                ("文字锚点图框重建自测", "plan_sheets_text.py", "--self-test"),
                                ("目录图签双列核对自测", "catalog_titleblock_check.py", "--self-test"),
                                ("列对齐回路提取自测", "extract_panel_circuits_grid.py", "--self-test"),
                                ("回路候选查表校核自测", "audit_circuits_grid.py", "--self-test"),
                                ("逐图平面清点自测", "plan_sheet_inventory.py", "--self-test"),
                                ("范围受限台账初始化自测", "init_ledger_from_scope.py", "--self-test"),
                                ("图签字段补全抽取自测", "extract_titleblock.py", "--self-test"),
                                ("图签五项核对注入自测", "titleblock_injection_test.py", "--self-test"),
                                ("ATSE选型检查注入自测", "atse_selection_check.py", "--self-test"),
                                ("原文增补只读自测", "build_fulltext_augment.py", "--self-test"),
                                ("规范矩阵只读自测", "build_spec_matrix.py", "--self-test"),
                                ("专业规则包只读自测", "build_profession_rulepacks.py", "--self-test"),
                                ("金标case-02需人工复核口径", "benchmark_eval.py", "--case benchmark/case-02-配电箱金标"),
                                ("证据类型标注校验", "tag_evidence_type.py", "--check")]:
            r3 = subprocess.run(
                [sys.executable, str(SCRIPTS / script)] + arg.split(),
                capture_output=True, text=True, encoding="utf-8", errors="replace")
            out[nm] = r3.returncode == 0
            if not out[nm]:
                print(f"  {script} 实跑失败：", (r3.stderr or r3.stdout).strip()[:400])
    # 防回归：case-02 的「需人工复核」口径不得串到无此标注的其他案例
    r_case01 = subprocess.run(
        [sys.executable, str(SCRIPTS / "benchmark_eval.py"),
         "--case", str(ROOT / "benchmark/case-01-住宅")],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    out["金标口径不串案（case-01 无标注）"] = (
        r_case01.returncode == 0
        and "金标含需人工复核行" not in (r_case01.stdout + r_case01.stderr))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="技能安装自检")
    ap.add_argument("--no-smoke", action="store_true", help="跳过冒烟测试")
    args = ap.parse_args()

    static_checks()
    if not args.no_smoke:
        for name, ok in smoke().items():
            if ok is None:
                results.append((f"冒烟 · {name}", None, "可选依赖缺失，SKIP"))
            else:
                check(f"冒烟 · {name}", ok)

    print(f"\n=== electrical-plan-review 安装自检 @ {ROOT} ===")
    passed = 0
    counted = 0
    for name, ok, detail in results:
        if ok is None:
            print(f"[SKIP] {name}" + (f" — {detail}" if detail else ""))
            continue
        counted += 1
        flag = "PASS" if ok else "FAIL"
        if ok:
            passed += 1
        print(f"[{flag}] {name}" + (f" — {detail}" if detail else ""))
    print(f"\n{passed}/{counted} PASS（SKIP 不计入分母）")
    return 0 if passed == counted else 1


if __name__ == "__main__":
    raise SystemExit(main())
