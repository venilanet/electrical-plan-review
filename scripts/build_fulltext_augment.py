# -*- coding: utf-8 -*-
"""从用户提供的网盘原文txt提取通规逐字原文，回填到技能库G号641条库。

匹配规则（严谨，防错配）：
1. 条文号（如 10.1.1）一致；
2. 规范号（如 GB55037-2022）一致——段内出现的规范号须与G号库规范号去空格/短横后相同；
3. 三份txt分专业，优先按专业匹配，专业不符仅作候选不强配。
输出：references/data/强条条文库-原文增补.csv（G号/条文号/规范号/原文全文/原文来源/匹配状态/可信度T）
不改动原 强条条文库.csv；52条疑似截断维持T5不提级。
"""
import csv
import os
import re
import sys

# 1.0.38 前置修复复核批复（错配 11 条标不可用 / 尾噪与串条清洗 / G104 归属修正）
# 与 tag_evidence_type.py 共用同一份例外表，重建时不会丢复核结果
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tag_evidence_type as _evidence  # noqa: E402

# 只读自测 / 严格参数校验（MUSE 2026-12-24 审查阻断项3：--self-test 不得改写仓库文件）
if len(sys.argv) > 1:
    if sys.argv[1:] != ["--self-test"]:
        print("未知参数：" + " ".join(sys.argv[1:]) + "；本脚本仅支持无参重建或 --self-test（只读校验）", file=sys.stderr)
        sys.exit(2)
    _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _sk = os.path.join(_root, "references", "data")
    _g = os.path.join(_sk, "强条条文库.csv")
    _out = os.path.join(_sk, "强条条文库-原文增补.csv")
    _raw = os.path.join(_sk, "网盘原文")
    _ok = os.path.isfile(_g) and os.path.isfile(_out) and os.path.isdir(_raw)
    if _ok:
        import csv as _csv
        with open(_g, encoding="utf-8-sig", newline="") as f:
            _n_g = sum(1 for _ in _csv.DictReader(f))
        with open(_out, encoding="utf-8-sig", newline="") as f:
            _n_o = sum(1 for _ in _csv.DictReader(f))
        _ok = _n_g > 0 and _n_o > 0
        print(f"[PASS] 只读自测：G号库 {_n_g} 行 / 原文增补 {_n_o} 行 / 原文目录存在（未写任何文件）")
    else:
        print("[FAIL] 只读自测：缺 G号库 / 原文增补 / 网盘原文目录", file=sys.stderr)
    sys.exit(0 if _ok else 1)

# 路径全部相对本脚本推导，无本机绝对路径
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 技能根目录
SK = os.path.join(ROOT, "references", "data")
# 原文从技能库内副本读取（7 份网盘原文已随仓库分发）
RAW_DIR = os.path.join(SK, "网盘原文")
TXT_FILES = ["供配电.txt", "弱电.txt", "火灾自动报警.txt", "照明.txt", "防雷接地.txt", "人防.txt", "节能绿建.txt"]

# 规范号规范化：去空格、统一短横、去年份括号后缀（如 50038-2005(2023年版)）
def norm_code(s):
    s = re.sub(r"\([^)]*\)", "", s or "")  # 去 (2023年版) 等括号
    return re.sub(r"[\s—–-]", "", s).upper()

# 条文号正则（行首）
ART_RE = re.compile(r"^\s*(\d+\.\d+(?:\.\d+)?)\s*(.*)$")
# 规范号行（独立一行，如 GB55037-2022 或 GB 55037-2022）
CODE_LINE_RE = re.compile(r"^\s*(GB/T|GB|JGJ/T|JGJ|DBJ/T|DBJ|CJJ)\s?\d{2,5}(?:-\d{4})?\s*(?:\([^)]*\))?\s*$", re.I)
# 规范名行（《…》）
NAME_LINE_RE = re.compile(r"^\s*《.+》\s*$")

def parse_txt(path):
    """返回 [(条文号, 规范号, 原文全文, 专业)]"""
    text = open(path, encoding="utf-8").read()
    lines = text.splitlines()
    majors = {
        "供配电.txt": "供配电", "弱电.txt": "弱电智能化", "火灾自动报警.txt": "火灾自动报警",
        "照明.txt": "照明／应急照明", "防雷接地.txt": "防雷接地",
        "人防.txt": "人防（专有部分）", "节能绿建.txt": "节能绿建",
    }
    major = majors.get(os.path.basename(path), "")
    records = []
    # 找所有条文号行索引
    starts = []
    for i, ln in enumerate(lines):
        m = ART_RE.match(ln)
        if m and m.group(1):
            starts.append((i, m.group(1), m.group(2)))
    for k, (idx, artno, first) in enumerate(starts):
        end = starts[k + 1][0] if k + 1 < len(starts) else len(lines)
        body = [first]
        code = ""
        for ln in lines[idx + 1:end]:
            s = ln.strip()
            if not s:
                continue
            # 规范名行（《…》）可能在段中任意位置出现，一律剔除（正文不留）
            if NAME_LINE_RE.match(s):
                continue
            if CODE_LINE_RE.match(s):
                code = s
                continue
            # 规范号与《规范名》同行（人防格式：《…》GB 50038-2005）
            if "《" in s and CODE_LINE_RE.search(s):
                cm = re.search(r"(?:GB/T|GB|JGJ/T|JGJ|DBJ/T|DBJ|CJJ)\s?\d{2,5}(?:-\d{4})?", s)
                if cm and not code:
                    code = cm.group(0).strip()
            body.append(s)
        full = "\n".join(x for x in body if x).strip()
        # 规范号兜底：独立行没抓到时，取段末的规范号（节能/人防为"条文+…+规范号"连写格式）。
        # 只取段末那个，避免误抓正文中间引用的其它规范（如 GB 19761）。
        if not code:
            m = re.search(r"(?:GB/T|GB|JGJ/T|JGJ|DBJ/T|DBJ|CJJ)\s?\d{2,5}(?:-\d{4})?\s*$", full)
            if m:
                code = m.group(0).strip()
        # 二次清洗：行内混入的《…》规范名（如段尾粘连）
        full = re.sub(r"\s*《[^》]+》", "", full).strip()
        # 剔除段尾混入的下一页表头（如"编号 审图要点（供配电） 出处"）
        full = re.sub(r"\s*编号\s+审图(?:强条)?要点[（(][^）)]*[）)]\s*出处\s*$", "", full).strip()
        # 剔除段尾粘连的规范号（如"…装置。GB55015-2021"）
        full = re.sub(r"\s*(?:GB/T|GB|JGJ/T|JGJ|DBJ/T|DBJ|CJJ)\s?\d{2,5}(?:-\d{4})?\s*(?:\([^)]*\))?\s*$", "", full).strip()
        records.append((artno, code, full, major))
    return records

# 汇总三份txt的原文
pool = {}
for fn in TXT_FILES:
    recs = parse_txt(os.path.join(RAW_DIR, fn))
    for artno, code, full, major in recs:
        pool.setdefault(artno, []).append((code, full, major))
    print("解析", fn, "条文段", len(recs))

# 读技能库G号641条
gpath = os.path.join(SK, "强条条文库.csv")
grows = list(csv.DictReader(open(gpath, encoding="utf-8-sig")))
print("G号库", len(grows), "条")

# 读Q号留档(用户清单原文)做交叉校验——可选增强：Q号库被 gitignore，干净克隆时降级不崩
qpath = os.path.join(SK, "强条清单.csv")
qrows = {}
crosscheck = os.path.isfile(qpath)
if crosscheck:
    qrows = {r["库内编号"]: r for r in csv.DictReader(open(qpath, encoding="utf-8-sig"))}
else:
    print("[降级] 未找到 强条清单.csv（自备文件，不随仓库分发）：跳过Q号交叉校验，产物标注「未经交叉校验」")

def norm(s):
    return re.sub(r"\s+", "", s or "")

def first_ok(aug_text, q_text):
    """防同号不同款错配：仅当双方都指向"X应符合下列规定：N"且款号N不同时才判错配。
    Q号要点多为关键词摘要、首句措辞与逐字原文不同属正常，不据此降级。"""
    na, nq = norm(aug_text), norm(q_text)
    if not na or not nq:
        return True
    # 提取"应符合下列规定：N"的首个款号（Q号摘要常见形式）
    ma = re.search(r"应符合下列规定[：:]\s*(\d+)", na)
    mq = re.search(r"应符合下列规定[：:]\s*(\d+)", nq)
    if ma and mq and ma.group(1) != mq.group(1):
        return False  # 同条文号但首款号不同 -> 疑错配
    # 否则看是否有实质重叠（任一30字片段互含，或Q号要点整体是增补的子串）
    if len(nq) >= 8 and nq in na:
        return True
    if na[:30] == nq[:30] or na[:30] in nq or nq[:30] in na:
        return True
    # 关键词摘要与原文用词不同但语义同源：保守起见不判错配，标候选由人工核
    return True

out_rows = []
matched = 0
weak = 0
for r in grows:
    artno = (r.get("条文号", "") or "").strip()
    gcode = norm_code(r.get("规范号", ""))
    gmajor = (r.get("专业", "") or "").strip()
    full = ""
    src = ""
    status = "未匹配"
    tier = ""
    cands = pool.get(artno, [])
    # 优先同规范号+同专业
    for code, text, major in cands:
        if not text:
            continue
        if gcode and norm_code(code) == gcode:
            full = text
            src_name = {
                "供配电": "供配电.txt", "弱电智能化": "弱电.txt", "火灾自动报警": "火灾自动报警.txt",
                "照明／应急照明": "照明.txt", "防雷接地": "防雷接地.txt",
                "人防（专有部分）": "人防.txt", "节能绿建": "节能绿建.txt",
            }.get(major, "未知.txt")
            src = "00-网盘原文/" + src_name
            status = "规范号+条文号一致"
            matched += 1
            break
    strong_match = bool(full)  # 规范号+条文号一致才算强匹配
    if not full:
        # 放宽仅作候选：条文号一致但规范号无法确认——保留原文供人工核，但不提级
        for code, text, major in cands:
            if not text:
                continue
            if not code or not gcode:
                full = text
                src = "网盘原文（规范号未标注，候选待核）"
                status = "条文号一致/规范号待核(候选)"
                weak += 1
                break
    # 可信度（互斥，优先级 T6 已废止 > T5 截断 > T2 有原文 > T4 待核）
    # F 类已废止优先标 T6，禁止作现行依据——即使有逐字原文也不得提级为 T2。
    if r.get("收录分级") == "F" or r.get("条文核实状态") == "已废止":
        tier = "T6-已废止禁用"
    elif r.get("文本完整性") == "疑似截断/错配":
        tier = "T5-暂停引用"
    elif strong_match:
        # 交叉校验：与用户清单Q号要点首句不符 -> 疑同号不同款错配，降T5
        qid = (r.get("原库编号", "") or "").strip()
        qy = qrows.get(qid, {}).get("要点", "")
        if qy and not first_ok(full, qy):
            tier = "T5-疑似错配暂停引用"
        else:
            tier = "T2-用户汇编原文(非官方原书)"
    else:
        tier = "T4-待核原书"
    out_rows.append({
        "编号": r.get("编号", ""),
        "条文号": artno,
        "规范号": r.get("规范号", ""),
        "专业": gmajor,
        "原文全文": full.replace("\n", " "),
        "原文来源": src,
        "匹配状态": status + ("" if crosscheck else "；未经Q号交叉校验（自备清单未入库）"),
        "可信度T": tier,
        "原文本完整性": r.get("文本完整性", ""),
    })

_evidence.apply_augment_fixes(out_rows)

outp = os.path.join(SK, "强条条文库-原文增补.csv")
with open(outp, "w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(out_rows[0].keys()))
    w.writeheader()
    w.writerows(out_rows)

from collections import Counter
print("输出", outp)
print("匹配(规范号+条文号一致)", matched, "| 候选(规范号待核)", weak)
print("复核修正：原文不可用", len(_evidence.UNUSABLE_ORIGINAL),
      "| 串条截断", len(_evidence.ORIGINAL_TRIM_AFTER),
      "| 原文归属修正", len(_evidence.ORIGINAL_REPLACE))
print("可信度分布", dict(Counter(x["可信度T"] for x in out_rows)))
print("=== T2抽样 ===")
for x in out_rows:
    if x["可信度T"].startswith("T2"):
        print(" ", x["编号"], x["规范号"], x["条文号"], "|", len(x["原文全文"]), "字 |", x["原文全文"][:60])
        if x["编号"] > "G010":
            break
