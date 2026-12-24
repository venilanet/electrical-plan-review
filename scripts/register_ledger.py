#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图纸注册表 / 目录核对 / 图签核对 / 异常清单（阶段 2 · drawing-register 模块）。

把收到的全部图纸逐图框登记成唯一注册表，并核对「文件名 ↔ 图纸目录 ↔ 图签」三源：

输入 manifest（JSON）：
{
  "project": "项目名称",
  "items": [
    {"file_name": "3#电气.dwg", "source_file": "D:/.../3#电气.dwg", "discipline": "电气",
     "instances": "instances.json", "texts": "texts.json",
     "dno_layer": "PUB_TITLE", "frame_blocks": ["A1", "A3目录"]}
  ]
}

产出（--out 目录）：
- 图纸注册表.csv / .json（含完整图签字段；人名只存本地注册表）
- 目录核对表.csv
- 图签核对表.csv（签字栏只登记有/无/是否可识别，不含人名）
- 版本记录表.csv（版本号/日期/版次/日期逐行登记）
- 异常清单.csv（异常三态：确定异常 / 疑似异常 / 待人工；映射六态仅登记表用，不进正式意见单）
- 图纸目录图签四表.xlsx（四张 sheet：图纸注册表 / 目录核对表 / 图签核对表 / 异常清单）
- 图纸注册统计.json

口径（使用者 2026-12-24 核定）：目录与图签不一致时以图签为准，意见指向目录修正，不判图签错。

用法：
  python scripts/register_ledger.py build --manifest manifest.json --out outdir
  python scripts/register_ledger.py bench --registry 图纸注册表.csv --gold gold.csv --out metrics.json
  python scripts/register_ledger.py --self-test
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import sys
import tempfile
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import extract_titleblock as et  # noqa: E402
import plan_sheets as ps  # noqa: E402

ANOMALY_STATUS = ("确定异常", "疑似异常", "待人工")
STATUS_TO_SIX = {"确定异常": "FAIL", "疑似异常": "BLOCKED", "待人工": "BLOCKED"}
PREFIX_DISC = {
    "XF": "火灾自动报警",
    "RD": "弱电智能化",
    "DS": "供配电/照明",
    "FS": "防雷接地",
    "FL": "防雷接地",
    "RF": "人防",
    "ZP": "照明",
}
REG_FIELDS = [
    "drawing_id", "专业", "图号", "图名", "文件名", "来源文件", "图框序号", "坐标范围",
    "版本日期", "版次", "比例", "设计阶段", "工程名称", "子项名称", "建设单位",
    "设计号", "子项号", "审定", "审核/审定", "审核", "校审", "设计", "校对",
    "专业负责人", "项目负责人", "签字状态_审定", "签字状态_审核",
    "签字状态_项目负责人", "签字状态_专业负责人", "签字状态_校审", "签字状态_设计",
    "注册执业章", "模板类型", "字段抽取率", "字段来源", "版本记录表行数",
    "图框块", "图号来源", "图名来源", "状态", "源文件哈希",
]
DIR_FIELDS = [
    "目录页文件", "目录框序号", "目录序号", "目录图号", "目录图名", "目录图纸大小",
    "目录版次", "对应drawing_id", "图签图号", "图签图名", "核对结果", "异常编号", "备注",
]
# 图签核对表对外脱敏：六栏只写「有（可识别）/无/有（不可识别）」，不出现人名
SIGN_FIELDS = [
    "drawing_id", "文件名", "图框序号", "图号", "图名", "图号来源", "图名来源",
    "建设单位", "工程名称", "子项名称", "设计号", "子项号", "版次",
    "设计阶段", "日期", "比例",
    "签字状态_审定", "签字状态_审核", "签字状态_项目负责人",
    "签字状态_专业负责人", "签字状态_校审", "签字状态_设计",
    "注册执业章", "模板类型", "字段抽取率",
    "文件名图号", "文件名核对", "目录核对", "图签字段完整度", "核对结论",
]
VERSION_FIELDS = ("drawing_id", "图号") + et.VERSION_ROWS_FIELDS
# 全套一致性比对的六项身份字段（仅非空值参与，空缺不算不一致）
CONSISTENCY_FIELDS = ("建设单位", "工程名称", "设计号", "子项号", "设计阶段", "日期")
SIGN_SIX_STATES = tuple(f"签字状态_{k}" for k in et.SIGN_SIX)
ANOM_FIELDS = [
    "异常编号", "异常类型", "关联drawing_id", "图号", "图名", "文件名", "图框序号",
    "坐标或位置", "描述", "异常状态", "对应六态", "判定依据", "建议处置", "需人工复核",
]


def _norm_title(s: str) -> str:
    s = re.sub(r"\s+", "", s or "")
    return (s.replace("（", "(").replace("）", ")").replace("～", "~")
             .replace("－", "-").replace("—", "-").strip("。.;；,，"))


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _discipline(dno: str, fallback: str) -> str:
    s = (dno or "").upper()
    for pre in ("XF", "RD", "DS", "FL", "FS", "RF", "ZP"):
        if s.startswith(pre):
            return PREFIX_DISC.get(pre, fallback or "电气")
    return fallback or "电气"


def _filename_dno(file_name: str) -> str:
    """从文件名提取图号候选：仅大写字母开头（不改大小写，防 _t3 修订后缀误伤）；
    纯 2 位短 token（如 T3）不算，须带连字符或长度≥3。"""
    stem = Path(file_name).stem
    for m in re.finditer(r"(?<![A-Za-z0-9-])([A-Z]{1,4}[A-Z]?-?\d{1,3}(?:-\d{1,3})?)(?![A-Za-z0-9])", stem):
        tok = m.group(1)
        if len(tok) >= 3 or "-" in tok:
            return tok
    return ""


def parse_directory(frame: dict, texts: list[dict]) -> list[dict]:
    """从目录页图框解析目录条目（序号 / 图号 / 图名 / 图纸大小）。"""
    box = (float(frame["xmin"]), float(frame["ymin"]), float(frame["xmax"]), float(frame["ymax"]))
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    inside = et.texts_in_frame(box, texts)
    dnos = [t for t in inside
            if et.DNO_RE.fullmatch(t["text"].strip().upper())
            and not et.SIZE_RE.fullmatch(t["text"].strip().upper())]
    rows = []
    seen = set()
    for d in dnos:
        tol = max(1.2 * d["h"], 0.008 * h)
        cands = []
        for t in inside:
            if t is d or abs(t["cy"] - d["cy"]) > tol or t["cx"] <= d["cx"]:
                continue
            s = t["text"].strip()
            if not et.CJK_RE.search(s) or len(s) < 2:
                continue
            if t.get("layer") and t["layer"] == d.get("layer") and et.DNO_RE.fullmatch(s.upper()):
                continue
            dx = t["cx"] - d["cx"]
            if dx > 0.40 * w:
                continue
            if s in ("图纸大小", "图名", "备注", "序号"):
                continue
            cands.append((dx, t))
        if not cands:
            continue
        cands.sort(key=lambda a: a[0])
        title_obj = cands[0][1]
        title = title_obj["text"].strip()
        # 序号：同行左侧最近的 1~2 位数字
        seq = ""
        seq_cands = []
        for t in inside:
            if abs(t["cy"] - d["cy"]) <= tol and t["cx"] < d["cx"]:
                s = t["text"].strip()
                if re.fullmatch(r"\d{1,2}", s):
                    seq_cands.append((d["cx"] - t["cx"], s))
        if seq_cands:
            seq_cands.sort()
            seq = seq_cands[0][1]
        # 图纸大小：同行标题右侧的 A0~A4；版次：同行更右侧的短 Revision 码
        size = ""
        rev = ""
        for t in sorted([x for x in inside if abs(x["cy"] - d["cy"]) <= tol
                         and x["cx"] > title_obj["cx"]], key=lambda a: a["cx"]):
            s = t["text"].strip().upper()
            if re.fullmatch(r"A[0-4]", s):
                size = s
            elif size and not rev and re.fullmatch(r"(?:REV\.?\s*)?[A-Z0-9]{1,3}", s) and s != size:
                rev = s.replace("REV.", "").replace("REV", "").strip() or s
        key = (d["text"].strip().upper(), _norm_title(title))
        if key in seen:
            continue
        seen.add(key)
        rows.append({
            "目录序号": seq, "目录图号": d["text"].strip(), "目录图名": title,
            "目录图纸大小": size, "目录版次": rev,
            "行y": round(d["cy"]), "行x": round(d["cx"]), "行高": d["h"],
        })
    rows.sort(key=lambda r: (int(r["目录序号"]) if r["目录序号"].isdigit() else 999,
                             -r["行y"]))
    return rows


def build_registry(manifest: dict, base_dir: Path) -> dict:
    records: list[dict] = []
    directories: list[dict] = []
    version_rows: list[dict] = []
    file_stats: dict[str, dict] = {}
    seq = 0
    for item in manifest.get("items", []):
        file_name = item["file_name"]
        src = Path(item["source_file"])
        if not src.is_absolute():
            src = (base_dir / src).resolve()
        inst = Path(item["instances"])
        txtp = Path(item["texts"])
        if not inst.is_absolute():
            inst = base_dir / inst
        if not txtp.is_absolute():
            txtp = base_dir / txtp
        texts = et.load_texts(txtp)
        tx_plan = [{"x": t["cx"], "y": t["cy"], "text": t["text"], "layer": t["layer"],
                    "height": t["h"]} for t in texts]
        ins = ps.load_instances(inst)
        blocks = item.get("frame_blocks")
        if blocks:
            blocks = tuple(blocks)
        else:
            blocks = tuple(dict.fromkeys(list(ps.auto_frame_blocks(ins)) + list(ps.FRAME_BLOCKS_DEFAULT)))
        # 可选：上游已用文字锚点重建可靠图框清单（如 plan_sheets_text.py）时直接采用，
        # 避免非标准图签层导致 ps.extract 漏图号/重复双框；缺省仍走原 ps.extract。
        frames_csv = item.get("frames_csv")
        if frames_csv:
            fp = Path(frames_csv)
            if not fp.is_absolute():
                fp = base_dir / fp
            with fp.open(encoding="utf-8-sig", newline="") as f:
                frames = list(csv.DictReader(f))
        else:
            frames = ps.extract(ins, tx_plan, blocks, item.get("dno_layer", "E-文字"))
        sha = item.get("sha256") or (_sha256(src) if src.is_file() else "")
        file_dno = _filename_dno(file_name)
        disc_fallback = item.get("discipline", "电气")
        file_stats[file_name] = {"图框数": len(frames), "目录页数": 0, "图号缺失": 0, "图名缺失": 0}
        for idx, fr in enumerate(frames, 1):
            fields = et.extract_frame(fr, texts, dno_fallback=str(fr.get("图号") or ""),
                                      instances=ins)
            seq += 1
            did = f"D{seq:03d}"
            dno = fields.get("图号", "").strip()
            title = fields.get("图名", "").strip()
            bbox = f"{round(float(fr['xmin']))},{round(float(fr['ymin']))},{round(float(fr['xmax']))},{round(float(fr['ymax']))}"
            box = tuple(float(fr[k]) for k in ("xmin", "ymin", "xmax", "ymax"))
            attrs, _ = et.match_titleblock_attrs(ins, box)
            vrows = et.extract_version_rows(attrs, did, dno)
            version_rows.extend(vrows)
            rec = {
                "drawing_id": did,
                "专业": _discipline(dno, disc_fallback),
                "图号": dno,
                "图名": title,
                "文件名": file_name,
                "来源文件": str(src).replace("\\", "/"),
                "图框序号": idx,
                "坐标范围": bbox,
                "版本日期": fields.get("日期", ""),
                "版次": fields.get("版次", ""),
                "比例": fields.get("比例", ""),
                "设计阶段": fields.get("设计阶段", ""),
                "工程名称": fields.get("工程名称", ""),
                "子项名称": fields.get("子项名称", ""),
                "建设单位": fields.get("建设单位", ""),
                "设计号": fields.get("设计号", ""),
                "子项号": fields.get("子项号", ""),
                "审定": fields.get("审定", ""),
                "审核/审定": fields.get("审核", ""),
                "审核": fields.get("审核", ""),
                "校审": fields.get("校审", ""),
                "设计": fields.get("设计", ""),
                "校对": fields.get("校对", ""),
                "专业负责人": fields.get("专业负责人", ""),
                "项目负责人": fields.get("项目负责人", ""),
                "注册执业章": fields.get("注册执业章", ""),
                "模板类型": fields.get("模板类型", ""),
                "字段抽取率": fields.get("字段抽取率", ""),
                "字段来源": fields.get("字段来源", ""),
                "版本记录表行数": len(vrows),
                "_version_rows": vrows,
                "_frame_texts": et.texts_in_frame(box, texts),
                "图框块": fr.get("图框块", ""),
                "图号来源": next((p.split("=", 1)[1] for p in fields.get("字段来源", "").split("；") if p.startswith("图号=")), ""),
                "图名来源": next((p.split("=", 1)[1] for p in fields.get("字段来源", "").split("；") if p.startswith("图名=")), ""),
                "状态": "已登记",
                "源文件哈希": sha,
                "_file_dno": file_dno,
                "_frame": fr,
            }
            for k in SIGN_SIX_STATES:
                rec[k] = fields.get(k, "")
            if not dno:
                rec["状态"] = "待人工"
                file_stats[file_name]["图号缺失"] += 1
            if not title:
                rec["状态"] = "待人工"
                file_stats[file_name]["图名缺失"] += 1
            records.append(rec)
            if "目录" in title:
                dir_rows = parse_directory(fr, texts)
                if dir_rows:
                    file_stats[file_name]["目录页数"] += 1
                    directories.append({
                        "file": file_name, "frame_seq": idx, "drawing_id": rec["drawing_id"],
                        "图号": dno, "图名": title, "bbox": bbox, "rows": dir_rows,
                    })
    return {"records": records, "directories": directories,
            "version_rows": version_rows, "file_stats": file_stats}


def _date_tuple(s: str) -> tuple[int, int, int] | None:
    m = re.search(r"(20\d{2})\s*[.\-/年]\s*(\d{1,2})(?:\s*[.\-/月]\s*(\d{1,2}))?", str(s or ""))
    if not m:
        return None
    try:
        return int(m.group(1)), int(m.group(2)), int(m.group(3) or 1)
    except ValueError:
        return None


def _date_later_than(s: str, ref) -> bool:
    t = _date_tuple(s)
    if t is None:
        return False
    if (t[0], t[1]) > (ref.year, ref.month):
        return True
    if (t[0], t[1]) == (ref.year, ref.month) and t[2] > ref.day:
        return True
    return False


def check_titleblock_extended(records: list[dict], directories: list[dict],
                              add_anom, review_date=None) -> None:
    """阶段 2 图签扩展核对（异常三态，均不进正式意见单自动判 FAIL）。

    1. 全套一致性：建设单位/工程名称/设计号/子项号/设计阶段/日期逐图比对
    2. 版次与版本记录表、目录版次比对；版次空缺标疑似
    3. 签字栏完整性：六栏缺签标待人工；注册/执业章有无只登记
    4. 日期合理性：晚于审图日期、与版本记录矛盾标疑似
    5. 设计阶段与图纸内容匹配：装修阶段含主体结构预埋内容标疑似
    """
    if review_date is None:
        from datetime import date as _date
        review_date = _date.today()

    # 1) 全套一致性：逐字段取众数作基准，仅非空值参与（空缺不互判一致/不一致）
    for field in CONSISTENCY_FIELDS:
        rk = "版本日期" if field == "日期" else field
        vals = [(r.get(rk) or "").strip() for r in records if (r.get(rk) or "").strip()]
        if len(set(vals)) < 2:
            continue
        base = Counter(vals).most_common(1)[0][0]
        dist = "；".join(f"{k}×{n}" for k, n in Counter(vals).most_common())
        for r in records:
            v = (r.get(rk) or "").strip()
            if v and v != base:
                # MUSE 2026-12-24 审查：分批出图/局部改版常见，全套日期不同降为疑似并输出分布
                is_date = field == "日期"
                add_anom("全套图签字段不一致", "疑似异常" if is_date else "确定异常",
                         f"{field}「{v}」≠ 全套基准「{base}」（全套分布：{dist}）" if is_date
                         else f"{field}「{v}」≠ 全套基准「{base}」",
                         f"全套 {field} 逐图比对不一致（众数基准，坐标见图签所在图框）",
                         r, suggest="人工确认是否分批出图/局部改版；核对是否拿错版本" if is_date
                         else "核对是否拿错版本/改图未同步全套图签")

    dir_rev: dict[str, str] = {}
    for d in directories:
        for row in d["rows"]:
            if row.get("目录版次"):
                dir_rev[row["目录图号"].upper()] = row["目录版次"]

    for r in records:
        vr = r.get("_version_rows") or []
        last = vr[-1] if vr else {}
        rev = (r.get("版次") or "").strip()
        rev_last = (last.get("版次") or "").strip()

        # 2) 版次空缺 / 冲突
        if not rev and not rev_last:
            add_anom("版次空缺", "疑似异常",
                     "图签版次与版本记录表均未填写，版次无法闭环核对",
                     "版次（REV）与版本记录表比对缺一源", r,
                     suggest="人工确认是否首次出图及版次编号")
        elif rev and rev_last and rev != rev_last:
            add_anom("版次与版本记录表冲突", "确定异常",
                     f"图签版次「{rev}」≠ 版本记录表末行版次「{rev_last}」",
                     "版次与版本记录表末行不一致", r,
                     suggest="核对版本记录表是否漏登本版或图签版次填错")
        d_rev = dir_rev.get((r.get("图号") or "").upper(), "")
        if d_rev and rev and d_rev != rev:
            add_anom("版次与目录版次不一致", "疑似异常",
                     f"目录版次「{d_rev}」≠ 图签版次「{rev}」",
                     "目录与图签版次不一致", r,
                     suggest="核对目录是否未随改版更新")

        # 3) 签字栏完整性（六栏缺签标待人工，不自动判 FAIL；注册/执业章只登记不进异常）
        missing = [k for k in et.SIGN_SIX
                   if (r.get(f"签字状态_{k}") or "") != et.SIGN_STATUS]
        if missing:
            states = "、".join(f"{k}={r.get(f'签字状态_{k}') or '未登记'}" for k in missing)
            add_anom("签字栏缺签", "待人工",
                     f"六栏签字中 {len(missing)} 栏非「有（可识别）」：{states}",
                     "电子图未签与出图未签区分不了，不自动判 FAIL", r,
                     suggest="人工核纸质出图签字及注册/执业章（人名仅存本地注册表）")

        # 4) 日期合理性
        dt = (r.get("版本日期") or "").strip()
        if _date_later_than(dt, review_date):
            add_anom("日期晚于审图日期", "疑似异常",
                     f"图签日期「{dt}」晚于审图日期 {review_date.isoformat()}",
                     "日期合理性核对", r, suggest="人工核对出图日期与审图日期")
        vr_date = (last.get("日期_版日") or last.get("日期") or "").strip()
        if dt and vr_date and _date_tuple(dt) and _date_tuple(vr_date) \
                and _date_tuple(dt)[:2] != _date_tuple(vr_date)[:2]:
            add_anom("日期与版本记录矛盾", "疑似异常",
                     f"图签日期「{dt}」与版本记录表末行日期「{vr_date}」年月不一致",
                     "日期与版本记录表比对", r, suggest="人工核对版本记录表与图签日期")

        # 5) 设计阶段与图纸内容匹配
        stage = (r.get("设计阶段") or "").strip()
        if "装修" in stage:
            txt = " ".join((t.get("text") or "") for t in (r.get("_frame_texts") or []))
            kw = [k for k in ("主体结构预埋", "基础接地", "桩基", "承台",
                              "柱内主筋", "剪力墙", "结构钢筋", "预留预埋") if k in txt]
            if kw:
                add_anom("设计阶段与图纸内容疑似不符", "疑似异常",
                         f"设计阶段标「{stage}」但图内含主体结构预埋内容：{'、'.join(kw)}",
                         "装修阶段与主体结构预埋内容匹配核对", r,
                         suggest="交人工核对设计阶段与施工范围是否一致")


def check_consistency(records: list[dict], directories: list[dict],
                      review_date=None) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """三源一致性核对 + 图签扩展核对。返回 (目录核对表, 图签核对表, 异常清单, 逐记录核对状态)。"""
    anomalies: list[dict] = []
    by_dno: dict[str, list[dict]] = defaultdict(list)
    for r in records:
        if r["图号"]:
            by_dno[r["图号"].upper()].append(r)

    def add_anom(typ: str, status: str, desc: str, basis: str, rec: dict | None = None,
                 pos: str = "", suggest: str = "", related: str = "") -> str:
        aid = f"EX-{len(anomalies) + 1:03d}"
        anomalies.append({
            "异常编号": aid, "异常类型": typ,
            "关联drawing_id": related or (rec["drawing_id"] if rec else ""),
            "图号": rec["图号"] if rec else "", "图名": rec["图名"] if rec else "",
            "文件名": rec["文件名"] if rec else "",
            "图框序号": rec["图框序号"] if rec else "",
            "坐标或位置": pos or (rec["坐标范围"] if rec else ""),
            "描述": desc, "异常状态": status, "对应六态": STATUS_TO_SIX[status],
            "判定依据": basis,
            "建议处置": suggest or ("人工确认" if status != "确定异常" else "出图前更正/补图并复核"),
            "需人工复核": "是",
        })
        return aid

    # 1) 关键字段缺失（待人工）
    for r in records:
        if not r["图号"]:
            add_anom("图号缺失", "待人工", "图签未抽取到图号（可能在非标准位置或为非常规图框）",
                     "图签图号字段为空，无法做三源核对", r, suggest="人工放大图签区核对图号")
            r["状态"] = "待人工"
        if not r["图名"]:
            add_anom("图名缺失", "待人工", "图签未抽取到图名",
                     "图签图名字段为空", r, suggest="人工放大图签区核对图名")
            r["状态"] = "待人工"

    # 2) 重号 / 版本冲突 / 重复归档
    for dno, recs in by_dno.items():
        if len(recs) < 2:
            continue
        titles = {_norm_title(r["图名"]) for r in recs}
        dates = {r["版本日期"].strip() for r in recs if r["版本日期"].strip()}
        coords = "；".join(f"{r['drawing_id']}@{r['坐标范围']}" for r in recs)
        if len(dates) > 1:
            add_anom("重号/版本冲突", "确定异常",
                     f"图号 {dno} 出现 {len(recs)} 次，版本日期不一致：{sorted(dates)}",
                     "同图号多图框且版本日期不同，版本冲突不得混审",
                     recs[0], pos=coords, related=",".join(r["drawing_id"] for r in recs),
                     suggest="确认有效版本；旧版归档，不得混合审查")
            for r in recs:
                r["状态"] = "异常"
        elif len(titles) > 1:
            add_anom("重号（图号相同图名不同）", "确定异常",
                     f"图号 {dno} 出现 {len(recs)} 次，图名不一致：{sorted(titles)}",
                     "同图号多图框且图名不同", recs[0], pos=coords,
                     related=",".join(r["drawing_id"] for r in recs))
            for r in recs:
                r["状态"] = "异常"
        else:
            add_anom("重复归档（疑似）", "疑似异常",
                     f"图号 {dno} 同图名同日期出现 {len(recs)} 次",
                     "同图号同图名多图框，可能重复归档或重复出图", recs[0], pos=coords,
                     related=",".join(r["drawing_id"] for r in recs),
                     suggest="人工确认是否重复归档")
            for r in recs:
                r["状态"] = "待人工"

    # 3) 文件名 ↔ 图签
    file_dno_map: dict[str, str] = {}
    for r in records:
        if r["_file_dno"]:
            file_dno_map[r["文件名"]] = r["_file_dno"]
    per_record_filecheck: dict[str, tuple[str, str]] = {}
    for r in records:
        fd = r["_file_dno"]
        if not fd:
            per_record_filecheck[r["drawing_id"]] = ("", "不适用（文件名不含图号）")
            continue
        if r["图号"] and fd.upper() != r["图号"].upper():
            aid = add_anom("文件名与图签图号不一致", "确定异常",
                           f"文件名图号 {fd} ≠ 图签图号 {r['图号']}",
                           "文件名与图签图号不一致", r,
                           suggest="确认是否改图未改名或归档错位")
            per_record_filecheck[r["drawing_id"]] = (fd, f"不一致（{aid}）")
            r["状态"] = "异常"
        elif r["图号"]:
            per_record_filecheck[r["drawing_id"]] = (fd, "一致")
        else:
            per_record_filecheck[r["drawing_id"]] = (fd, "待人工（图签无图号）")

    # 4) 图纸目录 ↔ 图签
    dir_table: list[dict] = []
    rec_dir_status: dict[str, tuple[str, str]] = {}  # drawing_id -> (result, anomaly_id)
    if directories:
        for d in directories:
            for row in d["rows"]:
                match = by_dno.get(row["目录图号"].upper(), [])
                aid = ""
                if not match:
                    result = "目录有_图签无（缺页/缺号）"
                    aid = add_anom("目录有_图签无", "确定异常",
                                   f"目录第 {row['目录序号'] or '?'} 行列 {row['目录图号']}「{row['目录图名']}」，已收图纸中无此图号图签",
                                   "图纸目录有条目但注册表无对应图签",
                                   None,
                                   pos=f"目录页 {d['file']} 框{d['frame_seq']} 行y={row['行y']}",
                                   suggest="核对是否漏收该图/目录是否旧版")
                    dir_table.append({
                        "目录页文件": d["file"], "目录框序号": d["frame_seq"],
                        "目录序号": row["目录序号"], "目录图号": row["目录图号"],
                        "目录图名": row["目录图名"], "目录图纸大小": row["目录图纸大小"],
                        "目录版次": row.get("目录版次", ""),
                        "对应drawing_id": "", "图签图号": "", "图签图名": "",
                        "核对结果": result, "异常编号": aid,
                        "备注": "目录行坐标见异常清单",
                    })
                    continue
                rec = match[0]
                t_dir, t_tb = _norm_title(row["目录图名"]), _norm_title(rec["图名"])
                if t_dir == t_tb:
                    result = "一致"
                else:
                    ratio = SequenceMatcher(None, t_dir, t_tb).ratio()
                    if ratio >= 0.60:
                        result = "疑似不一致（图名表述差异）"
                        aid = add_anom("目录图名与图签图名不一致（疑似）", "疑似异常",
                                       f"目录「{row['目录图名']}」≠ 图签「{rec['图名']}」（相似度 {ratio:.2f}）",
                                       "目录与图签图名文字不一致（相似度≥0.60，可能为简称/排版差异）",
                                       rec, pos=f"{rec['坐标范围']}；目录页 {d['file']} 框{d['frame_seq']} 行y={row['行y']}",
                                       suggest="人工核对目录与图签图名；以现行图签为准，意见指向目录修正，不判图签错（使用者2026-12-24核定）")
                    else:
                        result = "不一致（图名）"
                        aid = add_anom("目录图名与图签图名不一致", "确定异常",
                                       f"目录「{row['目录图名']}」≠ 图签「{rec['图名']}」（相似度 {ratio:.2f}）",
                                       "目录与图签图名文字明显不一致",
                                       rec, pos=f"{rec['坐标范围']}；目录页 {d['file']} 框{d['frame_seq']} 行y={row['行y']}",
                                       suggest="按目录未随改图更新处理，意见指向目录修正，不判图签错（使用者2026-12-24核定）")
                if aid:
                    rec_dir_status[rec["drawing_id"]] = (result, aid)
                    if "确定异常" in anomalies[-1]["异常状态"]:
                        rec["状态"] = "异常"
                else:
                    rec_dir_status[rec["drawing_id"]] = (result, "")
                dir_table.append({
                    "目录页文件": d["file"], "目录框序号": d["frame_seq"],
                    "目录序号": row["目录序号"], "目录图号": row["目录图号"],
                    "目录图名": row["目录图名"], "目录图纸大小": row["目录图纸大小"],
                    "对应drawing_id": rec["drawing_id"], "图签图号": rec["图号"],
                    "图签图名": rec["图名"], "核对结果": result, "异常编号": aid,
                    "备注": "",
                })
        listed = {row["目录图号"].upper() for d in directories for row in d["rows"]}
        for r in records:
            if r["图号"] and r["图号"].upper() not in listed:
                aid = add_anom("图签有_目录无", "确定异常",
                               f"已收图签 {r['图号']}「{r['图名']}」未出现在图纸目录中",
                               "注册表有图框/图签，但目录页无该图号条目", r,
                               suggest="核对目录是否漏列/旧版或该图是否应作废")
                r["状态"] = "异常"
                rec_dir_status.setdefault(r["drawing_id"], ("图签有_目录无", aid))
    else:
        add_anom("无图纸目录页", "待人工",
                 "本次资料未见图纸目录页，目录↔图签核对不可做（不判 FAIL）",
                 "目录页缺失：三源核对缺一源", None,
                 pos="—", suggest="向设计索取图纸目录页后重跑")

    # 5) 图签扩展核对（异常三态，不进正式意见单自动判 FAIL）
    check_titleblock_extended(records, directories, add_anom, review_date=review_date)

    # 6) 图签核对表（脱敏：只写六栏签字状态，不含人名）
    sign_table: list[dict] = []
    check_fields = ["建设单位", "工程名称", "子项名称", "设计号", "子项号",
                    "版次", "设计阶段", "日期"] + list(SIGN_SIX_STATES)
    for r in records:
        filled = sum(1 for k in check_fields if (r.get(k) or "").strip())
        fd, fchk = per_record_filecheck.get(r["drawing_id"], ("", ""))
        dres = rec_dir_status.get(r["drawing_id"], ("未列目录" if directories else "待人工（无目录页）", ""))
        # 目录核对结果优先取目录表；图签有_目录无 也在此反映
        consumed_anoms = [a["异常编号"] for a in anomalies if r["drawing_id"] in (a["关联drawing_id"] or "")]
        conclusion_parts = []
        if r["状态"] == "已登记" and not consumed_anoms:
            conclusion_parts.append("已登记")
        else:
            conclusion_parts.append(r["状态"])
        if consumed_anoms:
            conclusion_parts.append("关联异常：" + ",".join(consumed_anoms))
        row = {
            "drawing_id": r["drawing_id"], "文件名": r["文件名"], "图框序号": r["图框序号"],
            "图号": r["图号"], "图名": r["图名"], "图号来源": r["图号来源"], "图名来源": r["图名来源"],
            "建设单位": r["建设单位"], "工程名称": r["工程名称"], "子项名称": r["子项名称"],
            "设计号": r["设计号"], "子项号": r["子项号"], "版次": r["版次"],
            "设计阶段": r["设计阶段"], "日期": r["版本日期"], "比例": r["比例"],
            "注册执业章": r.get("注册执业章", ""),
            "模板类型": r.get("模板类型", ""), "字段抽取率": r.get("字段抽取率", ""),
            "文件名图号": fd, "文件名核对": fchk,
            "目录核对": dres[0] + (f"（{dres[1]}）" if dres[1] else ""),
            "图签字段完整度": f"{filled}/{len(check_fields)}（子项按项目阶段裁剪、签名栏只查有无与可识别）",
            "核对结论": "；".join(conclusion_parts),
        }
        for k in SIGN_SIX_STATES:
            row[k] = r.get(k, "")
        sign_table.append(row)
    return dir_table, sign_table, anomalies, []


def write_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})


def _style_sheet(ws, headers: list[str]) -> None:
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    thin = Side(style="thin", color="B0B7C3")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    header_fill = PatternFill("solid", fgColor="1F3A5F")
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF", size=10)
        c.fill = header_fill
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = border
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical="top", wrap_text=True)
            c.border = border
            c.font = Font(size=9)
    widths = {"A": 10, "B": 22, "C": 10, "D": 26, "E": 26, "F": 20, "G": 28, "H": 32,
              "I": 18, "J": 18, "K": 18, "L": 28, "M": 26, "N": 22, "O": 14}
    for col, wd in widths.items():
        ws.column_dimensions[col].width = wd
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions


def write_xlsx(path: Path, sheets: list[tuple[str, list[str], list[dict]]]) -> None:
    try:
        import openpyxl
    except ImportError:
        raise SystemExit("缺少依赖 openpyxl；请先 pip install -r requirements.txt")
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    for name, fields, rows in sheets:
        ws = wb.create_sheet(name)
        ws.append(fields)
        for r in rows:
            ws.append([r.get(k, "") for k in fields])
        _style_sheet(ws, fields)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(path))
    # 回读校验
    rb = openpyxl.load_workbook(str(path), data_only=True)
    assert rb.sheetnames == [s[0] for s in sheets], rb.sheetnames
    for name, fields, rows in sheets:
        ws = rb[name]
        assert ws.max_row == len(rows) + 1, (name, ws.max_row, len(rows))
        assert ws.max_column == len(fields), (name, ws.max_column, len(fields))


def build(manifest_path: Path, out_dir: Path) -> dict:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    base_dir = manifest_path.parent
    built = build_registry(manifest, base_dir)
    records = built["records"]
    rev_date = manifest.get("review_date")
    if isinstance(rev_date, str) and rev_date.strip():
        from datetime import date as _date
        rev_date = _date.fromisoformat(rev_date.strip()[:10])
    else:
        rev_date = None
    dir_table, sign_table, anomalies, _ = check_consistency(
        records, built["directories"], review_date=rev_date)
    out_dir.mkdir(parents=True, exist_ok=True)
    reg_rows = [{k: r.get(k, "") for k in REG_FIELDS} for r in records]
    write_csv(out_dir / "图纸注册表.csv", REG_FIELDS, reg_rows)
    (out_dir / "图纸注册表.json").write_text(json.dumps(reg_rows, ensure_ascii=False, indent=1), encoding="utf-8")
    write_csv(out_dir / "目录核对表.csv", DIR_FIELDS, dir_table)
    write_csv(out_dir / "图签核对表.csv", SIGN_FIELDS, sign_table)
    write_csv(out_dir / "版本记录表.csv", VERSION_FIELDS, built["version_rows"])
    write_csv(out_dir / "异常清单.csv", ANOM_FIELDS, anomalies)
    write_xlsx(out_dir / "图纸目录图签四表.xlsx", [
        ("图纸注册表", REG_FIELDS, reg_rows),
        ("目录核对表", DIR_FIELDS, dir_table),
        ("图签核对表", SIGN_FIELDS, sign_table),
        ("异常清单", ANOM_FIELDS, anomalies),
    ])
    a_status = Counter(a["异常状态"] for a in anomalies)
    a_type = Counter(a["异常类型"] for a in anomalies)
    stats = {
        "项目": manifest.get("project", ""),
        "文件数": len(manifest.get("items", [])),
        "图框识别数": len(records),
        "图号已抽取": sum(1 for r in records if r["图号"]),
        "图名已抽取": sum(1 for r in records if r["图名"]),
        "图号抽取率": round(sum(1 for r in records if r["图号"]) / len(records), 4) if records else 0,
        "图名抽取率": round(sum(1 for r in records if r["图名"]) / len(records), 4) if records else 0,
        "目录页数": len(built["directories"]),
        "目录条目数": len([r for d in built["directories"] for r in d["rows"]]),
        "目录核对行数": len(dir_table),
        "异常总数": len(anomalies),
        "异常状态分布": {k: a_status.get(k, 0) for k in ANOMALY_STATUS},
        "异常类型分布": dict(a_type),
        "状态分布": dict(Counter(r["状态"] for r in records)),
        "字段填充数": {f: sum(1 for r in records
                            if (r.get("版本日期" if f == "日期" else f) or "").strip())
                       for f in ("建设单位", "工程名称", "子项名称", "图名", "设计号", "子项号",
                                 "图号", "版次", "设计阶段", "日期", "比例",
                                 "审定", "审核", "项目负责人", "专业负责人", "校审", "设计")},
        "签字状态分布": {k: sum(1 for r in records if (r.get(k) or "").strip() == et.SIGN_STATUS)
                         for k in SIGN_SIX_STATES},
        "注册执业章登记数": sum(1 for r in records if (r.get("注册执业章") or "").strip() == et.SIGN_STATUS),
        "模板类型分布": dict(Counter(r.get("模板类型") or "未识别" for r in records)),
        "版本记录表行数": len(built["version_rows"]),
        "按文件": built["file_stats"],
    }
    (out_dir / "图纸注册统计.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    return stats


def bench(registry: Path, gold: Path, out: Path) -> dict:
    reg = {}
    with registry.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            reg[(r["文件名"], str(r["图框序号"]))] = r
    mismatches, total = [], 0
    dno_ok = title_ok = dno_has = title_has = 0
    with gold.open(encoding="utf-8-sig", newline="") as f:
        for g in csv.DictReader(f):
            total += 1
            key = (g["文件名"], str(g["图框序号"]))
            r = reg.get(key)
            if not r:
                mismatches.append({"key": key, "reason": "注册表无此图框"})
                continue
            if r.get("图号", "").strip():
                dno_has += 1
            if r.get("图名", "").strip():
                title_has += 1
            if (r.get("图号", "").strip().upper() == g["图号"].strip().upper()):
                dno_ok += 1
            else:
                mismatches.append({"key": key, "field": "图号", "expected": g["图号"],
                                   "got": r.get("图号", ""), "坐标范围": r.get("坐标范围", "")})
            if _norm_title(r.get("图名", "")) == _norm_title(g["图名"]):
                title_ok += 1
            else:
                mismatches.append({"key": key, "field": "图名", "expected": g["图名"],
                                   "got": r.get("图名", ""), "坐标范围": r.get("坐标范围", "")})
    res = {
        "样本数": total,
        "图号正确识别数": dno_ok,
        "图名正确识别数": title_ok,
        "图号准确率": round(dno_ok / total, 4) if total else 0,
        "图名准确率": round(title_ok / total, 4) if total else 0,
        "图号抽取率": round(dno_has / total, 4) if total else 0,
        "图名抽取率": round(title_has / total, 4) if total else 0,
        "错误数": len(mismatches),
        "错误明细": mismatches,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


# ---------------------------------------------------------------- 自测
def _write_fixture(root: Path, kind: str) -> Path:
    """构造合成夹具：baseline（无异常）与 injected（改名/缺号/版本冲突）。"""
    root.mkdir(parents=True, exist_ok=True)

    def frame_texts(base_x: float, dno: str, title: str, date: str = "") -> list[dict]:
        # 每框底部右侧图签：图号 + 图名（图号上方）；可选日期（图号下方同列）
        y_dno = 5000.0
        items = [
            {"text": title, "layer": "PUB_TITLE", "bbox": [base_x + 22000, y_dno + 2600, base_x + 46000, y_dno + 3200]},
            {"text": dno, "layer": "PUB_TITLE", "bbox": [base_x + 30000, y_dno, base_x + 34000, y_dno + 600]},
        ]
        if date:
            items.append({"text": date, "layer": "PUB_TITLE",
                          "bbox": [base_x + 33000, y_dno - 300, base_x + 38000, y_dno + 300]})
        return items

    # 目录页框：一行一个条目（序号 / 图号 / 图名）
    def dir_texts(rows: list[tuple[str, str, str]], dno: str = "DS-00", title: str = "配电图纸目录") -> list[dict]:
        out = []
        for i, (dn, ti, sz) in enumerate(rows):
            y = 62000 - i * 3000
            out += [
                {"text": f"{i + 1:02d}", "layer": "PUB_TEXT", "bbox": [4000, y, 4700, y + 400]},
                {"text": dn, "layer": "MULU", "bbox": [11000, y, 15000, y + 400]},
                {"text": ti, "layer": "MULU", "bbox": [22000, y, 52000, y + 400]},
                {"text": sz, "layer": "MULU", "bbox": [62000, y, 65000, y + 400]},
            ]
        out += frame_texts(0, dno, title)
        # 目录页图签放右上角（与目录表区分）
        for t in out[-2:]:
            t["bbox"] = [t["bbox"][0] + 55000, t["bbox"][1] + 8000, t["bbox"][2] + 55000, t["bbox"][3] + 8000]
        return out

    def write_file(name: str, fname: str, frames: list[dict], attrs: dict | None = None) -> None:
        inst_path = root / f"{name}-inst.json"
        txt_path = root / f"{name}-text.json"
        inst_path.write_text(json.dumps({"instances": frames}, ensure_ascii=False), encoding="utf-8")
        txt_path.write_text(json.dumps({"entities": [t for f in frames for t in f["_texts"]]}, ensure_ascii=False),
                            encoding="utf-8")
        (root / fname).write_text("mock dwg", encoding="utf-8")
        (root / f"{name}-inst.json").write_text(json.dumps({"instances": [
            {"block_name": "A1", "insert_handle_path": ["1"], "bbox": f["bbox"],
             **({"attribs": dict(attrs, 图号=f.get("_dno", ""), 图名=f.get("_title", ""))} if attrs else {})}
            for f in frames
        ]}, ensure_ascii=False), encoding="utf-8")

    # 文件1：目录
    attrs = None
    if kind == "baseline":
        rows = [("DS-00", "配电图纸目录", "A3"), ("DS-01", "首层电气平面图", "A1")]
        attrs = {
            "建设单位": "测试建设单位", "工程名称": "测试工程", "子项名称": "1#",
            "设计号": "26-01", "子项号": "01-S", "版次": "A", "图别": "电气施工图",
            "设计日期": "2024.06", "审定": "甲", "审核": "乙", "项目负责人": "丙",
            "专业负责人": "丁", "校审": "戊", "设计": "己", "版日01": "2024.06",
        }
    else:
        rows = [("DS-00", "配电图纸目录", "A3"), ("DS-01", "首层电气平面图", "A1"),
                ("DS-03", "三层电气平面图", "A1")]  # DS-03 无图签 → 缺号
    d_texts = dir_texts(rows)
    write_file("dir", "目录.dwg",
               [{"bbox": [0, 0, 100000, 70000], "_texts": d_texts,
                 "_dno": "DS-00", "_title": "配电图纸目录"}], attrs=attrs)
    # 文件2：平面（文件名带图号）
    fname2 = "DS-01_首层平面.dwg" if kind == "baseline" else "DS-02_首层平面.dwg"  # injected：改名 → 文件名≠图签
    t1 = frame_texts(0, "DS-01", "首层电气平面图", "2024.06")
    frames2 = [{"bbox": [0, 0, 100000, 70000], "_texts": t1,
                "_dno": "DS-01", "_title": "首层电气平面图"}]
    if kind == "injected":
        # 同图号不同日期 → 版本冲突
        t2 = frame_texts(0, "DS-01", "首层电气平面图", "2024.07")
        for t in t2:
            t["bbox"] = [t["bbox"][0], t["bbox"][1] + 90000, t["bbox"][2], t["bbox"][3] + 90000]
        frames2.append({"bbox": [0, 90000, 100000, 160000], "_texts": t2})
    write_file("plan", fname2, frames2, attrs=attrs)
    manifest = {
        "project": f"selftest-{kind}",
        "items": [
            {"file_name": "目录.dwg", "source_file": "目录.dwg", "discipline": "电气",
             "instances": "dir-inst.json", "texts": "dir-text.json",
             "dno_layer": "PUB_TITLE", "frame_blocks": ["A1"]},
            {"file_name": fname2, "source_file": fname2, "discipline": "电气",
             "instances": "plan-inst.json", "texts": "plan-text.json",
             "dno_layer": "PUB_TITLE", "frame_blocks": ["A1"]},
        ],
    }
    mp = root / "manifest.json"
    mp.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return mp


def self_test() -> int:
    failures = 0
    with tempfile.TemporaryDirectory() as td:
        t = Path(td)
        # 基线：无异常
        mp = _write_fixture(t / "base", "baseline")
        st = build(mp, t / "base-out")
        ok = st["图框识别数"] == 2 and st["异常总数"] == 0 and st["目录条目数"] == 2
        print(f"[{'PASS' if ok else 'FAIL'}] 正例·基线无异常（图框 {st['图框识别数']} / 目录条目 {st['目录条目数']} / 异常 {st['异常总数']}）")
        if not ok:
            print("   ", st)
            failures += 1
        # 注入：改名 / 缺号 / 版本冲突
        mp2 = _write_fixture(t / "inj", "injected")
        st2 = build(mp2, t / "inj-out")
        types = st2["异常类型分布"]
        checks = [
            ("缺号（目录有_图签无）检出", any("目录有_图签无" in k for k in types)),
            ("改名（文件名与图签图号不一致）检出", any("文件名与图签图号不一致" in k for k in types)),
            ("版本冲突检出", any("版本冲突" in k for k in types)),
            ("疑似/待人工不映射 FAIL", all(a["对应六态"] == "BLOCKED" or a["异常状态"] == "确定异常"
                                     for a in list(csv.DictReader((t / "inj-out" / "异常清单.csv").open(encoding="utf-8-sig"))))),
            ("xlsx 四表回读一致", (t / "inj-out" / "图纸目录图签四表.xlsx").is_file()),
        ]
        for name, ok in checks:
            print(f"[{'PASS' if ok else 'FAIL'}] {name}")
            if not ok:
                failures += 1
        print("异常状态分布：", st2["异常状态分布"], "类型：", st2["异常类型分布"])
    print("自测结果：" + ("全部通过" if failures == 0 else f"{failures} 项失败"))
    return 1 if failures else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="图纸注册表 + 目录/图签核对 + 四表")
    sub = ap.add_subparsers(dest="cmd")
    b = sub.add_parser("build")
    b.add_argument("--manifest", type=Path, required=True)
    b.add_argument("--out", type=Path, required=True)
    bn = sub.add_parser("bench")
    bn.add_argument("--registry", type=Path, required=True)
    bn.add_argument("--gold", type=Path, required=True)
    bn.add_argument("--out", type=Path, required=True)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if args.cmd == "build":
        st = build(args.manifest, args.out)
        print(f"图框 {st['图框识别数']} 框（图号 {st['图号已抽取']} / 图名 {st['图名已抽取']}）；"
              f"目录页 {st['目录页数']} / 条目 {st['目录条目数']}；异常 {st['异常总数']} {st['异常状态分布']}")
        return 0
    if args.cmd == "bench":
        r = bench(args.registry, args.gold, args.out)
        print(f"金标 {r['样本数']} 框：图号准确率 {r['图号准确率']:.1%} / 图名准确率 {r['图名准确率']:.1%} / 错误 {r['错误数']}")
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
