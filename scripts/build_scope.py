# -*- coding: utf-8 -*-
"""适用检查项清单生成器（确定性生成，杜绝模型自筛分母）
用法：
  python scripts/build_scope.py --tags "住宅,消防,人防" --out <工程目录>
  python scripts/build_scope.py --tags-file <工程目录>/项目标签.txt --out <工程目录>

从各来源 CSV/MD 提取检查项 ID + 适用条件，按项目标签确定性生成「适用检查项清单.csv」。
模型只能对生成的行标 N/A + 理由，**不得删行**；删行会被 project_audit.py G5 检出。
风险三级：
  L1 强条/安全必查 → 逐项必查
  L2 一般项 → 系统触发（命中项目标签的系统才需查）
  L3 长尾 → 按抽样率抽查，须声明抽样率
输出：适用检查项清单.csv（检查项ID,来源,检查项摘要,适用条件,风险等级,是否适用）
"""
from __future__ import annotations
import argparse, csv, os, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "references" / "data"
REFS = ROOT / "references"

# CSV来源：(文件, ID列, 摘要列, 适用条件列, 风险等级)
CSV_SOURCES = [
    ("强条条文库.csv", "编号", "要点摘录", "专业", "L1"),
    ("校审提纲-电气-2025.04.csv", "库内编号", "要点摘录", "专篇", "L2"),
    ("校审提纲-智能化-2025.04.csv", "库内编号", "要点摘录", "专篇", "L2"),
    ("广东消防答疑-电气-2023.csv", "库内编号", "问题", "小节", "L2"),
    ("电气常见问题汇编-2024.csv", "库内编号", "检查点", "小节", "L2"),
    ("管控要点-电气设计-566条.csv", "库内编号", "检查点", "分类", "L3"),
]

def parse_tags(tags: set[str]) -> dict:
    """从标签推导触发的系统/建筑类型关键词"""
    return {
        "消防": any(t in tags for t in ("消防", "火灾自动报警", "火报", "应急照明", "消防配电")),
        "人防": any(t in tags for t in ("人防", "防空地下室")),
        "防雷": any("防雷" in t or "接地" in t for t in tags),
        "智能化": any(t in tags for t in ("智能化", "弱电", "安防", "综合布线")),
        "住宅": any("住宅" in t for t in tags),
        "医疗": any("医疗" in t or "医院" in t for t in tags),
        "教育": any("教育" in t or "学校" in t or "幼儿园" in t for t in tags),
        "工业": any(t in tags for t in ("工业", "厂房", "防爆", "石油", "化工")),
        "光伏充电": any(t in tags for t in ("光伏", "充电", "储能")),
        "节能绿建": any("节能" in t or "绿建" in t for t in tags),
    }

# 1.0.27：必备专业——每个建筑电气审查都应逐条排查，标签漏写不得整组剔除。
# 触发性专业（人防/智能化/医疗/教育/工业/光伏）仍按标签排除，但逐条写理由。
CORE_KEYWORDS = ("防雷", "接地", "消防", "火灾", "应急照明", "照明", "供配电", "配电")
TRIGGER_RULES = [
    (("人防", "防空"), "人防", "非人防项目"),
    (("智能化", "弱电", "安防", "综合布线"), "智能化", "无智能化系统"),
    (("防爆", "石油", "化工", "爆炸"), "工业", "非工业/防爆项目"),
    (("光伏", "充电", "储能"), "光伏充电", "无光伏/充电/储能"),
    (("医疗", "医院"), "医疗", "非医疗建筑"),
    (("教育", "学校", "幼儿园"), "教育", "非教育建筑"),
]

def applicability(cond: str, flags: dict) -> str:
    """根据适用条件文本与项目标签，返回 适用/不适用 判定理由（不删行）。
    1.0.27 修复：必备专业（防雷/接地/消防/火灾/应急照明/照明/供配电）默认适用，
    不再因标签漏写整组排除；触发性专业按标签排除并逐条写理由。"""
    c = cond or ""
    # 触发性专业：按标签排除（逐条写理由）
    for kws, flag, reason in TRIGGER_RULES:
        if any(k in c for k in kws) and not flags.get(flag):
            return f"不适用：{reason}"
    # 必备专业含触发词时默认适用（优先级高于触发词中的"消防/应急照明"）
    if any(k in c for k in CORE_KEYWORDS):
        return "适用（必备专业默认排查，标签漏写不整组剔除）"
    return "适用"

def load_evidence_map() -> tuple[dict, dict]:
    """1.0.32：证据类型映射（强条条文库 G 号 + 26 项 L0 号），台账生成时带出。"""
    lib_map, l0_map = {}, {}
    lp = DATA / "强条条文库.csv"
    if lp.is_file():
        for r in csv.DictReader(open(lp, encoding="utf-8-sig")):
            rid = (r.get("编号", "") or "").strip()
            et = (r.get("证据类型", "") or "").strip()
            if rid and et:
                lib_map[rid] = et
    p0 = DATA / "强条索引26项-证据类型.csv"
    if p0.is_file():
        for r in csv.DictReader(open(p0, encoding="utf-8-sig")):
            rid = (r.get("检查项ID", "") or "").strip()
            et = (r.get("证据类型", "") or "").strip()
            if rid and et:
                l0_map[rid] = et
    return lib_map, l0_map


def load_csv_sources(flags: dict) -> list[dict]:
    out = []
    lib_map, _ = load_evidence_map()
    for fn, idcol, sumcol, condcol, risk in CSV_SOURCES:
        p = DATA / fn
        if not p.is_file():
            continue
        for r in csv.DictReader(open(p, encoding="utf-8-sig")):
            rid = (r.get(idcol, "") or "").strip()
            if not rid:
                continue
            cond = (r.get(condcol, "") or "").strip()
            summary = (r.get(sumcol, "") or "")[:60].replace("\n", " ")
            verdict = applicability(cond, flags)
            out.append({"检查项ID": rid, "来源": fn.replace(".csv", ""), "检查项摘要": summary,
                        "适用条件": cond, "风险等级": risk,
                        "证据类型": lib_map.get(rid, "—") if fn == "强条条文库.csv" else "—",
                        "是否适用": verdict})
    return out

def load_md_sources(flags: dict) -> list[dict]:
    """解析 md 表格 ID：C01-C143（常见问题）、强条索引26项、跨专业E01-E08、正推131（P01-01…）"""
    out = []
    _, l0_map = load_evidence_map()
    # 正推 131 项（审查要点-细化.md，12 组）；无显式 ID，按组号+行序号生成稳定 ID Pnn-nn）
    p = REFS / "审查要点-细化.md"
    if p.is_file():
        group = 0
        seq = 0
        for line in p.read_text(encoding="utf-8").splitlines():
            g = re.match(r"^##\s+[一二三四五六七八九十]+[、\s]*(\d+)\s", line.strip())
            if g:
                group = int(g.group(1))
                seq = 0
                continue
            if not line.strip().startswith("|"):
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) < 4 or cells[0] in ("审查项", "---") or set(cells[0]) <= set("-: "):
                continue
            if not group or not cells[0]:
                continue
            seq += 1
            out.append({"检查项ID": f"P{group:02d}-{seq:02d}", "来源": "正推细化表",
                        "检查项摘要": cells[0][:60], "适用条件": cells[3][:40] if cells[3] else "通用",
                        "风险等级": "L2", "证据类型": "—", "是否适用": "适用"})
    # C01-C143 常见问题反查
    p = REFS / "常见问题审查清单.md"
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\|\s*(C\d{2,3})\s*\|([^|]*)\|", line.strip())
            if m:
                out.append({"检查项ID": m.group(1), "来源": "常见问题反查143",
                            "检查项摘要": m.group(2).strip()[:60], "适用条件": "通用",
                            "风险等级": "L2", "证据类型": "—", "是否适用": "适用"})
    # 跨专业 E01-E08（全部 L1 必查接口）
    p = REFS / "跨专业接口审查.md"
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\|\s*(E\d{2})\s*\|([^|]*)\|", line.strip())
            if m:
                out.append({"检查项ID": m.group(1), "来源": "跨专业接口",
                            "检查项摘要": m.group(2).strip()[:60], "适用条件": "跨专业接口",
                            "风险等级": "L1", "证据类型": "—", "是否适用": "适用"})
    # 强条索引 26 项（编号 1-26，前缀 L0）
    # 触发条件：识别 L0 审查项表头（"# | 主题 | 审查动作"），而非依赖标题里恰含"26"字样。
    # 1.0.27 修复：原条件 `"26" in line and "审查项" in line and startswith("|")` 永远不匹配
    # （表头无 26、标题不以 | 开头），导致 26 项解析为 0 行、不进适用清单。
    p = REFS / "强条索引.md"
    if p.is_file():
        in_table = False
        for line in p.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            # 表头："| # | 主题 | 审查动作 | 证据位置 | 依据 | 常见漏项 |"
            if s.startswith("|") and re.match(r"^\|\s*#\s*\|\s*主题\s*\|", s):
                in_table = True
                continue
            if in_table and s.startswith("|") and set(s) <= set("|-: "):
                continue  # 分隔行
            if in_table and not s.startswith("|"):
                in_table = False  # 离开表格
            m = re.match(r"^\|\s*(\d{1,2})\s*\|([^|]*)\|", s)
            if in_table and m and 1 <= int(m.group(1)) <= 26:
                lid = f"L0-{int(m.group(1)):02d}"
                out.append({"检查项ID": lid, "来源": "强条索引26项",
                            "检查项摘要": m.group(2).strip()[:60], "适用条件": "通规逐条",
                            "风险等级": "L1", "证据类型": l0_map.get(lid, "—"), "是否适用": "适用"})
        # 去重 L0（md 里其他表格也有 1-26 数字行）
        seen = set()
        dedup = []
        for x in out:
            if x["来源"] == "强条索引26项":
                if x["检查项ID"] in seen:
                    continue
                seen.add(x["检查项ID"])
            dedup.append(x)
        out = dedup
    return out

def main() -> int:
    ap = argparse.ArgumentParser(description="适用检查项清单生成器（确定性，防模型自筛分母）")
    ap.add_argument("--tags", help="逗号分隔的项目标签，如 住宅,消防,人防")
    ap.add_argument("--tags-file", type=Path, help="项目标签文件（每行一个标签）")
    ap.add_argument("--out", type=Path, required=True, help="工程目录（写入 适用检查项清单.csv）")
    ap.add_argument("--sample-rate", type=float, default=10.0, help="L3长尾抽查比例%%，默认10")
    ap.add_argument("--checkpoint", type=Path, help="断点续跑指纹文件（记录上次生成的行指纹；无变化则跳过重写）")
    ap.add_argument("--evidence-dir", type=Path, help="证据文件目录（存在性抽查：台账裁切图路径是否真实存在）")
    args = ap.parse_args()

    tags: set[str] = set()
    if args.tags:
        tags |= {t.strip() for t in args.tags.split(",") if t.strip()}
    if args.tags_file and args.tags_file.is_file():
        tags |= {ln.strip() for ln in args.tags_file.read_text(encoding="utf-8").splitlines() if ln.strip()}
    if not tags:
        print("[ERROR] 未提供项目标签（--tags 或 --tags-file）", file=sys.stderr)
        return 2

    flags = parse_tags(tags)
    rows = load_csv_sources(flags) + load_md_sources(flags)
    # 1.0.27 来源行数断言：任一核心来源解析为 0 或低于下限 → fail-closed 报错退出，
    # 防止「强条索引26项解析0行」这类静默漏源（第三方复检发现的缺口）。
    SOURCE_MIN = {
        "强条索引26项": 26,     # 必须精确 26
        "正推细化表": 131,      # =131（正推细化表实测 131 项）
        "常见问题反查143": 143, # 必须精确 143
        "强条条文库": 641,      # 必须精确 641
    }
    src_count: dict[str, int] = {}
    for r in rows:
        src_count[r["来源"]] = src_count.get(r["来源"], 0) + 1
    bad_source = []
    for src, minimum in SOURCE_MIN.items():
        n = src_count.get(src, 0)
        exact = src in ("强条索引26项", "常见问题反查143", "强条条文库")
        ok = (n == minimum) if exact else (n >= minimum)
        if not ok:
            bad_source.append(f"{src}={n}(需{'=' if exact else '>='}{minimum})")
    if bad_source:
        print("[ERROR] 来源行数断言失败（解析为0或低于下限，禁止生成清单）：" + "；".join(bad_source), file=sys.stderr)
        return 2
    # 指纹去重：同一检查项ID+来源+摘要只保留一条（防多来源重复注入）
    import hashlib
    seen_fp = set()
    dedup = []
    for r in rows:
        fp = hashlib.md5(f"{r['检查项ID']}|{r['来源']}|{r['检查项摘要']}".encode("utf-8")).hexdigest()
        if fp in seen_fp:
            continue
        seen_fp.add(fp)
        dedup.append(r)
    rows = dedup
    # L3 长尾抽样率声明：标记抽查比例，但不删行（全量保留供人工核）
    args.out.mkdir(parents=True, exist_ok=True)
    outp = args.out / "适用检查项清单.csv"
    fields = ["检查项ID", "来源", "检查项摘要", "适用条件", "风险等级", "证据类型", "是否适用"]
    # checkpoint 断点续跑：指纹一致则跳过重写
    import json
    fp_all = hashlib.md5("|".join(hashlib.md5(
        f"{r['检查项ID']}|{r['来源']}|{r['检查项摘要']}|{r.get('证据类型','')}|{r['是否适用']}".encode("utf-8")).hexdigest()
        for r in rows).encode("utf-8")).hexdigest()
    skip = False
    if args.checkpoint and args.checkpoint.is_file() and outp.is_file():
        try:
            prev = json.loads(args.checkpoint.read_text(encoding="utf-8"))
            if prev.get("指纹") == fp_all and prev.get("标签") == sorted(tags):
                skip = True
        except (json.JSONDecodeError, OSError):
            pass
    if not skip:
        with open(outp, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)
        if args.checkpoint:
            args.checkpoint.parent.mkdir(parents=True, exist_ok=True)
            args.checkpoint.write_text(json.dumps({"指纹": fp_all, "标签": sorted(tags), "行数": len(rows)},
                                                  ensure_ascii=False, indent=2), encoding="utf-8")
    from collections import Counter
    risk = Counter(r["风险等级"] for r in rows)
    verdict = Counter(r["是否适用"].split("：")[0] for r in rows)
    print(f"适用检查项清单已生成：{outp}")
    print(f"  项目标签：{', '.join(sorted(tags))}")
    print(f"  总行 {len(rows)} | 风险 L1={risk.get('L1',0)} L2={risk.get('L2',0)} L3={risk.get('L3',0)}")
    print(f"  是否适用：{dict(verdict)}")
    from collections import Counter as _C
    et_c = _C(r.get("证据类型", "—").split("（")[0] for r in rows if "强条" in r["来源"])
    print(f"  强条证据类型：{dict(et_c)}（逐条带出证据类型，平面图元项须平面图元证据）")
    print(f"  指纹去重后 {len(rows)} 行" + ("；checkpoint 命中，跳过重写" if skip else ""))
    if args.evidence_dir and args.evidence_dir.is_dir():
        # 证据文件存在性抽查：台账裁切图路径是否真实存在（存在性，不校验内容）
        led = args.out / "审查执行台账.csv"
        if led.is_file():
            lrows = list(csv.DictReader(open(led, encoding="utf-8-sig")))
            paths = [(r.get("裁切图路径", "") or "").strip() for r in lrows if (r.get("裁切图路径", "") or "").strip()]
            missing = [p for p in paths if not (args.evidence_dir / p).is_file() and not Path(p).is_file()]
            print(f"  证据文件存在性抽查：声明 {len(paths)} 个，缺失 {len(missing)} 个" +
                  (f"：{missing[:3]}" if missing else ""))
        else:
            print("  证据文件存在性抽查：无台账，跳过")
    print(f"  L3 长尾抽查率声明 {args.sample_rate}%（清单保留全量，抽查在台账执行时按率声明）")
    print("  纪律：模型只能标 N/A + 理由，不得删行；删行会被 project_audit.py G5 检出")
    return 0

if __name__ == "__main__":
    sys.exit(main())
