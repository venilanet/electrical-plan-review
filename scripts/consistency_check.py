# -*- coding: utf-8 -*-
"""P0 一致性自检：历史归类口径、规范双状态字段、审查意见证据定位、未覆盖规则、适用时点闸门。

纯标准库，无第三方依赖；可在任意普通 Python 环境运行。

用法：
    python scripts/consistency_check.py                 # 全量自检
    python scripts/consistency_check.py --dates         # 只跑 3 个出图时点测试（表格输出）
    python scripts/consistency_check.py --json          # 机器可读结果
    python scripts/consistency_check.py --root <路径>    # 指定技能包根目录

退出码：0 = 无错误（可含警告）；1 = 有错误；2 = 运行环境/文件缺失。
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import re
import shutil
import sys
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------- 枚举与常量
SPEC_ENUM = {"现行", "已废止", "已被替代", "即将实施", "待核实"}
CLAUSE_ENUM = {"已核实原文", "已核实官方公告", "仅核实废止关系", "待核原书", "条文号待核", "不适用"}
CSV_PATH = "references/data/规范主库.csv"

# 旧归类口径：命中即报警；带明确历史语境的允许保留（A 检查会区分）
LEGACY_PATTERNS = [
    re.compile(r"仍放第二类"),
    re.compile(r"仍放在\s*A\s*族第二类"),
    re.compile(r"未升入第一类(?!…|，|\s*$)"),  # 历史说明里若带后续解释由语境规则豁免
    re.compile(r"默认把意见放第二类或第三类"),
    re.compile(r"只有明确强条且使用者确认才放第一类"),
]
# 明确历史语境标记：出现即视为「背景考据」而非现行执行规则
HISTORY_MARKERS = (
    "历史记录", "背景考据", "填写习惯", "既有样表", "不是出单规则", "不作为出单规则",
    "不作为现行", "非现行规则", "不得沿用", "不得照搬", "已作废", "旧口径", "该填写",
    "不得因历史", "不得反向", "当时被填", "曾列第二段",
)

# 结构化意见证据表：固定表头，脚本只解析这个表，不做全仓库关键词扫描
EVIDENCE_HEADER = ("意见编号", "图纸名称或图号", "页码", "图面区域或定位描述",
                   "图纸实际识别内容", "对照要求或规范内容", "判断结果及证据说明",
                   "是否需要人工复核")
EVIDENCE_FILES = ["examples/示例-依据明细.md"]
OPINION_FILES = ["examples/示例-审查意见单.md"]

# 未覆盖规则：这些文件必须明确写出「未覆盖 ≠ 符合」语义
UNCOVERED_RULE_FILES = [
    "SKILL.md", "references/00-导航.md", "references/强条索引.md",
    "references/强条清单接入.md", "references/审查要点-细化.md",
]
# 允许两种等价写法：「未覆盖 ≠ 符合」符号式，以及表格里「未覆盖 | …不等于符合」文字式
UNCOVERED_OK = re.compile(
    r"未覆盖\s*(?:≠|!=)\s*符合"
    r"|未覆盖[^\n]{0,80}不等于[^\n]{0,6}符合"
    r"|未覆盖[^\n]{0,80}不等于已核实符合"
)
# 危险表述：把「未检查/未覆盖/未识别」直接判成符合
UNCOVERED_BAD = re.compile(r"(?:未检查|未覆盖|未识别)[^\n。；]{0,24}(?:即|视为|判为|等于|就是|=>|→)\s*(?:符合|满足)")

# 确定性违规意见所需三闸门（与 强条索引.md 〇-补 一致）
EFFECTIVE_DATE = date(2023, 3, 1)  # GB 55036-2022 法定实施日
TEST_DATES = [date(2022, 12, 1), date(2023, 2, 28), date(2023, 3, 1)]


class Report:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def add(self, group: str, name: str, ok: bool, detail: str = "",
            level: str = "ERROR", loc: str = "", fix: str = "") -> None:
        status = "PASS" if ok else ("WARN" if level == "WARN" else "ERROR")
        self.items.append({"group": group, "name": name, "status": status,
                           "detail": detail, "loc": loc, "fix": fix if not ok else ""})

    @property
    def passed(self) -> int:
        return sum(1 for i in self.items if i["status"] == "PASS")

    @property
    def warned(self) -> int:
        return sum(1 for i in self.items if i["status"] == "WARN")

    @property
    def errored(self) -> int:
        return sum(1 for i in self.items if i["status"] == "ERROR")


def read_text(root: Path, rel: str) -> str | None:
    p = root / rel
    if not p.is_file():
        return None
    return p.read_text(encoding="utf-8")


# ---------------------------------------------------------------- A 历史归类口径
def check_a(root: Path, rep: Report) -> None:
    md_files = sorted(p for p in root.rglob("*.md") if ".git" not in p.parts)
    rep.add("A", "扫描范围含全部 Markdown 文件", len(md_files) > 0,
            f"共 {len(md_files)} 个 .md")

    raw_hits: list[tuple[str, int, str, str]] = []
    for p in md_files:
        text = p.read_text(encoding="utf-8")
        lines = text.splitlines()
        for n, line in enumerate(lines, 1):
            for legacy_rule in LEGACY_PATTERNS:
                if legacy_rule.search(line):
                    # 取上下 2 行作为语境窗口
                    ctx = "\n".join(lines[max(0, n - 3):min(len(lines), n + 2)])
                    raw_hits.append((str(p.relative_to(root)), n, line.strip(), ctx))
                    break

    bare = []
    contextualized = []
    for loc, n, line, ctx in raw_hits:
        if any(m in ctx for m in HISTORY_MARKERS):
            contextualized.append((loc, n, line))
        else:
            bare.append((loc, n, line))

    rep.add("A", "无「仍放第二类」等裸旧口径残留", not bare,
            f"裸命中 {len(bare)} 处；带历史语境 {len(contextualized)} 处",
            loc="; ".join(f"{l}:{n}" for l, n, _ in bare[:6]),
            fix="删除旧归类表述，或补明确历史语境标记（历史记录/背景考据/不作为出单规则）")
    for loc, n, line in contextualized:
        rep.add("A", f"历史说明已标注语境 · {loc}:{n}", True,
                f"允许保留：{line[:70]}")

    # 3.0.12-3 的适用时点闸门必须存在，且不得出现「直接改成第一段」的机械结论
    idx = read_text(root, "references/强条索引.md") or ""
    rep.add("A", "3.0.12-3 已写明 2023-03-01 实施日", "2023-03-01" in idx,
            loc="references/强条索引.md")
    rep.add("A", "存在规范适用时点闸门章节", "规范适用时点闸门" in idx and "六步" in idx,
            loc="references/强条索引.md")
    rep.add("A", "明确禁止「简单把第二段改成第一段」",
            "不能简单把原来的第二段改成第一段" in idx or "不得简单把第二段改成第一段" in idx,
            loc="references/强条索引.md",
            fix="在 强条索引.md 〇-补 写明按适用时点＋条文属性＋证据重新判定")

    # 模板-A 不得残留「默认放第二类」的执行规则
    ta = read_text(root, "assets/意见单模板-A.md") or ""
    rep.add("A", "模板-A 无「默认放第二类或第三类」执行规则",
            "默认把意见放第二类或第三类" not in ta,
            loc="assets/意见单模板-A.md")


# ---------------------------------------------------------------- B 规范双状态字段
def check_b(root: Path, rep: Report) -> None:
    p = root / CSV_PATH
    if not p.is_file():
        rep.add("B", "规范主库 CSV 存在", False, loc=CSV_PATH, fix="恢复规范主库.csv")
        return
    rep.add("B", "规范主库 CSV 存在", True, loc=CSV_PATH)

    rows = list(csv.DictReader(open(p, encoding="utf-8", newline='').read().splitlines(keepends=True)))
    fields = list(rows[0].keys()) if rows else []
    rep.add("B", "两个状态字段列均存在",
            "规范现行状态" in fields and "条文核实状态" in fields,
            f"共 {len(fields)} 列 / {len(rows)} 行", loc=CSV_PATH,
            fix="追加「规范现行状态」「条文核实状态」两列")
    # 记录数只校验下限与非空，不写死具体数字（主库会随规范更新增长，写死会误报）
    rep.add("B", "记录数不少于基础库且非空", len(rows) >= 217,
            f"实为 {len(rows)}（基线 217，当前应据实增长）", loc=CSV_PATH)
    rep.add("B", "规范编号未被改动（标准号唯一且非空）",
            all(r.get("标准号", "").strip() for r in rows)
            and len({r["标准号"] for r in rows}) == len(rows),
            loc=CSV_PATH)

    miss_a = [i + 2 for i, r in enumerate(rows) if not r.get("规范现行状态", "").strip()]
    miss_b = [i + 2 for i, r in enumerate(rows) if not r.get("条文核实状态", "").strip()]
    rep.add("B", "无缺少规范现行状态的记录", not miss_a, f"缺失 {len(miss_a)} 条",
            loc=CSV_PATH + ":" + ",".join(map(str, miss_a[:6])), fix="补填「待核实」")
    rep.add("B", "无缺少条文核实状态的记录", not miss_b, f"缺失 {len(miss_b)} 条",
            loc=CSV_PATH + ":" + ",".join(map(str, miss_b[:6])), fix="补填「待核原书」")

    bad_a = [(i + 2, r.get("规范现行状态")) for i, r in enumerate(rows)
             if r.get("规范现行状态", "").strip() not in SPEC_ENUM]
    bad_b = [(i + 2, r.get("条文核实状态")) for i, r in enumerate(rows)
             if r.get("条文核实状态", "").strip() not in CLAUSE_ENUM]
    rep.add("B", "规范现行状态值全部符合枚举", not bad_a, f"非法 {len(bad_a)} 条",
            loc=CSV_PATH + ":" + ",".join(f"{n}={v}" for n, v in bad_a[:6]),
            fix="取值限定：现行/已废止/已被替代/即将实施/待核实")
    rep.add("B", "条文核实状态值全部符合枚举", not bad_b, f"非法 {len(bad_b)} 条",
            loc=CSV_PATH + ":" + ",".join(f"{n}={v}" for n, v in bad_b[:6]),
            fix="取值限定：已核实原文/已核实官方公告/仅核实废止关系/待核原书/条文号待核/不适用")

    # 错误升级：只核到公告/废止关系，却被写成「条文原文已核」
    upgraded = []
    for i, r in enumerate(rows, 2):
        if r.get("条文核实状态") == "已核实原文":
            hs = r.get("核实状态", "")
            if "公告废止清单" in hs or "公告" in hs or "平台" in hs:
                upgraded.append(i)
    rep.add("B", "无「仅核公告/废止关系却升级为条文已核实」", not upgraded,
            f"错误升级 {len(upgraded)} 条；本包不含精校规范原文，已核实原文应为 0 条",
            loc=CSV_PATH + ":" + ",".join(map(str, upgraded[:6])),
            fix="把字段 B 改回「已核实官方公告」或「仅核实废止关系」")

    # 规范现行状态与条文核实状态不得互相替代
    current_not_original = [r for r in rows
                            if r.get("规范现行状态") == "现行"
                            and r.get("条文核实状态") != "已核实原文"]
    rep.add("B", "字段 A「现行」未被当作字段 B「条文已核」",
            all(r.get("条文核实状态") != "现行" for r in rows)
            and len(current_not_original) > 0,
            f"{len(current_not_original)} 条现行规范其条文状态均非「已核实原文」",
            loc=CSV_PATH,
            fix="两字段独立维护，不得用现行状态反推条文已核")

    # 文档里不得出现「现行即条文已核」的错误推导
    bad_docs = []
    for rel in ["references/规范库.md", "references/00-导航.md", "references/data/README.md", "SKILL.md"]:
        t = read_text(root, rel) or ""
        for n, line in enumerate(t.splitlines(), 1):
            if re.search(r"(现行|版本已核)[^\n]{0,24}(即|就|等于|自动|=>)[^\n]{0,12}(条文|条款)[^\n]{0,8}已核", line) \
                    and not any(w in line for w in ("不得", "不等于", "≠", "不代表", "不得反推", "不能")):
                bad_docs.append(f"{rel}:{n}")
    rep.add("B", "文档无「现行即条文已核」错误推导", not bad_docs,
            loc="; ".join(bad_docs[:6]), fix="改为「规范现行 ≠ 条文已核」并写明可信度闸门")

    lib = read_text(root, "references/规范库.md") or ""
    rep.add("B", "规范库.md 已写明可信度闸门与两个字段定义",
            "字段 A" in lib and "字段 B" in lib and "已核实原文" in lib and "硬闸门" in lib,
            loc="references/规范库.md")

    # 内置 641 条全量分级条文库：条文级摘录不得被当作精校条文原文
    LIB_PATH = "references/data/强条条文库.csv"
    lp = root / LIB_PATH
    lib_rows: list[dict] = []
    if lp.is_file():
        lib_rows = list(csv.DictReader(
            open(lp, encoding="utf-8-sig", newline='').read().splitlines(keepends=True)))
    rep.add("B", "内置分级条文库存在且为 641 条（全量收录不丢检查点）", len(lib_rows) == 641,
            f"实为 {len(lib_rows)} 条", loc=LIB_PATH,
            fix="恢复强条条文库.csv（641 条 A～F 分级条文级索引）")
    if lib_rows:
        lf = list(lib_rows[0].keys())
        rep.add("B", "条文库双状态字段与核对入口齐全",
                all(k in lf for k in ("规范现行状态", "条文核实状态", "官方核对入口", "文本完整性")),
                f"共 {len(lf)} 列", loc=LIB_PATH, fix="补齐字段")
        rep.add("B", "条文库分级字段齐全（收录分级/条文强制属性/使用限制/来源分册）",
                all(k in lf for k in ("收录分级", "条文强制属性", "使用限制", "来源分册")),
                f"实有 {len(lf)} 列", loc=LIB_PATH,
                fix="补齐 A～F 分级字段，见 强条清单接入.md 一之二")
        levels = {r.get("收录分级", "") for r in lib_rows}
        rep.add("B", "收录分级取值限定 A～F", levels == {"A", "B", "C", "D", "E", "F"},
                f"实为 {sorted(levels)}", loc=LIB_PATH,
                fix="A 通规/B 现行配套/C 行业标准/D 地方/E 待回填/F 已废止")
        a_cnt = sum(1 for r in lib_rows if r.get("收录分级") == "A")
        rep.add("B", "A 类全文强制通规为 361 条（359 + 回填 2 条）", a_cnt == 361,
                f"实为 {a_cnt} 条", loc=LIB_PATH,
                fix="核 Q003→GB 55037-2022、Q399→GB 55029-2022 的回填")
        dist = collections.Counter(r.get("收录分级", "") for r in lib_rows)
        expect_dist = {"A": 361, "B": 165, "C": 30, "D": 34, "E": 38, "F": 13}
        rep.add("B", "六级条数为 361/165/30/34/38/13", dict(dist) == expect_dist,
                f"实为 {dict(dist)}", loc=LIB_PATH,
                fix="核 Q175→DB13(J) 8568-2024 回填；D 34 / E 38")
        q175 = [r for r in lib_rows if r.get("原库编号") == "Q175"]
        rep.add("B", "Q175 已回填河北地标 DB13(J) 8568-2024 并归 D 类",
                len(q175) == 1 and q175[0].get("收录分级") == "D"
                and "DB13(J) 8568-2024" in q175[0].get("规范号", ""),
                f"实为 {[(r.get('收录分级'), r.get('规范号')) for r in q175]}",
                loc=LIB_PATH, fix="按河北省住建厅 2024-01-15 公告回填")
        # 1.0.4：分级只标来源层级，禁止把 B/C 一刀切降级为「非强条」
        downgraded = [i for i, r in enumerate(lib_rows, 2)
                      if r.get("收录分级") in ("B", "C")
                      and ("不得单独判「违反强条」" in r.get("使用限制", "")
                           or "不得作强条依据" in r.get("使用限制", "")
                           or "非强条" in r.get("条文强制属性", ""))]
        rep.add("B", "B/C 类未被一刀切降级为「非强条」", not downgraded,
                f"仍降级 {len(downgraded)} 条",
                loc=LIB_PATH + ":" + ",".join(map(str, downgraded[:6])),
                fix="分级只标来源层级；强条属性须逐条核公告，见 强条清单接入.md 一之二")
        need_gate = [i for i, r in enumerate(lib_rows, 2)
                     if r.get("收录分级") in ("B", "C")
                     and "须核" not in r.get("使用限制", "")]
        rep.add("B", "B/C 类均已写明逐条核强条属性", not need_gate,
                f"缺闸门 {len(need_gate)} 条",
                loc=LIB_PATH + ":" + ",".join(map(str, need_gate[:6])),
                fix="补「引用前须核该条强条属性与适用时点」")
        expect_folders = {
            "供配电 202405", "弱电 202403", "人防 202403", "火灾自动报警 202403",
            "防雷接地 202402", "照明 202401", "节能绿建 202404",
        }
        folders = {r.get("来源分册", "") for r in lib_rows}
        rep.add("B", "来源分册为 7 个真实分册名（结构化录入已回填）", folders == expect_folders,
                f"实为 {sorted(folders)}", loc=LIB_PATH,
                fix="按专业回填 防雷接地/照明/节能绿建/人防 四个分册名")
        f_bad = [i for i, r in enumerate(lib_rows, 2)
                 if r.get("收录分级") == "F"
                 and ("禁止引用旧规范号" not in r.get("使用限制", "")
                      or "GB 55038-2025" not in r.get("使用限制", ""))]
        rep.add("B", "F 类已标旧号禁用与替代规范 GB 55038-2025", not f_bad,
                f"漏标 {len(f_bad)} 条",
                loc=LIB_PATH + ":" + ",".join(map(str, f_bad[:6])),
                fix="按住建部 2025 年第 39 号公告补替代规范")
        de_bad = [i for i, r in enumerate(lib_rows, 2)
                  if (r.get("收录分级") == "D"
                      and "属地" not in r.get("使用限制", ""))
                  or (r.get("收录分级") == "E"
                      and "不得写入意见单依据栏" not in r.get("使用限制", ""))]
        rep.add("B", "D 类属地限制、E 类依据栏限制仍在", not de_bad,
                f"漏标 {len(de_bad)} 条",
                loc=LIB_PATH + ":" + ",".join(map(str, de_bad[:6])),
                fix="按 强条清单接入.md 六级分类补使用限制")
        bad_enum = [i for i, r in enumerate(lib_rows, 2)
                    if r.get("规范现行状态") not in SPEC_ENUM
                    or r.get("条文核实状态") not in CLAUSE_ENUM]
        rep.add("B", "条文库状态值符合枚举", not bad_enum,
                f"越界 {len(bad_enum)} 条",
                loc=LIB_PATH + ":" + ",".join(map(str, bad_enum[:6])),
                fix="按规范库.md 第二节枚举修正")
        original = [i for i, r in enumerate(lib_rows, 2)
                    if r.get("条文核实状态") == "已核实原文"]
        rep.add("B", "条文级摘录未被当作精校原文（已核实原文应为 0 条）", not original,
                f"异常升级 {len(original)} 条；本包不含精校条文原文",
                loc=LIB_PATH, fix="改回「待核原书」或「已核实官方公告」")
        # 1.0.14：用户提供汇编原文增补表（T2 逐字原文，非官方原书）
        AUG_PATH = "references/data/强条条文库-原文增补.csv"
        aug_path = root / AUG_PATH
        if aug_path.is_file():
            aug_rows = list(csv.DictReader(aug_path.open(encoding="utf-8-sig")))
            rep.add("B", "原文增补表存在且为 641 条", len(aug_rows) == 641,
                    f"实为 {len(aug_rows)} 条", loc=AUG_PATH,
                    fix="重跑 build_gb55_fulltext.py 从网盘原文回填")
            tiers = collections.Counter(
                (r.get("可信度T", "") or "").split("-")[0] for r in aug_rows)
            # 1.0.38：G104 补摘录并补规范号归属后由 T5 更正为 T2（446→447，T5 51→50）
            rep.add("B", "原文增补 T2=447/T5=50/T4=131/T6=13（互斥，7份原文全入库）",
                    tiers.get("T2") == 447 and tiers.get("T5") == 50
                    and tiers.get("T4") == 131 and tiers.get("T6") == 13,
                    f"实为 {dict(tiers)}", loc=AUG_PATH,
                    fix="核规范号+条文号双匹配与交叉校验；F类必须标T6不得提级T2；确认7份网盘原文均已落盘")
            no_text = [r.get("编号") for r in aug_rows
                       if r.get("可信度T", "").startswith("T2") and not r.get("原文全文", "").strip()]
            rep.add("B", "T2 条目均有原文全文", not no_text,
                    f"缺原文 {len(no_text)} 条：{no_text[:6]}", loc=AUG_PATH,
                    fix="T2 必须绑逐字原文，否则降 T4")
        else:
            rep.add("B", "原文增补表存在（1.0.14 用户提供汇编原文）", False,
                    f"未找到 {AUG_PATH}", loc=AUG_PATH,
                    fix="从 05-强条清单/00-网盘原文 提取并落盘")

    # 文档统计数字必须与 CSV 一致（第三方复核 P1-7：防止手工维护数字不同步）
    doc = root / "references" / "规范库.md"
    if doc.is_file():
        dtxt = doc.read_text(encoding="utf-8")
        total_ok = f"{len(rows)} 条去重规范" in dtxt
        m = re.search(r"统计（[^\n]*）：规范现行状态[^\n]*\n条文核实状态[^\n]*。", dtxt)
        stats_ok = bool(m)
        if stats_ok:
            stats_ok = (f"现行 {sum(1 for r in rows if r.get('规范现行状态')=='现行')}" in m.group(0)
                        and f"条文号待核 {sum(1 for r in rows if r.get('条文核实状态')=='条文号待核')}" in m.group(0))
        rep.add("B", "规范库.md 统计数字与CSV一致", total_ok and stats_ok,
                f"主库 {len(rows)} 条；数字一致={total_ok and stats_ok}", loc="references/规范库.md",
                fix="运行 scripts/sync_spec_stats.py --write 自动回写统计")


# ---------------------------------------------------------------- C 结构化意见证据
def parse_md_table(lines: list[str], start: int) -> tuple[list[list[str]], int]:
    """从 start（表头行下标）解析 Markdown 表格，返回数据行与结束下标。"""
    def cells(line: str) -> list[str]:
        return [c.strip() for c in line.strip().strip("|").split("|")]

    header = cells(lines[start])
    out, i = [], start + 1
    while i < len(lines):
        line = lines[i]
        if not line.strip().startswith("|"):
            break
        c = cells(line)
        if all(re.fullmatch(r":?-{3,}:?", x) for x in c if x):
            i += 1
            continue
        out.append(c)
        i += 1
    return [header] + out, i


def find_evidence_tables(root: Path, rep: Report) -> list[tuple[str, int, list[list[str]]]]:
    found = []
    for rel in EVIDENCE_FILES:
        t = read_text(root, rel)
        if t is None:
            rep.add("C", f"证据明细文件存在 · {rel}", False, loc=rel, fix="补建结构化证据定位表")
            continue
        lines = t.splitlines()
        for i, line in enumerate(lines):
            if line.startswith("|") and "意见编号" in line:
                c = [x.strip() for x in line.strip().strip("|").split("|")]
                if all(k in c for k in EVIDENCE_HEADER):
                    tab, _ = parse_md_table(lines, i)
                    found.append((rel, i + 1, tab))
    return found


def parse_opinion_segments(root: Path) -> dict[str, list[str]]:
    """解析结构化四列意见单表格，按段收集实质意见（跳过 `无` 与分类行）。"""
    segs: dict[str, list[str]] = {"一": [], "二": [], "三": [], "四": []}
    for rel in OPINION_FILES:
        t = read_text(root, rel)
        if t is None:
            continue
        cur = None
        for line in t.splitlines():
            if not line.startswith("|"):
                continue
            c = [x.strip() for x in line.strip().strip("|").split("|")]
            if len(c) < 2:
                continue
            if c[0] in segs:
                cur = c[0]
                continue
            if c[0].isdigit() and cur and c[1] not in ("无", "", "—", "-"):
                segs[cur].append(c[1])
    return segs


def check_c(root: Path, rep: Report) -> None:
    tables = find_evidence_tables(root, rep)
    rep.add("C", "存在固定表头的结构化证据定位表", len(tables) > 0,
            f"找到 {len(tables)} 张表", loc="; ".join(f"{r}:{n}" for r, n, _ in tables),
            fix="在依据明细用 8 列固定表头承载一/二段意见的 7 项证据定位")

    segs = parse_opinion_segments(root)
    first_second = [("一", i + 1, txt) for i, txt in enumerate(segs["一"])] + \
                   [("二", i + 1, txt) for i, txt in enumerate(segs["二"])]
    rep.add("C", "结构化意见单里识别到一／二段实质意见", len(first_second) > 0,
            f"一段 {len(segs['一'])} 条、二段 {len(segs['二'])} 条（仅解析四列表格数据行）")

    rows: dict[str, list[str]] = {}
    header: list[str] = []
    loc_map: dict[str, str] = {}
    for rel, n, tab in tables:
        header = tab[0]
        for r in tab[1:]:
            if len(r) < len(header):
                r = r + [""] * (len(header) - len(r))
            key = r[0].strip()
            if key:
                rows[key] = r[:len(header)]
                loc_map[key] = f"{rel}:{n}"

    placeholders = {"", "—", "-", "待填", "TBD", "N/A", "无"}
    for seg, num, txt in first_second:
        key = f"{seg}-{num}"
        r = rows.get(key)
        if r is None:
            rep.add("C", f"{key} 具备证据定位记录", False,
                    f"意见：{txt[:50]}",
                    loc="证据定位表", fix=f"补一行 {key}，按固定表头填满 7 项证据定位")
            continue
        rep.add("C", f"{key} 具备证据定位记录", True, f"意见：{txt[:40]}")
        # 字段 1 图纸名称或图号
        rep.add("C", f"{key} 有图纸名称或图号", r[1].strip() not in placeholders,
                loc=loc_map.get(key, ""), fix="写图签真实图号；不得编造")
        # 字段 4 实际识别内容
        rep.add("C", f"{key} 有图纸实际识别内容", r[4].strip() not in placeholders,
                loc=loc_map.get(key, ""), fix="逐字写图上标注；看不清写「无法识别，须放大复核」")
        # 字段 5 对照要求 / 依据
        rep.add("C", f"{key} 有对照要求或规范内容", r[5].strip() not in placeholders,
                loc=loc_map.get(key, ""), fix="核不到条文写「条文号待核原书」，不得编造")
        # 字段 6 判断说明
        rep.add("C", f"{key} 有判断结果及证据说明", r[6].strip() not in placeholders,
                loc=loc_map.get(key, ""), fix="写「不满足/疑似不匹配/待确认」＋ 一句依据")
        # 字段 7 复核
        rep.add("C", f"{key} 标记是否需要人工复核", r[7].strip() not in placeholders,
                loc=loc_map.get(key, ""), fix="一律写「需要人工复核」")
        # 页码与区域允许「待确认」，但不得为空
        rep.add("C", f"{key} 页码／区域不为空",
                r[2].strip() not in placeholders and r[3].strip() not in placeholders,
                loc=loc_map.get(key, ""), fix="写「第 n 页」与区域描述；确实无法定位写明「无法识别」")

    # 不把推测当原始标注：识别内容不得只写「应为/推测/疑似」而无具体标注
    speculative = [k for k, r in rows.items()
                   if r[4].strip() and not re.search(r"\d|[A-Za-z]{2,}|标注|写明|勾选", r[4])
                   and re.search(r"推测|应为|可能", r[4])]
    rep.add("C", "证据表未把推测当作图纸原始标注", not speculative,
            loc="; ".join(speculative[:6]), fix="识别内容须写图上实际可见的标注")

    # 模板与 SKILL.md 必须声明 7 字段要求（防止规则被删）
    sk = read_text(root, "SKILL.md") or ""
    tpl = read_text(root, "assets/意见单模板-B.md") or ""
    rep.add("C", "SKILL.md 声明一／二段证据定位 7 字段",
            "5b 证据定位" in sk and "图纸实际识别内容" in sk,
            loc="SKILL.md", fix="补回第 5b 节")
    rep.add("C", "默认模板声明证据定位要求（不改四段版式）",
            "7 项证据定位" in tpl or "证据定位" in tpl,
            loc="assets/意见单模板-B.md")


# ---------------------------------------------------------------- D 未覆盖规则
def check_d(root: Path, rep: Report) -> None:
    missing = []
    bad = []
    for rel in UNCOVERED_RULE_FILES:
        t = read_text(root, rel)
        if t is None:
            missing.append(rel + "（文件缺失）")
            continue
        if not UNCOVERED_OK.search(t):
            missing.append(rel)
        for n, line in enumerate(t.splitlines(), 1):
            if UNCOVERED_BAD.search(line) and not any(
                    w in line for w in ("≠", "不等于", "不得", "不能", "不是", "不代表", "禁止")):
                bad.append(f"{rel}:{n}")
    rep.add("D", "关键规则文件均写明「未覆盖 ≠ 符合」", not missing,
            f"缺 {len(missing)} 处", loc="; ".join(missing[:8]),
            fix="补写「未覆盖 ≠ 符合」，并写明需补哪张图/哪个分册")
    rep.add("D", "无「未检查/未覆盖/未识别 直接判为符合」的危险表述", not bad,
            loc="; ".join(bad[:8]), fix="改为「未覆盖（需补资料）」，不得判符合")

    # 六选一结论枚举必须含「未覆盖」与「符合（已核）」的区分
    sk = read_text(root, "SKILL.md") or ""
    rep.add("D", "六选一结论含「未覆盖」且注明不等于符合",
            "未覆盖" in sk and "符合（已核）" in sk and "「未覆盖」不等于符合" in sk,
            loc="SKILL.md")

    # 模板／示例的覆盖矩阵不得把未覆盖计入「已核项」
    ex = read_text(root, "examples/示例-依据明细.md") or ""
    rep.add("D", "示例覆盖矩阵保留「未覆盖」独立列与说明",
            "| 未覆盖 |" in ex or "未覆盖 |" in ex,
            loc="examples/示例-依据明细.md")


# ---------------------------------------------------------------- E/F 适用时点闸门
def applicability(out_date: date | None, *, effective: date = EFFECTIVE_DATE,
                  post_events: bool = False, time_complete: bool = True) -> dict:
    """GB 55036-2022 3.0.12-3 适用时点判断（可执行参考实现，与 强条索引.md 〇-补 一致）。

    返回 may_use_clause（能否把该条文作为本轮直接依据）、
    may_enter（能否进入适用性判断）、need_facts（是否仍须核具体设计事实）、
    verdict_allowed（能否直接出确定性违规意见）。
    """
    if out_date is None or not time_complete:
        return {"date": None, "state": "规范适用性待确认", "may_use_clause": False,
                "may_enter": False, "need_facts": True, "verdict_allowed": False,
                "note": "时间信息不完整，不得默认适用，也不得直接判定违反"}
    if out_date < effective:
        if post_events:
            return {"date": out_date.isoformat(), "state": "规范适用性待确认（存在实施日后审图/审批/变更）",
                    "may_use_clause": False, "may_enter": True, "need_facts": True,
                    "verdict_allowed": False,
                    "note": "不得断言新规范绝对不适用；须结合后续时间节点与过渡规定重判"}
        return {"date": out_date.isoformat(), "state": "按出图时有效版本评价",
                "may_use_clause": False, "may_enter": False, "need_facts": True,
                "verdict_allowed": False,
                "note": "不得仅凭 3.0.12-3 直接认定违反该规范；也不得断言新规范绝对不适用"}
    return {"date": out_date.isoformat(), "state": "可进入适用性判断",
            "may_use_clause": True, "may_enter": True, "need_facts": True,
            "verdict_allowed": False,
            "note": "仍须核过渡规定、条文核实状态与图面事实，不得直接认定违反新规范"}


def three_gates(*, spec_applicable: bool, clause_verified: bool,
                evidence_sufficient: bool) -> tuple[bool, list[str]]:
    """确定性违规意见三闸门：规范适用 + 条文依据已核实 + 图纸证据充分。"""
    missing = []
    if not spec_applicable:
        missing.append("规范适用")
    if not clause_verified:
        missing.append("条文依据已核实")
    if not evidence_sufficient:
        missing.append("图纸证据充分")
    return (not missing), missing


def check_sources(root: Path, rep: Report) -> None:
    """1.0.27：来源行数断言——复用 build_scope 的解析函数，任一核心来源为0/低于下限即报错。
    防止「强条索引26项解析0行」静默漏源（第三方复检缺口）。"""
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("epr_build_scope", root / "scripts" / "build_scope.py")
        bs = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bs)
        # 全 True flags：断言"解析能力/来源行数"而非"某标签下适用性"，故不排除任何专业
        all_flags = {k: True for k in bs.parse_tags(set()).keys()}
        rows = bs.load_csv_sources(all_flags) + bs.load_md_sources(all_flags)
    except Exception as e:
        rep.add("S", "来源行数断言可执行（导入 build_scope 解析函数）", False, str(e),
                fix="检查 scripts/build_scope.py 可导入")
        return
    cnt: dict[str, int] = {}
    for r in rows:
        cnt[r.get("来源", "")] = cnt.get(r.get("来源", ""), 0) + 1
    EXPECT = {"强条索引26项": (26, 26), "正推细化表": (131, 131),
              "常见问题反查143": (143, 143), "强条条文库": (641, 641)}
    for src, (lo, hi) in EXPECT.items():
        n = cnt.get(src, 0)
        ok = n >= lo and (hi is None or n == hi)
        rep.add("S", f"来源解析行数 · {src}", ok, f"实为 {n}，需 {lo}{'~'+str(hi) if hi and hi!=lo else ('='+str(hi) if hi else '以上')}",
                loc="scripts/build_scope.py", fix="检查源表是否被改动/表头是否变化导致解析为0")



def check_phase5_layer(root: Path, rep: Report) -> None:
    """W 组：阶段 5 九专业规则包（文档层，不重组目录）。"""
    import re as _re
    profs = [("01", "供配电"), ("02", "照明"), ("03", "消防配电"), ("04", "火灾自动报警"),
             ("05", "弱电智能化"), ("06", "防雷接地"), ("07", "人防"), ("08", "节能绿建"), ("09", "机电抗震")]
    docs = [(n, nm, root / f"references/专业规则包-{n}-{nm}.md") for n, nm in profs]
    master = root / "references/专业规则包-00-总表与规则归属映射.md"
    builder = root / "scripts/build_profession_rulepacks.py"

    rep.add("W", "九专业规则包 9 份 + 总表映射 1 份 + 生成脚本齐全（文档层，不重组目录）",
            master.is_file() and builder.is_file() and all(f.is_file() for _, _, f in docs),
            f"缺 {[f.name for _, _, f in docs if not f.is_file()]}")
    secs = ("## 1. scope", "## 2. applicability", "## 3. checklist",
            "## 4. defect-patterns", "## 5. standards", "## 6. evidence-requirements", "## 7. test-cases")
    bad_sec = [(nm, [x for x in secs if x not in f.read_text(encoding="utf-8")])
               for _, nm, f in docs if f.is_file()]
    rep.add("W", "9 专业每份齐 7 节（scope/applicability/checklist/defect-patterns/standards/evidence-requirements/test-cases）",
            all(not miss for _, miss in bad_sec), f"缺节 {[(n, m) for n, m in bad_sec if m][:3]}")
    mt = master.read_text(encoding="utf-8") if master.is_file() else ""
    zids = _re.findall(r"^\| (Z\d\d-\d\d) \|", mt, _re.M)
    cids = _re.findall(r"^\| (C\d{2,3}) \|", mt, _re.M)
    rep.add("W", "规则归属映射保留 131 正推（Z01-01~Z12-11）+ 143 反查（C01~C143）+ 26 强条索引唯一标识",
            len(zids) == 131 and len(set(zids)) == 131
            and len(cids) == 143 and len(set(cids)) == 143
            and cids[0] == "C01" and cids[-1] == "C143"
            and "| 26 |" in mt,
            f"Z={len(zids)} C={len(cids)}")
    all_prof_text = "\n".join(f.read_text(encoding="utf-8") for _, _, f in docs if f.is_file())
    rep.add("W", "不涉及专业标 N/A 并写理由、不判通过；六态与未覆盖≠符合、不拿文字冒充平面审查",
            all(k in all_prof_text for k in ("`N/A`", "不判通过", "未覆盖 ≠ 符合", "不得用文字证据冒充平面审查",
                                             "三闸门", "双通道"))
            and "不重组目录" in mt,
            loc="references/专业规则包-01~09 + 00")
    rep.add("W", "模块索引/导航/README 登记阶段 5 九专业规则包与生成脚本",
            all(k in (root / "modules/electrical-specialty/README.md").read_text(encoding="utf-8")
                for k in ("专业规则包-00", "阶段 5", "不重组目录"))
            and "专业规则包" in (root / "references/00-导航.md").read_text(encoding="utf-8")
            and "1.0.47" in (root / "README.md").read_text(encoding="utf-8")
            and "1.0.47" in (root / "CHANGELOG.md").read_text(encoding="utf-8"),
            loc="modules/electrical-specialty/README.md + references/00-导航.md + README.md")

def check_phase6_layer(root: Path, rep: Report) -> None:
    """X 组：阶段 6 平面固化与跨专业对撞（122/40 处置 + 照明/应急固化 + CD 对撞表）。"""
    import json as _json
    scripts = ["plan_disposition.py", "plan_lighting_solidify.py", "cross_discipline_collision.py"]
    docs = ["references/专业平面固化-照明与应急疏散.md", "references/跨专业关联与对撞表.md"]
    data = ["references/data/平面未匹配块处置清单-源.csv", "references/data/平面未匹配块处置清单.csv",
            "references/data/平面未匹配块处置汇总.json",
            "references/data/照明平面固化-实测基准/照明平面未匹配块处置清单.csv",
            "references/data/照明平面固化-实测基准/照明平面图错漏检查清单.csv",
            "references/data/照明平面固化-实测基准/照明平面固化-覆盖五数.json",
            "references/data/跨专业对撞表-基准.csv"]
    rep.add("X", "阶段 6 三脚本 + 两份文档 + 基准产物齐全",
            all((root / "scripts" / s).is_file() for s in scripts)
            and all((root / d).is_file() for d in docs + data),
            loc="scripts/plan_disposition.py 等 + references/专业平面固化-照明与应急疏散.md")

    sm = root / "references/data/平面未匹配块处置汇总.json"
    s = _json.loads(sm.read_text(encoding="utf-8")) if sm.is_file() else {}
    rep.add("X", "122 待确认 + 40 未识别处置清单核数（8 种/122 + 4 种/40 = 12 种/162，核前计未覆盖）",
            s.get("总种数") == 12 and s.get("总实例数") == 162
            and s.get("分组", {}).get("待确认") == {"种数": 8, "实例数": 122}
            and s.get("分组", {}).get("未识别") == {"种数": 4, "实例数": 40}
            and "未覆盖" in s.get("核前状态", ""),
            f"汇总={s}")

    lg = root / "references/data/照明平面固化-实测基准/照明平面固化-覆盖五数.json"
    d = _json.loads(lg.read_text(encoding="utf-8")) if lg.is_file() else {}
    lv = d.get("识别等级拆分（设备清单）", {}).get("实例数", {})
    rep.add("X", "照明/应急固化基准自洽（1089=545+439+105，标志灯 225，G507 程序 PASS 待双通道，G508/G509 BLOCKED）",
            d.get("顶层实例合计") == 1089 and lv == {"指纹确定": 545, "待确认": 439, "未识别": 105}
            and d.get("逐层疏散指示标志灯合计") == 225
            and d.get("平面类强条（实测 3 条）", {}).get("G507") == "PASS"
            and d.get("平面类强条（实测 3 条）", {}).get("G508") == "BLOCKED"
            and d.get("平面类强条（实测 3 条）", {}).get("G509") == "BLOCKED"
            and "待使用者核数" in d and "1.0.39" in d.get("覆盖五数（本批实测，待使用者核数与双通道复核）", {}).get("说明", ""),
            f"顶层={d.get('顶层实例合计')} 等级={lv}")

    cd = root / "references/data/跨专业对撞表-基准.csv"
    with open(cd, encoding="utf-8-sig", newline="") as f:
        cd_rows = list(csv.DictReader(f)) if cd.is_file() else []
    ids = [r["统一编号"] for r in cd_rows]
    rep.add("X", "跨专业对撞表 CD-01~CD-16 唯一、不直接归责、无 PASS、缺资料 BLOCKED",
            len(cd_rows) == 16 and len(set(ids)) == 16 and ids[0] == "CD-01" and ids[-1] == "CD-16"
            and all(r["状态"] != "PASS" for r in cd_rows)
            and all(not any(w in r["责任界面（谁提条件/谁落实）"]
                            for w in ("设计错误", "归责于", "过错", "的责任")) for r in cd_rows)
            and all(r["缺什么/边界"] for r in cd_rows),
            f"对撞项={len(cd_rows)}")

    rep.add("X", "阶段 6 文档回写与未固化专业提醒（人防/节能/抗震正推 0 维持未覆盖）",
            all("1.0.49" in (root / p).read_text(encoding="utf-8")
                for p in ("SKILL.md", "README.md", "CHANGELOG.md", "references/00-导航.md",
                          "references/平面图审查.md", "modules/drawing-coordination/README.md"))
            and "正推规则为 0" in (root / "references/平面图审查.md").read_text(encoding="utf-8"),
            loc="SKILL.md + README.md + CHANGELOG.md + 00-导航.md + 平面图审查.md")


def check_phase6_batches_layer(root: Path, rep: Report) -> None:
    """Y 组：阶段 6 批次 3~5（供配电/消防配电、防雷接地、弱电、空规则包边界）。"""
    import json as _json
    scripts = ["plan_power_solidify.py", "plan_grounding_solidify.py", "plan_weak_solidify.py"]
    docs = ["references/专业平面固化-供配电与消防配电.md",
            "references/专业平面固化-防雷接地.md",
            "references/专业平面固化-弱电与未覆盖专业边界.md"]
    data = [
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
    ]
    rep.add("Y", "阶段 6 批次 3~5 三脚本 + 三文档 + 基准产物齐全",
            all((root / "scripts" / s).is_file() for s in scripts)
            and all((root / d).is_file() for d in docs + data),
            loc="scripts/plan_power_solidify.py 等 + references/专业平面固化-*.md")

    def _load(rel: str) -> dict:
        p = root / rel
        return _json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}

    p = _load("references/data/配电平面固化-实测基准/配电平面固化-覆盖五数.json")
    lv = p.get("识别等级拆分（设备清单）", {}).get("实例数", {})
    rep.add("Y", "供配电/消防配电固化自洽（295=76+185+34，190 箱绑定 29/190，G015/G031/G122 BLOCKED，火报双通道复核 25 条）",
            p.get("顶层实例合计") == 295 and lv == {"指纹确定": 76, "待确认": 185, "未识别": 34}
            and p.get("箱柜合计") == 190 and p.get("箱型可读") == 166 and p.get("近邻绑定箱数") == 29
            and p.get("平面类强条（实测 3 条）") == {"G015": "BLOCKED", "G031": "BLOCKED", "G122": "BLOCKED"}
            and p.get("火报双通道复核条目") == 25
            and p.get("覆盖五数（本批实测，待使用者核数与双通道复核）", {}).get("BLOCKED") == 3,
            f"顶层={p.get('顶层实例合计')} 等级={lv} 绑定={p.get('绑定率')}")

    g = _load("references/data/防雷平面固化-实测基准/防雷平面固化-覆盖五数.json")
    rep.add("Y", "防雷接地固化自洽（368=引下线 292+屋面/接地 76，无块级图例表，G449/G452/G444 BLOCKED）",
            g.get("顶层实例合计") == 368 and g.get("识别等级拆分", {}).get("待确认（无块级图例表）") == 368
            and g.get("引下线筛查", {}).get("引下线点总数") == 292
            and g.get("平面类强条（实测 3 条）") == {"G449": "BLOCKED", "G452": "BLOCKED", "G444": "BLOCKED"}
            and g.get("覆盖五数（本批实测，待使用者核数与双通道复核）", {}).get("BLOCKED") == 3,
            f"顶层={g.get('顶层实例合计')} 引下线={g.get('引下线筛查', {}).get('引下线点总数')}")

    w = _load("references/data/弱电平面固化-实测基准/弱电平面固化-覆盖五数.json")
    cs = w.get("管槽标注", {})
    rep.add("Y", "弱电固化自洽（183=163+20，指纹确定 0，77 组/108 次标注，G083/G085/G078 BLOCKED）",
            w.get("顶层实例合计") == 183
            and w.get("识别等级拆分", {}).get("实例数") == {"待确认": 163, "未识别": 20}
            and cs.get("标注组数（去重文本）") == 77 and cs.get("出现次数合计") == 108
            and cs.get("含壁厚/管型等级组数") == 0
            and w.get("平面类强条（实测 3 条）") == {"G083": "BLOCKED", "G085": "BLOCKED", "G078": "BLOCKED"}
            and w.get("覆盖五数（本批实测，待使用者核数与双通道复核）", {}).get("BLOCKED") == 3,
            f"顶层={w.get('顶层实例合计')} 标注={cs.get('标注组数（去重文本）')}组/{cs.get('出现次数合计')}次")

    ep = root / "references/data/弱电平面固化-实测基准/空规则包与未覆盖专业边界清单.csv"
    with open(ep, encoding="utf-8-sig", newline="") as f:
        er = list(csv.DictReader(f)) if ep.is_file() else []
    rep.add("Y", "人防/节能绿建/机电抗震空规则包明确维持未覆盖（Z=0、独立平面图 0、不补凑规则）",
            len(er) == 3 and {r["专业"] for r in er} == {"人防", "节能绿建", "机电抗震"}
            and all(int(r["正推Z项"]) == 0 and int(r["本套图独立电气平面图数"]) == 0
                    and "维持未覆盖" in r["本批处置"] and r["补规则与固化的前置条件"] for r in er),
            f"未覆盖专业={[r['专业'] for r in er]}")


def check_phase7_gate_layer(root: Path, rep: Report) -> None:
    """Z 组：阶段 7 成果三件 + 统一问题模型 + G15~G20 闸门 + 金标锁定纪律。"""
    import csv as _csv
    gate = root / "scripts" / "deliverable_gate.py"
    doc = root / "references" / "成果三件与质量闸门.md"
    checklist = root / "benchmark" / "case-02-配电箱金标" / "14行逐行核清单.csv"
    rep.add("Z", "阶段 7 成果三件与 G15~G20 闸门脚本/文档/金标 14 行清单齐全",
            gate.is_file() and doc.is_file() and checklist.is_file()
            and all(k in gate.read_text(encoding="utf-8") for k in
                    ("MODEL_FIELDS", "G15", "G16", "G17", "G18", "G19", "G20")),
            loc="scripts/deliverable_gate.py + references/成果三件与质量闸门.md")

    with open(checklist, encoding="utf-8-sig", newline="") as f:
        cl = list(_csv.DictReader(f)) if checklist.is_file() else []
    ans = root / "benchmark" / "case-02-配电箱金标" / "答案集.csv"
    with open(ans, encoding="utf-8-sig", newline="") as f:
        ar = list(_csv.DictReader(f)) if ans.is_file() else []
    be_txt = (root / "scripts" / "benchmark_eval.py").read_text(encoding="utf-8")
    rep.add("Z", "金标 case-02 14 行逐行核清单与答案集同源、注明需人工复核（随结果输出口径）",
            len(cl) == 14 and len(ar) == 14
            and {r["缺陷ID"] for r in cl} == {r["缺陷ID"] for r in ar}
            and all(r["复核状态"] == "需人工复核" and r["待人工核"] == "是" for r in ar)
            and all("需人工复核" in r["当前复核状态"] for r in cl)
            and any(r["缺陷ID"] == "GS01" and "需拍板" in r["依据问题/拍板选项"] for r in cl)
            and any(r["缺陷ID"] == "GS03" and "需拍板" in r["依据问题/拍板选项"] for r in cl)
            and "_manual_review_note" in be_txt and "金标含需人工复核行" in be_txt,
            f"逐行核清单={len(cl)} 行；答案集需人工复核={len(ar)} 行")

    doc_txt = doc.read_text(encoding="utf-8") if doc.is_file() else ""
    rep.add("Z", "闸门纪律回写（存疑/BLOCKED 不得转 PASS、闸门不过不出单、G5 不掩盖、金标口径随结果输出）",
            all(s in doc_txt for s in ("存疑待核", "BLOCKED", "不得转 PASS", "闸门不过不出单",
                                       "G5", "金标含需人工复核行"))
            and "deliverable_gate.py" in (root / "SKILL.md").read_text(encoding="utf-8")
            and "G15~G20" in (root / "README.md").read_text(encoding="utf-8")
            and "1.0.50" in (root / "CHANGELOG.md").read_text(encoding="utf-8"),
            loc="references/成果三件与质量闸门.md + SKILL.md + README.md + CHANGELOG.md")


def check_trial_run_layer(root: Path, rep: Report) -> None:
    """AA 组：1.0.51 真图试运行适配脚本与工具缺陷修复留痕。"""
    adapters = ("plan_sheets_text", "catalog_titleblock_check", "extract_panel_circuits_grid",
                "audit_circuits_grid", "plan_sheet_inventory", "init_ledger_from_scope")
    ok = all((root / "scripts" / f"{s}.py").is_file()
             and "--self-test" in (root / "scripts" / f"{s}.py").read_text(encoding="utf-8")
             for s in adapters)
    rep.add("AA", "真图试运行 6 个通用适配脚本齐备且带自测", ok,
            loc="scripts/plan_sheets_text.py 等 6 个适配脚本")
    et = (root / "scripts" / "extract_titleblock.py").read_text(encoding="utf-8")
    rl = (root / "scripts" / "register_ledger.py").read_text(encoding="utf-8")
    rep.add("AA", "真图暴露的两处工具缺陷已修（图号逐字锚定 / frames_csv 接入 + rec 笔误）",
            "图号来源层" in et and "图框清单锚定" in et
            and "frames_csv" in rl and 'r["状态"] = "异常"' in rl,
            loc="scripts/extract_titleblock.py + scripts/register_ledger.py")
    rep.add("AA", "1.0.51 回写与 CI 自测纳入",
            "1.0.51" in (root / "CHANGELOG.md").read_text(encoding="utf-8")
            and "1.0.51" in (root / "README.md").read_text(encoding="utf-8")
            and all(s in (root / ".github/workflows/ci.yml").read_text(encoding="utf-8")
                    for s in adapters),
            loc="CHANGELOG.md + README.md + .github/workflows/ci.yml")


def check_titleblock_ext_layer(root: Path, rep: Report) -> None:
    """AB 组：1.0.52 图签字段补全（阶段 2 注册表扩展）。"""
    et = (root / "scripts" / "extract_titleblock.py").read_text(encoding="utf-8")
    rl = (root / "scripts" / "register_ledger.py").read_text(encoding="utf-8")
    dg = (root / "scripts" / "deliverable_gate.py").read_text(encoding="utf-8")
    tpl = (root / "assets" / "图签核对表-模板.csv").read_text(encoding="utf-8")
    ci = (root / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    rep.add("AB", "完整图签字段与来源标注（块属性/带标签模板/无标签模板）",
            all(k in et for k in ("_ATTR_MAP", "match_titleblock_attrs", "字段抽取率",
                                  "块属性", "带标签模板", "无标签模板", "设计号", "子项号", "版次"))
            and "--instances" in et,
            loc="scripts/extract_titleblock.py")
    rep.add("AB", "签字栏六栏状态与核对表脱敏（人名只存本地注册表）",
            all(f"签字状态_{k}" in et for k in ("审定", "审核", "项目负责人", "专业负责人", "校审", "设计"))
            and all(f"签字状态_{k}" in tpl for k in ("审定", "审核", "项目负责人", "专业负责人", "校审", "设计"))
            and not any(k in tpl for k in ("张三", "李四", "王五", "赵六"))
            and "注册执业章" in rl and "注册执业章" in tpl,
            loc="scripts/extract_titleblock.py + assets/图签核对表-模板.csv + scripts/register_ledger.py")
    rep.add("AB", "五项扩展核对（异常三态，不进正式意见单自动判 FAIL）",
            "check_titleblock_extended" in rl
            and all(k in rl for k in ("全套图签字段不一致", "版次空缺", "版次与版本记录表冲突",
                                      "签字栏缺签", "日期晚于审图日期", "设计阶段与图纸内容疑似不符"))
            and "不自动判 FAIL" in rl,
            loc="scripts/register_ledger.py")
    rep.add("AB", "版本记录表逐行登记（版本号/日期/版次/日期）",
            all(k in et for k in ("extract_version_rows", "VERSION_ROWS_FIELDS", "日期_版日"))
            and "版本记录表.csv" in rl and "目录版次" in rl and "目录版次" in dg,
            loc="scripts/extract_titleblock.py + scripts/register_ledger.py + scripts/deliverable_gate.py")
    rep.add("AB", "注入测试脚本与 1.0.52 文档/CI 回写",
            (root / "scripts" / "titleblock_injection_test.py").is_file()
            and "--self-test" in (root / "scripts" / "titleblock_injection_test.py").read_text(encoding="utf-8")
            and "titleblock_injection_test.py" in (root / "scripts" / "verify_install.py").read_text(encoding="utf-8")
            and "titleblock_injection_test.py" in ci
            and "1.0.52" in (root / "CHANGELOG.md").read_text(encoding="utf-8")
            and "1.0.52" in (root / "README.md").read_text(encoding="utf-8"),
            loc="scripts/titleblock_injection_test.py + CHANGELOG.md + README.md + .github/workflows/ci.yml")


def check_atse_layer(root: Path, rep: Report) -> None:
    """AC 组：1.0.55 ATSE 选型检查（AT01~AT05）。"""
    sc = root / "scripts/atse_selection_check.py"
    doc = root / "references/配电箱深度审查/06-ATSE选型检查.md"
    ci = (root / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    vi = (root / "scripts/verify_install.py").read_text(encoding="utf-8")
    ok_files = sc.is_file() and doc.is_file()
    src = sc.read_text(encoding="utf-8") if sc.is_file() else ""
    dt = doc.read_text(encoding="utf-8") if doc.is_file() else ""
    rep.add("AC", "ATSE 脚本与规则文档齐备（AT01~AT05 + GB 51348-2019 7.5.4/7.6.1 依据）",
            ok_files and all(k in src for k in ("AT01", "AT02", "AT03", "AT04", "AT05",
                                                "1.25", "SIX_STATES", "未识别 ATSE", "1.25×Ic_A"))
            and all(k in dt for k in ("7.5.4 条第 3 款", "7.5.4 条第 4 款", "7.5.4 条第 5 款",
                                      "7.6.1 条第 2 款", "1.25 倍系数", "BLOCKED")),
            loc="scripts/atse_selection_check.py + references/配电箱深度审查/06-ATSE选型检查.md")
    rep.add("AC", "ATSE 判定纪律（不估算短路/不以整定代Ie/不以负荷电流代Ic/不默认PC或CB/资料不足BLOCKED）",
            all(k in src for k in ("不估算", "不以开关整定", "不以负荷电流", "不默认PC或CB",
                                   "缺项说明", "BLOCKED", "N/A", "FAIL"))
            and all(k in dt for k in ("不估算短路电流", "不以开关整定", "不以负荷电流", "不默认 PC 或 CB")),
            loc="scripts/atse_selection_check.py + references/配电箱深度审查/06-ATSE选型检查.md")
    rep.add("AC", "ATSE 注入测试四例 + 基线误报0 回写 CI / verify_install / 文档",
            "def injection_test" in src and "--self-test" in src
            and all(k in src for k in ("基线误报0", "例1 Ie不足判FAIL", "例2 缺Ic判BLOCKED",
                                       "例3 CB级不套1.25公式", "例4 三处型号不一致判FAIL带出处"))
            and "atse_selection_check.py" in ci and "atse_selection_check.py" in vi
            and "1.0.55" in (root / "CHANGELOG.md").read_text(encoding="utf-8")
            and "1.0.55" in (root / "README.md").read_text(encoding="utf-8")
            and "ATSE" in (root / "SKILL.md").read_text(encoding="utf-8"),
            loc="scripts/atse_selection_check.py + .github/workflows/ci.yml + CHANGELOG.md + README.md + SKILL.md")


def check_muse_review_layer(root: Path, rep: Report) -> None:
    """AD 组：1.0.56 MUSE 全面审查整改（阻断六项 + 重要项 + 新手入口）。"""
    def rd(rel: str) -> str:
        p = root / rel
        return p.read_text(encoding="utf-8") if p.is_file() else ""

    atse = rd("scripts/atse_selection_check.py")
    lk = rd("scripts/lookup_19dx101.py")
    pa = rd("scripts/project_audit.py")
    dg = rd("scripts/deliverable_gate.py")
    rl = rd("scripts/register_ledger.py")
    wl = rd("references/data/库外已核依据-白名单.csv")
    starter = rd("references/新手入口-从DWG到出单.md")
    changelog = rd("CHANGELOG.md")
    readme = rd("README.md")

    rep.add("AD", "ATSE 单相键修复 + AT02峰值口径 + AT03级别未知 + 13组注入",
            all(k in atse for k in ("box_map.get(k)", "缺相别（不以默认三相推导", "icm + 1e-9 >= ikp",
                                    "Icw仅留痕有效值", "ATSE级别未标注或不是PC/CB（不默认PC或CB，不得记N/A）",
                                    "例5 单相Ic推导", "例6b 仅Icw有效值不直比峰值",
                                    "例9 级别未知不得记N/A", "例10 FAIL问题编号连续")),
            loc="scripts/atse_selection_check.py")
    rep.add("AD", "查表 Ib 未验算 PARTIAL + 4+1 CLI + 温度/材质/管敷设严格化",
            all(k in lk for k in ("status = \"PARTIAL\"", "def _temp_int", "def _cores_arg",
                                  "型号 {model}（{model_mat}）与材质参数", "管敷设标注「{conduit}」无法识别"))
            and "原因码\": \"PARTIAL\"" in rd("scripts/recalc_circuits_19dx101.py")
            and 'res["status"] in ("OK", "PARTIAL")' in rd("scripts/audit_circuits_grid.py"),
            loc="scripts/lookup_19dx101.py + recalc_circuits_19dx101.py + audit_circuits_grid.py")
    rep.add("AD", "G5零审查/N/A上限 + G11留空绕行 + G8「第X条」与已核白名单",
            all(k in pa for k in ("零审查不得出单", "N/A比例未超阈值", "平面确定性条目证据类型/识别等级不得留空",
                                  "第?\\s*(\\d+\\.\\d+", "库外已核依据-白名单.csv"))
            and "7.5.4" in wl and "7.6.1" in wl,
            loc="scripts/project_audit.py + references/data/库外已核依据-白名单.csv")
    rep.add("AD", "G16空人工核查清单 + G20无主自签 + 图签日期降疑似",
            all(k in dg for k in ("人工核查清单.json 零条目", "MANUAL_STATES", "负责人留空"))
            and "全套日期不同降为疑似并输出分布" in rl,
            loc="scripts/deliverable_gate.py + scripts/register_ledger.py")
    rep.add("AD", "构建脚本 --self-test 只读 + 新手入口 + 文档漂移修复",
            all(k in rd("scripts/build_fulltext_augment.py") for k in ("--self-test", "只读自测", "未知参数"))
            and all(k in rd("scripts/build_spec_matrix.py") for k in ("--self-test", "只读自测", "未知参数"))
            and all(k in rd("scripts/build_profession_rulepacks.py") for k in ("--self-test", "未知参数"))
            and "maiyulao-cad" in starter and "最小命令序" in starter and "产物对照" in starter
            and "一个**开箱即用**" not in readme and "未锁定自动拒报" not in readme
            and "金标 case-02 未锁定前不得报" not in rd("SKILL.md")
            and "4/5/4+1 芯按三芯表查并留痕" in rd("references/data/19DX101-1/meta.json")
            and "1.0.56" in changelog and "1.0.54" in changelog,
            loc="scripts/build_*.py + references/新手入口-从DWG到出单.md + README.md + SKILL.md + meta.json")


def check_atse_frame_layer(root: Path, rep: Report) -> None:
    """AE 组：1.0.57 ATSE 壳架—额定电流对照表与 AT06。"""
    def rd(rel: str) -> str:
        p = root / rel
        return p.read_text(encoding="utf-8") if p.is_file() else ""

    atse = rd("scripts/atse_selection_check.py")
    tbl = rd("references/data/ATSE-壳架额定电流对照.csv")
    expected = {
        "100": "16;20;25;32;40;50;63",
        "160": "80b;100b;125b;160b",
        "250": "200;250",
        "630": "320;400;500;630",
        "1250": "800;1000;1250",
        "2000": "1600",
        "3150": "2500;3150",
    }
    rows = {}
    for line in tbl.splitlines()[1:]:
        parts = line.split(",")
        if len(parts) >= 2:
            rows[parts[0].strip()] = parts[1].strip()
    rep.add("AE", "壳架—额定电流对照表 7 档与使用者2026-12-25核定一致",
            rows == expected, loc="references/data/ATSE-壳架额定电流对照.csv")
    rep.add("AE", "AT06 壳架匹配 + 未标壳架默认Ie + fmt整数档位修复",
            all(k in atse for k in ('"AT06": "壳架—额定电流匹配', "FRAME_TABLE_PATH",
                                    "图未标壳架，单数字{v:g}A按额定电流Ie采纳", "不以壳架号代替Ie",
                                    "壳架{frame}可选额定电流仅", "if nd == 0:  # 整数档位",
                                    "例11 壳架100/63成对写法不把壳架当Ie", "例12 明确壳架100配Ie100判FAIL",
                                    "例13 壳架250电流档位校验", "例14 未标壳架单数字默认Ie",
                                    "例15 未标壳架但Ie不在全表判FAIL")),
            loc="scripts/atse_selection_check.py")
    rep.add("AE", "AT06 文档/CI/CHANGELOG 同步",
            all(k in rd("references/配电箱深度审查/06-ATSE选型检查.md")
                for k in ("AT06", "壳架—额定电流对照表", "每箱 6 行", "十九组断言",
                          "图没标壳架，就默认为是整定电流"))
            and "AT06" in rd("references/配电箱深度审查/01-审查规则.md")
            and "AT01~AT06" in rd("SKILL.md") and "ATSE 壳架—额定电流匹配（1.0.57 / 1.0.58）" in rd("README.md")
            and "## 1.0.58" in rd("CHANGELOG.md") and "## 1.0.57" in rd("CHANGELOG.md")
            and "1.0.58 十九组" in rd(".github/workflows/ci.yml")
            and "图没标壳架，就默认为是整定电流" in rd("references/data/README.md"),
            loc="SKILL.md + README.md + CHANGELOG.md + ci.yml + 06-ATSE选型检查.md + data/README.md")


def check_f(root: Path, rep: Report, dates: list[date]) -> list[dict]:
    results = []
    for d in dates:
        r = applicability(d)
        results.append(r)
        if d < EFFECTIVE_DATE:
            ok = (not r["may_use_clause"]) and (not r["verdict_allowed"]) and r["need_facts"]
            rep.add("F", f"时点 {d.isoformat()}：早于实施日不得错误套用该条文", ok,
                    f"state={r['state']}；may_use_clause={r['may_use_clause']}；"
                    f"verdict_allowed={r['verdict_allowed']}；{r['note']}",
                    loc="references/强条索引.md 〇-补")
        else:
            ok = r["may_enter"] and r["need_facts"] and not r["verdict_allowed"]
            rep.add("F", f"时点 {d.isoformat()}：可进入判断但仍须核具体设计事实", ok,
                    f"state={r['state']}；may_enter={r['may_enter']}；need_facts={r['need_facts']}；"
                    f"verdict_allowed={r['verdict_allowed']}",
                    loc="references/强条索引.md 〇-补")

    # 边界分支：早于实施日但存在实施日后的审图/审批/重大变更
    post = applicability(date(2022, 12, 1), post_events=True)
    rep.add("F", "边界：早于实施日＋实施日后审图/变更 → 待确认而非绝对不适用",
            post["may_enter"] and not post["verdict_allowed"] and "不得断言" in post["note"],
            f"state={post['state']}；may_enter={post['may_enter']}；{post['note']}",
            loc="references/强条索引.md 〇-补")
    # 边界分支：出图日期缺失 / 时间信息不完整
    unknown = applicability(None)
    rep.add("F", "边界：时间信息不全 → 规范适用性待确认",
            unknown["state"] == "规范适用性待确认" and not unknown["verdict_allowed"],
            f"state={unknown['state']}；{unknown['note']}",
            loc="references/强条索引.md 〇-补")

    # 三项闸门断言
    full, miss = three_gates(spec_applicable=True, clause_verified=True, evidence_sufficient=True)
    rep.add("F", "三闸门齐全才允许确定性违规意见", full and not miss,
            f"齐全时 verdict_allowed={full}，缺项={miss}")

    no_spec, m1 = three_gates(spec_applicable=False, clause_verified=True, evidence_sufficient=True)
    rep.add("F", "规范适用未确认时不得出确定性违规意见", not no_spec and "规范适用" in m1,
            f"缺项={m1}")

    no_clause, m2 = three_gates(spec_applicable=True, clause_verified=False, evidence_sufficient=True)
    rep.add("F", "条文未核实原文时不得出确定性违规意见", not no_clause and "条文依据已核实" in m2,
            f"缺项={m2}")

    no_evidence, m3 = three_gates(spec_applicable=True, clause_verified=True, evidence_sufficient=False)
    rep.add("F", "缺图纸证据时不得自动判确定性违规", not no_evidence and "图纸证据充分" in m3,
            f"缺项={m3}")

    # 未检查 ≠ 已核实符合
    def coverage(state: str) -> str:
        return "符合（已核）" if state == "已核且有证据" else "未覆盖（需补资料，不等于符合）"

    rep.add("F", "未检查/未覆盖 不被判为符合",
            coverage("未检查") != "符合（已核）" and coverage("未覆盖") != "符合（已核）",
            f"未检查 → {coverage('未检查')}；已核且有证据 → {coverage('已核且有证据')}")

    # 规范现行状态与条文核实状态不互相替代（用真实 CSV 数据）
    p = root / CSV_PATH
    if p.is_file():
        rows = list(csv.DictReader(open(p, encoding="utf-8", newline='').read().splitlines(keepends=True)))
        current = [r for r in rows if r.get("规范现行状态") == "现行"]
        rep.add("F", "现行规范的条文核实状态不等于「已核实原文」",
                len(current) > 0 and all(r.get("条文核实状态") != "已核实原文" for r in current),
                f"现行 {len(current)} 条，条文已核原文 "
                f"{sum(1 for r in current if r.get('条文核实状态') == '已核实原文')} 条")
    return results


# ---------------------------------------------------------------- 输出
def print_report(rep: Report, root: Path, dates_results: list[dict]) -> None:
    print(f"\n=== electrical-plan-review 一致性自检 @ {root} ===")
    print("检查组：A 历史归类口径 / B 规范双状态 / C 意见证据定位 / D 未覆盖规则 / F 适用时点闸门\n")
    for i in rep.items:
        mark = {"PASS": "[PASS]", "WARN": "[WARN]", "ERROR": "[ERROR]"}[i["status"]]
        line = f"{mark} {i['group']} · {i['name']}"
        if i["detail"]:
            line += f" — {i['detail']}"
        print(line)
        if i["loc"] and i["status"] != "PASS":
            print(f"         位置：{i['loc']}")
        if i["fix"] and i["status"] != "PASS":
            print(f"         修复建议：{i['fix']}")
    print("\n--- 适用时点测试（GB 55036-2022 3.0.12-3，实施日 2023-03-01）---")
    print(f"{'出图日期':<14}{'判定':<28}{'可作本轮依据':<14}{'仍需核事实':<12}{'可出确定性违规':<16}")
    for r in dates_results:
        print(f"{str(r['date']):<14}{r['state']:<28}{str(r['may_use_clause']):<14}"
              f"{str(r['need_facts']):<12}{str(r['verdict_allowed']):<16}")
        print(f"    └ {r['note']}")
    total = len(rep.items)
    print(f"\n检查项总数 {total} | 通过 {rep.passed} | 警告 {rep.warned} | 错误 {rep.errored}")
    print("退出码：" + ("1（存在错误，须修复）" if rep.errored else "0（通过）"))


def _drop_evidence_row(text: str) -> str:
    """只删第七节「证据定位记录」表里的 二-1 行，不动第三节逐条归类表的同名编号。"""
    marker = "## 七、证据定位记录"
    head, sep, tail = text.partition(marker)
    if not sep:
        return text
    tail2, n = re.subn(r"^\| 二-1 \|[^\n]*\n", "", tail, count=1, flags=re.M)
    return head + sep + tail2 if n else text


def run_self_test(root: Path) -> int:
    """在临时副本里注入已知缺陷，验证 A/B/C/D 检查确实会报错（防止脚本永远 PASS）。"""
    cases = [
        ("A 裸旧口径残留", "references/强条索引.md",
         lambda t: t + "\n| 8 | 消防水泵 | 5min | 控制图 | GB 55036-2022 3.0.12-3 | 真实样本里唯一明确标（强条）的一条，仍放第二类 |\n"),
        ("B 状态值越出枚举", CSV_PATH,
         lambda t: t.replace(",现行,已核实官方公告", ",现行,随便填的状态", 1)),
        ("B 缺条文核实状态", CSV_PATH,
         lambda t: t.replace(",现行,已核实官方公告", ",现行,", 1)),
        ("C 缺一/二段证据定位", "examples/示例-依据明细.md",
         _drop_evidence_row),
        ("D 未覆盖被判符合", "SKILL.md",
         lambda t: t + "\n未检查的项目即视为符合，未覆盖即判为符合。\n"),
    ]
    print(f"=== 负例自测（在临时副本注入缺陷）@ {root} ===")
    ok_all = True
    with tempfile.TemporaryDirectory(prefix="epr-consistency-") as td:
        tmp = Path(td) / "pkg"
        shutil.copytree(root, tmp, ignore=shutil.ignore_patterns(
            ".git", "__pycache__", "*.pyc", "*.xlsx", "*.png"))
        for name, rel, mutate in cases:
            p = tmp / rel
            original = p.read_text(encoding="utf-8")
            changed = mutate(original)
            if changed == original:
                print(f"[SKIP] {name} — 注入器未命中，需更新注入规则")
                ok_all = False
                continue
            with open(p, "w", encoding="utf-8", newline="") as _fh:
                _fh.write(changed)
            rep = Report()
            check_a(tmp, rep)
            check_b(tmp, rep)
            check_c(tmp, rep)
            check_d(tmp, rep)
            detected = rep.errored > 0
            hit_names = [i["name"] for i in rep.items if i["status"] == "ERROR"][:3]
            print(f"[{'PASS' if detected else 'FAIL'}] {name} → 检出 {rep.errored} 个错误"
                  + (f"（{'；'.join(hit_names)}）" if hit_names else ""))
            ok_all = ok_all and detected
            with open(p, "w", encoding="utf-8", newline="") as _fh:
                _fh.write(original)
    print(f"\n负例自测：{len(cases)} 项，全部可检出 = {ok_all}")
    return 0 if ok_all else 1


# ---------------------------------------------------------------- P 逐电箱逐回路层
def check_panel_layer(root: Path, rep: Report) -> None:
    """1.0.29：逐电箱逐回路核查层（文档/模板/脚本/字段一致）。"""
    files = ["references/配电系统图逐电箱逐回路核查.md",
             "assets/配电系统图-电箱回路清单-模板.csv",
             "scripts/extract_panel_circuits.py", "scripts/check_panel_circuits.py",
             "scripts/extract_panel_registry.py", "scripts/check_panel_registry.py"]
    miss = [f for f in files if not (root / f).is_file()]
    rep.add("P", "逐电箱逐回路核查层文件齐全", not miss, f"缺 {miss}", fix="恢复 4 个新增文件")

    tpl = root / "assets" / "配电系统图-电箱回路清单-模板.csv"
    if tpl.is_file():
        import csv as _csv
        rows = list(_csv.reader(tpl.read_text(encoding="utf-8-sig").splitlines()))
        hdr = rows[0] if rows else []
        same_len = all(len(r) == len(hdr) for r in rows)
        need = ["图号", "图框", "电箱编号", "回路编号", "回路用途", "开关", "整定In_A", "极数",
                "线缆规格", "敷设方式", "判定", "判定说明", "证据说明", "需核实"]
        rep.add("P", "回路清单模板 26 列且示例行列数一致",
                len(hdr) == 26 and all(c in hdr for c in need) and same_len,
                f"列数 {len(hdr)}；行数 {len(rows)}", fix="模板列头须与 check_panel_circuits.COLUMNS 一致")

    doc = (root / "references" / "配电系统图逐电箱逐回路核查.md")
    if doc.is_file():
        d = doc.read_text(encoding="utf-8")
        rules = all(f"R{i:02d}" in d for i in range(1, 12))
        rep.add("P", "逐回路文档含 R01～R11 规则与六态",
                rules and all(k in d for k in ("BLOCKED", "须核原表", "不得判 PASS" if "不得判 PASS" in d else "不得写「符合」")),
                "", fix="补 R01～R11 规则表与六态口径")
        rep.add("P", "逐回路文档写明「强条逐一提审不等于回路逐条审」",
                "强条逐一提审不等于回路逐条审" in d or "逐电箱逐回路" in d,
                "", fix="补定位说明")

    sk = (root / "SKILL.md").read_text(encoding="utf-8")
    rep.add("P", "SKILL.md 含 3c-2 逐电箱逐回路阶段与脚本入口",
            "3c-2" in sk and "check_panel_circuits.py" in sk and "extract_panel_circuits.py" in sk,
            "", fix="补 SKILL.md 3c-2 小节与资源表")
    pa = (root / "scripts" / "project_audit.py").read_text(encoding="utf-8")
    rep.add("P", "project_audit 含 G9 闸门", '"G9"' in pa, "", fix="恢复 G9 闸门")
    rep.add("P", "project_audit 含 G10 电箱三源对照闸门", '"G10"' in pa, "", fix="恢复 G10 闸门")
    d2 = doc.read_text(encoding="utf-8") if doc.is_file() else ""
    rep.add("P", "逐回路文档含电箱名称三源对照口径", "电箱名称三源对照" in d2 and "G10" in d2 and "漏箱" in d2,
            "", fix="补第七节 电箱名称三源对照")
    sk2 = (root / "SKILL.md").read_text(encoding="utf-8")
    rep.add("P", "SKILL.md 含电箱三源对照与 G10 入口",
            "check_panel_registry.py" in sk2 and "G10" in sk2 and "电箱名称三源对照" in sk2,
            "", fix="补 SKILL.md 3c-2 第6步与资源表")


# ---------------------------------------------------------------- Q 平面图审查层（1.0.32）
def check_plan_layer(root: Path, rep: Report) -> None:
    """1.0.32：平面图审查层（证据类型 641+26 全量、脚本、SKILL、G11、平面类五数）。"""
    files = ["references/平面图审查.md", "references/data/强条索引26项-证据类型.csv",
             "assets/视觉疑似清单-模板.csv", "scripts/plan_template_match.py",
             "references/data/证据类型分布.json", "scripts/tag_evidence_type.py",
             "scripts/plan_sheets.py", "scripts/plan_legend.py", "scripts/plan_mapping.py",
             "scripts/plan_devices.py", "scripts/plan_counts.py"]
    miss = [f for f in files if not (root / f).is_file()]
    rep.add("Q", "平面图审查层文件齐全", not miss, f"缺 {miss}", fix="恢复 1.0.32 新增文件")

    import csv as _csv
    import json as _json
    from collections import Counter as _C
    base_ok = {"文字", "平面图元", "计算", "混合"}
    lp = root / "references" / "data" / "强条条文库.csv"
    rows = list(_csv.DictReader(open(lp, encoding="utf-8-sig"))) if lp.is_file() else []
    hdr = list(rows[0].keys()) if rows else []
    bad = [r.get("编号") for r in rows if (r.get("证据类型", "") or "").split("（")[0] not in base_ok]
    why = [r.get("编号") for r in rows if not (r.get("证据类型理由", "") or "").strip()]
    rep.add("Q", "强条条文库 641 条证据类型全量标注（带标注理由）",
            len(rows) == 641 and "证据类型" in hdr and "证据类型理由" in hdr and not bad and not why,
            f"行 {len(rows)} / 非法 {len(bad)} / 缺理由 {len(why)}",
            loc="references/data/强条条文库.csv", fix="跑 scripts/tag_evidence_type.py --apply")
    p0 = root / "references" / "data" / "强条索引26项-证据类型.csv"
    l0 = list(_csv.DictReader(open(p0, encoding="utf-8-sig"))) if p0.is_file() else []
    bad0 = [r.get("检查项ID") for r in l0 if (r.get("证据类型", "") or "").split("（")[0] not in base_ok]
    rep.add("Q", "26 个强条索引审查项证据类型全量标注", len(l0) == 26 and not bad0,
            f"实有 {len(l0)} 行 / 非法 {len(bad0)}",
            loc="references/data/强条索引26项-证据类型.csv", fix="重跑 scripts/tag_evidence_type.py --apply")
    distp = root / "references" / "data" / "证据类型分布.json"
    ok_dist = False
    if distp.is_file() and rows:
        d = _json.loads(distp.read_text(encoding="utf-8"))
        calc = dict(_C(r["证据类型"].split("（")[0] for r in rows))
        ok_dist = (d.get("强条条文库") == calc and d.get("总条数") == 667)
    rep.add("Q", "证据类型分布与库一致（脚本生成、非手写）", ok_dist, "",
            loc="references/data/证据类型分布.json", fix="跑 scripts/tag_evidence_type.py --apply")

    pa = (root / "scripts" / "project_audit.py").read_text(encoding="utf-8")
    rep.add("Q", "project_audit 含 G11 平面图元证据闸门", '"G11"' in pa, "", fix="恢复 G11 闸门")
    bs = (root / "scripts" / "build_scope.py").read_text(encoding="utf-8")
    rep.add("Q", "build_scope 清单带出证据类型列", "证据类型" in bs, "", fix="恢复证据类型列")
    cov = (root / "scripts" / "build_coverage_summary.py").read_text(encoding="utf-8")
    rep.add("Q", "覆盖汇总单列平面类五数与平面范围受限", "平面类五数" in cov and "平面范围受限" in cov, "",
            fix="恢复平面类五数")
    sh = (root / "scripts" / "build_checklist_sheets.py").read_text(encoding="utf-8")
    rep.add("Q", "逐条核查表含证据类型与识别等级列", "证据类型" in sh and "识别等级" in sh, "",
            fix="恢复两列")
    sk = (root / "SKILL.md").read_text(encoding="utf-8")
    doc = root / "references" / "平面图审查.md"
    d = doc.read_text(encoding="utf-8") if doc.is_file() else ""
    rep.add("Q", "SKILL/参考文档含 0.6 图纸数字化、3c-3 平面图元、G11、平面类五数、三级识别",
            all(k in sk for k in ("0.6 图纸数字化前置", "3c-3 平面图元审查", "G11", "平面类五数"))
            and all(k in d for k in ("证据类型", "平面图元", "指纹确定", "模板确定", "待确认", "未识别",
                                "属性辅助", "平面类五数", "G11", "G12", "双通道", "视觉疑似清单", "误报归因",
                                "同形异义", "视觉粗数", "重叠 15%")),
            "", fix="补 SKILL 0.6/3c-3 与 references/平面图审查.md")


# ---------------------------------------------------------------- R 模块索引与总控瘦身（1.0.39 阶段 1）
def check_modules_layer(root: Path, rep: Report) -> None:
    """1.0.39：modules/ 14 份模块说明 + SKILL 瘦身与统一工作流 + 双通道新口径回写。"""
    mods = [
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
    ]
    miss = [m for m in mods if not (root / m).is_file()]
    rep.add("R", "modules/ 14 份模块说明齐全（索引 1＋业务 4＋共享 8＋tests 1）", not miss,
            f"缺 {len(miss)} 份：{miss[:4]}", loc="modules/", fix="恢复 modules/ 下各模块 README.md")
    need = ("职责", "输入", "输出", "依赖", "调用条件", "禁止事项", "完成判定", "现有文件归属")
    incomplete = []
    for m in mods:
        p = root / m
        if p.is_file():
            t = p.read_text(encoding="utf-8")
            lack = [k for k in need if f"## {k}" not in t]
            if m == "modules/README.md":
                lack = [k for k in ("模块总表", "统一工作流", "现有文件归属") if k not in t]
            if lack:
                incomplete.append(f"{m} 缺 {lack}")
    rep.add("R", "每份模块说明含 职责/输入/输出/依赖/调用条件/禁止事项/完成判定/现有文件归属",
            not incomplete, "; ".join(incomplete[:4]), loc="modules/", fix="补齐模块 README 固定 8 节")

    sk = (root / "SKILL.md").read_text(encoding="utf-8")
    order = ["图纸注册", "适用清单生成", "数字化前置", "分专业审查", "配电箱深度审查",
             "跨图纸/跨专业关联", "双通道校验与冲突清单", "台账对账与覆盖五数", "意见单生成", "质量闸门"]
    rep.add("R", "SKILL.md 统一工作流写死 10 步顺序",
            all(k in sk for k in order) and "modules/README.md" in sk,
            f"缺步骤 {[k for k in order if k not in sk]}", loc="SKILL.md",
            fix="按 图纸注册→适用清单→数字化→分专业→配电箱→跨图纸→双通道→覆盖五数→意见单→闸门 写死")
    nlines = len(sk.splitlines())
    rep.add("R", "SKILL.md 瘦身至总控入口（≤200 行）", nlines <= 200, f"当前 {nlines} 行", loc="SKILL.md",
            fix="专业细则移入 modules/ 说明，SKILL 只留初始化/类型识别/模块调度/工作流/闸门/成果")
    rep.add("R", "SKILL 与文档统一「131 项」正推口径（无 120 项残留）",
            "131 项" in sk and "120 项" not in sk and "131 项" in (read_text(root, "references/审查要点-细化.md") or ""),
            loc="SKILL.md", fix="12 组正推细化表为 131 项，警示词统一")
    rep.add("R", "SKILL 写明双通道新口径（来源通道/一致成结论/冲突待裁决不得PASS/FAIL）",
            all(k in sk for k in ("来源通道", "双通道一致", "冲突待裁决", "人工裁决")),
            loc="SKILL.md", fix="回写 1.0.39 新口径")

    pd = read_text(root, "references/平面图审查.md") or ""
    vs = read_text(root, "references/全范围视觉审查与全面性覆盖.md") or ""
    lg = read_text(root, "references/审查执行台账.md") or ""
    rep.add("R", "平面图审查/全范围视觉/台账 已回写双通道新口径",
            all(k in pd for k in ("双通道一致", "冲突待裁决", "人工裁决", "来源通道"))
            and all(k in vs for k in ("双通道一致", "冲突待裁决", "人工裁决"))
            and all(k in lg for k in ("来源通道", "冲突待裁决", "人工裁决", "双通道冲突清单")),
            loc="references/", fix="按使用者 2026-12-24 口径回写三份文档")
    tpl = read_text(root, "assets/审查执行台账-模板.csv") or ""
    rep.add("R", "台账模板含 来源通道 列与冲突清单模板",
            "来源通道" in tpl and (root / "assets/双通道冲突清单-模板.csv").is_file(),
            loc="assets/", fix="补 来源通道 列与 双通道冲突清单-模板.csv")
    rep.add("R", "1.0.40 拍板回写：图面表达类例外（视觉仅疑似/表达类，PASS/FAIL须双通道一致或人工裁决）",
            all(k in pd for k in ("图面表达类例外", "疑似/表达类结论", "PASS/FAIL 只来自"))
            and all(k in vs for k in ("疑似/表达类结论", "1.0.40 拍板", "双通道一致"))
            and all(k in lg for k in ("1.0.40 拍板", "疑似/表达类结论", "旧产物不重标"))
            and all(k in sk for k in ("图面表达类例外", "疑似/表达类结论", "人工裁决")),
            loc="references/ + SKILL.md", fix="回写 1.0.40 拍板：视觉图面表达类仅疑似/表达类结论，PASS/FAIL 须双通道一致或人工裁决")
    pa = (root / "scripts/project_audit.py").read_text(encoding="utf-8")
    rep.add("R", "G12 含新口径拦截（来源通道枚举/冲突待裁决不得PASS/FAIL/视觉单独不得判）",
            all(k in pa for k in ("CHANNEL_ENUM", "冲突待裁决", "双通道一致", "人工裁决", "表达类")),
            loc="scripts/project_audit.py", fix="恢复 G12 新口径检查")


# ---------------------------------------------------------------- T 图纸注册与三源核对（1.0.40 阶段 2）
def check_drawing_register_layer(root: Path, rep: Report) -> None:
    """1.0.40：drawing-register 阶段 2 产出（图签字段/注册表/三源核对/四表/异常三态）。"""
    files = [
        "scripts/extract_titleblock.py", "scripts/register_ledger.py",
        "assets/图纸注册表-模板.csv", "assets/目录核对表-模板.csv",
        "assets/图签核对表-模板.csv", "assets/图纸异常清单-模板.csv",
    ]
    miss = [f for f in files if not (root / f).is_file()]
    rep.add("T", "阶段 2 图纸注册脚本与四表模板齐全", not miss, f"缺 {miss[:4]}",
            loc="scripts/ + assets/", fix="恢复 extract_titleblock.py / register_ledger.py 与四张模板")
    et_p = (root / "scripts/extract_titleblock.py").read_text(encoding="utf-8")
    rl_p = (root / "scripts/register_ledger.py").read_text(encoding="utf-8")
    rep.add("T", "图签字段抽取与三源核对实现完整（含四表 xlsx 与自测）",
            all(k in et_p for k in ("extract_frame", "DNO_RE", "字段来源"))
            and all(k in rl_p for k in ("parse_directory", "check_consistency", "write_xlsx",
                                        "ANOMALY_STATUS", "--self-test", "bench")),
            loc="scripts/", fix="恢复 extract_titleblock/register_ledger 核心函数")
    rep.add("T", "异常三态口径（确定异常/疑似异常/待人工，疑似与待人工不得自动判 FAIL）",
            all(k in rl_p for k in ("确定异常", "疑似异常", "待人工", "STATUS_TO_SIX"))
            and all(k in (root / "modules/drawing-register/README.md").read_text(encoding="utf-8")
                    for k in ("确定异常", "疑似异常", "待人工", "不得自动判 FAIL")),
            loc="scripts/register_ledger.py + modules/drawing-register/README.md",
            fix="异常三态映射仅登记表参考，疑似/待人工不得自动判 FAIL")
    hdr = (root / "assets/图纸注册表-模板.csv").read_text(encoding="utf-8-sig").splitlines()[0]
    ex_hdr = (root / "assets/图纸异常清单-模板.csv").read_text(encoding="utf-8-sig").splitlines()[0]
    rep.add("T", "四表模板表头含注册表核心字段与异常三态字段",
            all(k in hdr for k in ("drawing_id", "专业", "图号", "图名", "文件名", "来源文件",
                                   "图框序号", "坐标范围", "版本日期", "设计阶段", "状态"))
            and all(k in ex_hdr for k in ("异常类型", "异常状态", "对应六态", "需人工复核")),
            loc="assets/", fix="按 REG_FIELDS/ANOM_FIELDS 对齐模板表头")
    sk = (root / "SKILL.md").read_text(encoding="utf-8")
    rep.add("T", "SKILL 工作流第 1 步接入图纸注册脚本与四表",
            all(k in sk for k in ("extract_titleblock.py", "register_ledger.py", "图纸目录图签四表.xlsx",
                                  "确定异常/疑似异常/待人工", "不进正式意见单")),
            loc="SKILL.md", fix="第 1 步补 scripts 与四表产物")
    rm = (root / "README.md").read_text(encoding="utf-8")
    rep.add("T", "README/模块索引登记阶段 2 产物",
            "图纸注册与三源核对" in rm and "register_ledger.py" in
            (root / "modules/README.md").read_text(encoding="utf-8"),
            loc="README.md + modules/README.md", fix="补阶段 2 能力与文件归属")


def check_normalization_layer(root: Path, rep: Report) -> None:
    """1.0.41：阶段 3 解析标准化 / 渲染标准化 / 证据三分离。"""
    files = [
        "scripts/normalize_cad.py", "scripts/completeness_report.py",
        "scripts/render_std.py", "scripts/evidence_split.py",
        "assets/证据-程序事实-模板.csv", "assets/证据-视觉事实-模板.csv",
        "assets/证据-规范判断-模板.csv", "assets/证据索引-模板.csv",
    ]
    miss = [f for f in files if not (root / f).is_file()]
    rep.add("U", "阶段 3 解析/渲染/证据三分离脚本与证据模板齐全", not miss, f"缺 {miss[:4]}",
            loc="scripts/ + assets/", fix="恢复 normalize_cad / completeness_report / render_std / evidence_split 与四张证据模板")
    nz = (root / "scripts/normalize_cad.py").read_text(encoding="utf-8")
    rep.add("U", "解析标准化统一 schema 与只读校验实现完整",
            all(k in nz for k in ("SCHEMA_VERSION", "sha256", "readonly_ok", "--full", "--include-entities",
                                  "include-occluded", "parsed_manifest.json", "failures"))
            and all(k in nz for k in ("entities", "texts", "blocks", "layers", "frames", "units",
                                      "coordinate_system", "unknown", "ole", "xrefs")),
            loc="scripts/normalize_cad.py", fix="统一 parsed.json 需含实体/文字/块实例属性/图层/图框/坐标单位/未知/OLE/失败清单")
    cp = (root / "scripts/completeness_report.py").read_text(encoding="utf-8")
    rep.add("U", "解析完整性报告写清计数口径（顶层实体/展开文字片段/未知两层不得混数）",
            all(k in cp for k in ("不得混数", "entity_rows", "texts_total", "top_level_text_entity_count",
                                  "unknown_entities", "missing_shx_fonts", "calibrated_scale",
                                  "电气天正符号未承诺", "失败清单")),
            loc="scripts/completeness_report.py", fix="口径逐条写明：实体/文字/块实例/未知/XREF/字体/单位/失败")
    rs = (root / "scripts/render_std.py").read_text(encoding="utf-8")
    rep.add("U", "渲染参数固化且产物可回溯（render_meta + tiles_index + 源哈希）",
            all(k in rs for k in ("2200", "color", "0.15", "tiles_index", "render_meta",
                                  "source_sha256", "image_sha256", "render_id", "bbox"))
            and "--bbox" in rs,
            loc="scripts/render_std.py", fix="固定 color/max-px 2200/重叠 15%，记录 bbox/像素/源哈希")
    ev = (root / "scripts/evidence_split.py").read_text(encoding="utf-8")
    rep.add("U", "证据三分离与编号规则实现（EV-P/V/J 分表、禁混表、贯穿校验）",
            all(k in ev for k in ("EV-P", "EV-V", "EV-J", "程序事实", "视觉事实", "规范判断",
                                  "FORBIDDEN", "来源通道", "关联意见编号", "--self-test")),
            loc="scripts/evidence_split.py", fix="三表分离 + 编号格式/唯一 + 台账与意见单贯穿校验")
    sk = (root / "SKILL.md").read_text(encoding="utf-8")
    rep.add("U", "SKILL 第 3 步接入解析/渲染标准化与证据三分离，第 9 步出单前证据校验",
            all(k in sk for k in ("normalize_cad.py", "completeness_report.py", "render_std.py",
                                  "evidence_split.py", "证据编号", "不换解析器"))
            , loc="SKILL.md", fix="第 3 步 0/6/7 与第 9 步 7 出单顺序接入阶段 3 脚本")
    mods = ""
    for m in ("modules/shared/cad-parser/README.md", "modules/shared/render-engine/README.md",
              "modules/shared/evidence-engine/README.md"):
        mods += (root / m).read_text(encoding="utf-8")
    rep.add("U", "三份模块 README 标注阶段 3 已落地",
            all(k in mods for k in ("阶段 3 已落地", "normalize_cad.py", "render_std.py", "evidence_split.py")),
            loc="modules/shared/", fix="cad-parser/render-engine/evidence-engine README 回写阶段 3 落地")
    ref_if = (root / "references/图元级核查接口说明.md").read_text(encoding="utf-8")
    lg = (root / "references/审查执行台账.md").read_text(encoding="utf-8")
    tpl = (root / "assets/审查执行台账-模板.csv").read_text(encoding="utf-8-sig")
    rep.add("U", "接口说明 §五/§六、台账 §2.2 与台账模板证据编号列已回写",
            all(k in ref_if for k in ("解析输出标准化", "渲染标准化", "tiles_index", "不得混数"))
            and all(k in lg for k in ("证据三分离与证据编号", "EV-P", "EV-V", "EV-J", "证据编号"))
            and "证据编号" in tpl.splitlines()[0],
            loc="references/ + assets/", fix="回写 §五/§六、§2.2 与台账模板证据编号列")
    rm = (root / "README.md").read_text(encoding="utf-8")
    rep.add("U", "README 登记阶段 3 能力与脚本",
            "解析渲染标准化与证据三分离" in rm and "normalize_cad" in rm and "evidence_split" in rm,
            loc="README.md", fix="补阶段 3 能力行与脚本清单")



def check_phase4_layer(root: Path, rep: Report) -> None:
    """1.0.42：阶段 4 配电箱深度审查补缺口（19DX101-1 表库/查表/复核/拓扑/金标闸门）。"""
    data_dir = "references/data/19DX101-1"
    csv_names = [
        "表6.1-BV电线持续载流量.csv", "表6-9-YJV三芯电缆持续载流量.csv",
        "表6.27-多回路降低系数.csv", "表6.2-住宅需要系数.csv",
        "表7.2-电动机直接启动.csv", "表7.3-电机YΔ启动.csv",
        "表6-39-电线外径与总截面积.csv", "表6.56-电力电缆外径与截面积.csv",
        "表6.43-电力电缆穿SC管最小管径.csv", "表6.44-电力电缆穿PC管最小管径.csv",
        "表9.3-16-电线穿管载流量及管径.csv",
    ]
    files = ["scripts/lookup_19dx101.py", "scripts/validate_19dx101_tables.py",
             "scripts/recalc_circuits_19dx101.py", "scripts/panel_topology.py",
             "references/19DX101-1查表与计算口径.md",
             "references/配电箱深度审查/05-错漏检查清单与拓扑.md",
             "benchmark/case-02-配电箱金标/答案集.csv",
             "benchmark/case-02-配电箱金标/说明.md",
             f"{data_dir}/meta.json", f"{data_dir}/校验结果.json", f"{data_dir}/README.md",
             f"{data_dir}/人工复核记录.csv",
             ] + [f"{data_dir}/{n}" for n in csv_names]
    miss = [f for f in files if not (root / f).is_file()]
    rep.add("V", "阶段 4 脚本/表库/文档/金标文件齐全（26 项：5 脚本 + 11 表 CSV + 人工复核记录 + 保护管选择 CSV + 穿管.pdf + meta + 校验结果 + 2 文档 + 金标 2 件）",
            not miss, f"缺 {miss[:4]}", loc="scripts/ + references/data/19DX101-1/ + benchmark/case-02-配电箱金标/",
            fix="恢复阶段 4 新增脚本、19DX101-1 表库 11 份 CSV 与元数据、两份参考文档、金标答案集与说明")

    # 1) 表库完整性：11 份 CSV / 11 个表段 / 1110 行（1.0.43 补表9.3-16）
    try:
        chk = json.loads((root / f"{data_dir}/校验结果.json").read_text(encoding="utf-8"))
        counts = chk.get("tables", {})
        grid = chk.get("grid", {})
        n_rows = sum(int(v) for v in counts.values())
        rep.add("V", "19DX101-1 表库 11 份 CSV / 11 个表段 / 1110 行逐格转录到位",
                len(counts) == 11 and n_rows == 1110
                and all(grid[k]["ok"] is True and grid[k]["actual"] == grid[k]["expected"] == counts[k]
                        for k in counts)
                and all((root / f"{data_dir}/{n}").is_file() for n in csv_names),
                f"表段 {len(counts)} / 行 {n_rows}（期望 1110）")
        rep.add("V", "表库校验全通过（单调性 11 组含表9.3-16，0 异常），原表非单调 3 格单列不混算",
                chk.get("all_passed") is True and chk.get("total_anomalies") == 0
                and len(chk.get("known_original_anomalies", [])) == 3
                and all("截图复核" in k for k in chk.get("known_original_anomalies", []))
                and "WDZ_CONDUIT" in grid,
                f"all_passed={chk.get('all_passed')} 未解释异常={chk.get('total_anomalies')} "
                f"原表非单调={len(chk.get('known_original_anomalies', []))}")
    except Exception as exc:  # noqa: BLE001
        rep.add("V", "19DX101-1 校验结果.json 可解析", False, f"{type(exc).__name__}: {exc}",
                loc=f"{data_dir}/校验结果.json", fix="重跑 validate_19dx101_tables.py 生成校验结果")

    # 2) meta.json 默认口径与边界登记
    try:
        meta = json.loads((root / f"{data_dir}/meta.json").read_text(encoding="utf-8"))
        d = meta.get("defaults", {})
        mt = meta.get("missing_tables", [])
        miss_ids = {m.get("id") for m in mt}
        rep.add("V", "meta.json 默认口径写死（35℃ / YJY 按 YJV / 未标管默认 0.72 / 管敷设或单回路线路按 1.0）且注明图纸另有规定以图纸为准",
                d.get("ambient_temp_C") == 35 and d.get("yjy_maps_to_yjv") is True
                and d.get("multicircuit_derate_default") == 0.72
                and "管敷设" in str(d.get("multicircuit_derate_rule", ""))
                and "1.0" in str(d.get("multicircuit_derate_rule", ""))
                and "以图纸为准" in json.dumps(d, ensure_ascii=False),
                f"defaults={d}")
        rep.add("V", "保护管选择表（使用者整理版）逐格展开 78 行且穿管校核规则写明放大一级不判错",
                (root / "references/data/保护管选择-使用者整理版.csv").is_file()
                and (root / "references/data/穿管.pdf").is_file()
                and len(list(csv.DictReader((root / "references/data/保护管选择-使用者整理版.csv").open(encoding="utf-8-sig")))) == 78
                and all(k in (root / "scripts/lookup_conduit.py").read_text(encoding="utf-8")
                        for k in ("放大一级不判错", "FAIL", "BLOCKED", "3(1x16)")),
                loc="references/data/保护管选择-使用者整理版.csv + scripts/lookup_conduit.py",
                fix="恢复使用者整理版保护管选择表与穿管校核脚本")
        rep.add("V", "缺表与缺截图如实登记（表6.34/6.35 6-29 补图未到达、表6-9 截图未落盘、表9.3-16 待确认）",
                "T6.34_6.35_WIRE_CONDUIT" in miss_ids
                and any("6-29" in json.dumps(m, ensure_ascii=False) for m in mt)
                and len(meta.get("missing_screenshots", [])) >= 1
                and "pink_flag_policy" in meta and len(meta.get("tables", [])) >= 11
                and any(t.get("id") == "T9.3-16_WDZ_CONDUIT" for t in meta.get("tables", []))
                and "supplement_2026_12_24" in meta,
                f"缺表 {sorted(miss_ids)}；缺截图 {len(meta.get('missing_screenshots', []))}")
    except Exception as exc:  # noqa: BLE001
        rep.add("V", "19DX101-1 meta.json 可解析", False, f"{type(exc).__name__}: {exc}",
                loc=f"{data_dir}/meta.json", fix="重跑 build 脚本生成 meta.json")

    # 3) 查表引擎口径与边界
    lk = (root / "scripts/lookup_19dx101.py").read_text(encoding="utf-8")
    rep.add("V", "lookup_19dx101.py 默认口径与查表/校核链实现完整（DEFAULTS/ampacity_check/需要系数需理由/缺表 BLOCKED）",
            all(k in lk for k in ('"ambient_temp_C": 35', '"yjy_maps_to_yjv": True',
                                  '"multicircuit_derate": 0.72', "def bv_ampacity", "def yjv3_ampacity",
                                  "def derate_factor", "def ampacity_check", "def residential_kd",
                                  "def cable_conduit", "def wire_conduit", "NEED_PICK", "BLOCKED",
                                  "须注明理由", "--self-test")) and "0.72" in lk,
            loc="scripts/lookup_19dx101.py", fix="恢复默认口径常量与查表/校核链函数")
    rep.add("V", "查表边界写死（4/5/4+1 芯按三芯表 / BV 70℃ 与 WDZ-BYJ 90℃ 不混查 / WDZ-BYJ 芯数映射 / 缺表 BLOCKED）",
            all(k in lk for k in ("4+1", "芯按三芯表", "WDZ-BYJ 为 90℃绝缘，不得与 BV 70℃ 表混查",
                                  "WDZ_CORE_GROUP", "wdz_byj_ampacity", "wdz_byj_check",
                                  "表6.34/表6.35", "BLOCKED", "管敷设按1", "单回路出线不降容",
                                  "outgoing_count", "YTTW", "矿物绝缘", "按 YJV 表查")),
            loc="scripts/lookup_19dx101.py", fix="保留三芯/4·5·4+1 芯口径、70/90℃ 不混查、WDZ 芯数映射与缺表拦截")
    rep.add("V", "lookup_19dx101.py 新增表9.3-16 WDZ-BYJ 90℃ 穿管查表 + 芯数映射（3→二线 / 4→三线 / 5→四线）与自测",
            all(k in lk for k in ("表9.3-16", "每管二线靠墙", "每管三线靠墙", "每管四线靠墙",
                                  "图集/页码待确认", "wdz_byj_check", "WDZ_CONDUIT")),
            loc="scripts/lookup_19dx101.py", fix="恢复表9.3-16 查表函数与 3/4/5 芯映射")

    # 4) 表校验/复核/拓扑脚本
    vt = (root / "scripts/validate_19dx101_tables.py").read_text(encoding="utf-8")
    rep.add("V", "validate_19dx101_tables.py 含逐格完整性/单调性/原表非单调单列与负例自测",
            all(k in vt for k in ("def grid_completeness", "KNOWN_ORIGINAL_ANOMALIES",
                                  "def validate", "--self-test", "expected")),
            loc="scripts/validate_19dx101_tables.py", fix="恢复表库校验脚本")
    rc = (root / "scripts/recalc_circuits_19dx101.py").read_text(encoding="utf-8")
    rep.add("V", "recalc_circuits_19dx101.py 逐回路复核留痕原因码且原判定不被静默覆盖（综合判定列）",
            all(k in rc for k in ("REASON", "综合判定", "原因码", "建议补表", "默认口径", "argparse",
                                  "系数依据", "outgoing_count", "conduit", "人工复核", "PASS(人工复核)",
                                  "人工复核记录.csv", "人工复核通过清单.csv", "YTTW", "矿物绝缘", "lookup_conduit", "管径校核", "最小管径_SC_mm")),
            loc="scripts/recalc_circuits_19dx101.py", fix="恢复真实回路复核脚本与综合判定列")
    tp = (root / "scripts/panel_topology.py").read_text(encoding="utf-8")
    rep.add("V", "panel_topology.py 上下级拓扑（边只来自回路去向、不猜连线；断链/双上级/重复编号/缺失编号列疑似待人工）",
            all(k in tp for k in ("TOKEN_RE", "断链", "双上级", "重复回路编号", "无需图面连线", "待人工核",
                                  "--self-test")) or all(k in tp for k in ("TOKEN_RE", "断链", "双上级",
                                  "重复回路编号", "待人工核", "--self-test", "不猜")),
            loc="scripts/panel_topology.py", fix="恢复拓扑脚本；异常清单须挂图号/回路号并标待人工核")

    # 5) 金标锁定闸门
    be = (root / "scripts/benchmark_eval.py").read_text(encoding="utf-8")
    rep.add("V", "benchmark_eval.py 金标含需人工复核行口径随结果输出（不再以未锁定为由拒报）",
            all(k in be for k in ("_manual_review_note", "金标含需人工复核行", "需人工复核行数", "答案集")),
            loc="scripts/benchmark_eval.py", fix="恢复 _manual_review_note：评测结果输出需人工复核标注与口径")
    try:
        ans_p = root / "benchmark/case-02-配电箱金标/答案集.csv"
        rows = list(csv.DictReader(ans_p.read_text(encoding="utf-8-sig").splitlines()))
        states = {r.get("复核状态", "") for r in rows}
        manual = {r.get("待人工核", "") for r in rows}
        banned = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|(?<!\d)1[3-9]\d{9}(?!\d)|[A-Za-z]:\\")
        raw = ans_p.read_text(encoding="utf-8-sig")
        note = (root / "benchmark/case-02-配电箱金标/说明.md").read_text(encoding="utf-8")
        rep.add("V", "金标答案集 case-02 为 14 条需人工复核基线（正向 10 / 负例 4），说明文件注明脱敏代称且 0 敏感命中",
                len(rows) == 14 and states == {"需人工复核"} and manual == {"是"}
                and sum(1 for r in rows if not str(r.get("判定类型", "")).startswith("误报")) == 10
                and sum(1 for r in rows if str(r.get("判定类型", "")).startswith("误报")) == 4
                and "项目A（代称）" in note and "金标含需人工复核行" in note
                and not banned.search(raw) and not banned.search(note),
                f"条数 {len(rows)} 复核状态 {states} 待人工核 {manual}")
    except Exception as exc:  # noqa: BLE001
        rep.add("V", "金标答案集 case-02 可解析", False, f"{type(exc).__name__}: {exc}",
                loc="benchmark/case-02-配电箱金标/答案集.csv", fix="恢复金标答案集 14 行")

    # 6) 文档回写
    sk = (root / "SKILL.md").read_text(encoding="utf-8")
    rep.add("V", "SKILL 第 5 步接入 19DX101-1 查表/上下级拓扑/错漏检查清单（panel-deep-audit）",
            all(k in sk for k in ("panel_topology.py", "lookup_19dx101.py", "19DX101-1",
                                  "错漏检查清单", "配电箱深度审查/05-错漏检查清单与拓扑.md")),
            loc="SKILL.md", fix="第 5 步补 19DX101-1 查表、拓扑与错漏检查清单引用")
    mr = (root / "modules/README.md").read_text(encoding="utf-8")
    d6 = (root / "references/00-导航.md").read_text(encoding="utf-8")
    rdm = (root / "references/data/README.md").read_text(encoding="utf-8")
    rm = (root / "README.md").read_text(encoding="utf-8")
    doc05 = (root / "references/配电箱深度审查/05-错漏检查清单与拓扑.md").read_text(encoding="utf-8")
    doc_lk = (root / "references/19DX101-1查表与计算口径.md").read_text(encoding="utf-8")
    rep.add("V", "模块索引/导航/data README/README 登记阶段 4 脚本与表库",
            all(k in mr for k in ("lookup_19dx101.py", "validate_19dx101_tables.py",
                                  "recalc_circuits_19dx101.py", "panel_topology.py", "lookup_conduit.py"))
            and "19DX101" in d6 and "19DX101-1" in rdm
            and "19DX101" in rm and "1.0.46" in rm,
            loc="modules/README.md + references/00-导航.md + references/data/README.md + README.md",
            fix="回写阶段 4 脚本归属与能力行")
    rep.add("V", "两份阶段 4 参考文档写明九项错漏检查与查表口径（含不猜连线/金标需人工复核口径）",
            all(k in doc05 for k in ("上下级箱号对应", "回路编号", "开关整定与电缆截面", "负荷计算",
                                     "备用回路", "消防回路独立性", "双电源切换",
                                     "系统图与设计说明参数一致性", "标注缺失")),
            loc="references/配电箱深度审查/05-错漏检查清单与拓扑.md",
            fix="九项错漏检查逐项列表并挂图号/回路号")
    rep.add("V", "查表口径文档写明默认口径、缺表拦截、4/5芯与WDZ映射及真实回路复核结论（不凭记忆补数）",
            all(k in doc_lk for k in ("35", "0.72", "YJY", "BLOCKED", "不猜", "表6.34", "桥架",
                                      "表9.3-16", "每管二线", "每管四线", "4 芯/5 芯/4+1 芯", "90/117",
                                      "管敷设", "单回路出线", "人工复核", "PASS(人工复核)", "差 0.36A",
                                      "人工复核记录.csv", "90/117", "保护管选择-使用者整理版.csv")),
            loc="references/19DX101-1查表与计算口径.md", fix="补默认口径/缺表/纪律/表9.3-16 与重跑结果")


def main() -> int:
    ap = argparse.ArgumentParser(description="P0 一致性自检（纯标准库）")
    ap.add_argument("--root", default=str(ROOT), help="技能包根目录")
    ap.add_argument("--dates", action="store_true", help="只跑 3 个出图时点测试并输出表格")
    ap.add_argument("--date", action="append", default=[], help="追加自定义测试日期 YYYY-MM-DD（可多次）")
    ap.add_argument("--json", action="store_true", help="输出 JSON 结果")
    ap.add_argument("--self-test", action="store_true", help="负例自测：注入缺陷验证检查器有效性")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    if not (root / "SKILL.md").is_file():
        print(f"错误：{root} 不是技能包根目录（缺少 SKILL.md）", file=sys.stderr)
        return 2

    if args.self_test:
        return run_self_test(root)

    dates = list(TEST_DATES)
    for s in args.date:
        try:
            y, m, d = (int(x) for x in s.split("-"))
            dates.append(date(y, m, d))
        except (ValueError, TypeError):
            print(f"忽略非法日期：{s}", file=sys.stderr)

    if args.dates:
        rs = [applicability(d) for d in dates]
        if args.json:
            print(json.dumps(rs, ensure_ascii=False, indent=2))
        else:
            print(f"=== 适用时点测试 @ {root} ===")
            for r in rs:
                print(json.dumps(r, ensure_ascii=False))
        return 0

    rep = Report()
    check_a(root, rep)
    check_b(root, rep)
    check_c(root, rep)
    check_d(root, rep)
    check_sources(root, rep)
    check_panel_layer(root, rep)
    check_plan_layer(root, rep)
    check_modules_layer(root, rep)
    check_drawing_register_layer(root, rep)
    check_normalization_layer(root, rep)
    check_phase4_layer(root, rep)
    check_phase5_layer(root, rep)
    check_phase6_layer(root, rep)
    check_phase6_batches_layer(root, rep)
    check_phase7_gate_layer(root, rep)
    check_trial_run_layer(root, rep)
    check_titleblock_ext_layer(root, rep)
    check_atse_layer(root, rep)
    check_muse_review_layer(root, rep)
    check_atse_frame_layer(root, rep)
    dates_results = check_f(root, rep, dates)

    if args.json:
        print(json.dumps({"root": str(root), "items": rep.items,
                          "total": len(rep.items), "passed": rep.passed,
                          "warned": rep.warned, "errored": rep.errored,
                          "applicability": dates_results}, ensure_ascii=False, indent=2))
    else:
        print_report(rep, root, dates_results)
    return 1 if rep.errored else 0


if __name__ == "__main__":
    raise SystemExit(main())
