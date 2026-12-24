#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图签字段抽取（阶段 2 · drawing-register 模块）。

从 maiyulao-cad 的 texts JSON + instances JSON（图签块属性）+ plan_sheets 拆出的图框清单中，
逐框抽取完整图签字段并标注来源（块属性 / 带标签模板 / 无标签模板）：

- 基本身份：建设单位、工程名称、子项名称、图名
- 编号与版控：设计号（PR No）、子项号（SU No）、图号（DR No）、版次（REV）、设计阶段（DR ST）、日期（DATE）
- 签字栏：审定、审核、项目负责人、专业负责人、校审、设计（六栏只登记「有/无/是否可识别」，
  人名只存本地注册表，gist/对外回报不得出现人名）
- 注册/执业章有无只登记；版本记录表逐行登记（版本号/日期/版次/日期）

三种实测模板都要兼容：
- 块属性模板（如 A1 / A3目录 图签块带 设计号/子项号/版次/六栏签字/版日01..14 等属性）；
- 带标签模板（如「工程名称 / 设计阶段 / 图号 / 比例 / 日期 / 设计 / 校对 / 审定/审核」标签 + 右侧值）；
- 无标签模板（广东院式：右列数值按固定列排列，图号上方紧邻图名，再向上为子项/工程名称/建设单位）。

原则：**只抽图签数据、不猜**。抽不到的字段留空并在 `字段来源` 标注，不得用文件名/目录反推图签值。

用法：
  python scripts/extract_titleblock.py --texts T.json --frames 01-图框清单.csv --out 图签字段.csv
  python scripts/extract_titleblock.py --texts T.json --instances I.json --frames 01-图框清单.csv \
      --out 图签字段.csv --versions-out 版本记录表.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

DNO_RE = re.compile(r"[A-Z]{1,5}[A-Z0-9]*-?[A-Z]?-?\d{1,3}(?:-\d+)?$")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
DATE_RE = re.compile(r"20\d{2}\s*[.\-/年]\s*\d{1,2}(?:\s*[.\-/月]\s*\d{0,2})?")
SIZE_RE = re.compile(r"^(A[0-4]|A[0-3]\+)$")

# 标签归一 → 字段名（去空白、冒号、全角冒号）
_CANON = {
    "图号": "图号", "图纸编号": "图号", "DRNO": "图号", "DRNO:": "图号",
    "图名": "图名", "图纸名称": "图名",
    "工程名称": "工程名称", "项目名称": "工程名称",
    "子项名称": "子项名称", "子项": "子项名称", "单体名称": "子项名称", "子工程名称": "子项名称",
    "建设单位": "建设单位", "开发单位": "建设单位", "业主单位": "建设单位",
    "设计阶段": "设计阶段", "DRST": "设计阶段", "图别": "设计阶段",
    "比例": "比例", "比例尺": "比例",
    "日期": "日期", "出图日期": "日期", "DATE": "日期",
    "设计": "设计", "设计人": "设计", "DRAWN": "设计",
    "校对": "校对", "CHECKED": "校对",
    "校审": "校审",
    "审核": "审核", "审定/审核": "审核", "审核/审定": "审核", "REVIEWED": "审核",
    "审定": "审定", "APPROVED": "审定",
    "专业": "专业",
    "项目负责人": "项目负责人",
    "专业负责人": "专业负责人",
    "设计号": "设计号", "PRNO": "设计号", "业务号": "设计号",
    "子项号": "子项号", "SUNO": "子项号",
    "版次": "版次", "REV": "版次", "版本": "版次", "版本号": "版次",
    "共张": "共张", "张数": "张数",
    "会签": "会签",
}
FIELDS = ("图号", "图名", "工程名称", "子项名称", "建设单位",
          "设计号", "子项号", "版次", "设计阶段", "日期", "比例", "专业",
          "审定", "审核", "项目负责人", "专业负责人", "校审", "设计", "校对",
          "签字状态_审定", "签字状态_审核", "签字状态_项目负责人",
          "签字状态_专业负责人", "签字状态_校审", "签字状态_设计",
          "注册执业章", "模板类型", "字段抽取率")

# 六栏签字（对外核对表只写状态，人名只存本地注册表）
SIGN_SIX = ("审定", "审核", "项目负责人", "专业负责人", "校审", "设计")
SIGN_STATUS = "有（可识别）"
SIGN_ABSENT = "无"
SIGN_UNKNOWN = "有（不可识别）"

# 图签块属性键 → 字段名（兼容中文与英文标签写法）
_ATTR_MAP = {
    "建设单位": "建设单位", "CLIENT": "建设单位",
    "工程名称": "工程名称", "PROJECT": "工程名称",
    "子项名称": "子项名称", "SUBPROJECT": "子项名称",
    "图名": "图名", "TITLE": "图名",
    "设计号": "设计号", "PR NO": "设计号", "PRNO": "设计号", "PR No": "设计号",
    "子项号": "子项号", "SU NO": "子项号", "SUNO": "子项号", "SU No": "子项号",
    "图号": "图号", "DR NO": "图号", "DRNO": "图号", "DR No": "图号",
    "版次": "版次", "REV": "版次", "REVISION": "版次",
    "设计阶段": "设计阶段", "图别": "设计阶段", "DR ST": "设计阶段", "DRST": "设计阶段",
    "日期": "日期", "设计日期": "日期", "DATE": "日期", "出图日期": "日期",
    "比例": "比例", "SCALE": "比例",
    "专业": "专业", "DISCIPLINE": "专业",
    "审定": "审定", "APPROVED": "审定",
    "审核": "审核", "REVIEWED": "审核",
    "项目负责人": "项目负责人", "PROJECT MANAGER": "项目负责人",
    "专业负责人": "专业负责人", "DISCIPLINE MANAGER": "专业负责人",
    "校审": "校审", "校核": "校审", "校对": "校对", "CHECKED": "校对",
    "设计": "设计", "设计人": "设计", "DRAWN": "设计", "制图": "制图",
    "专业注册师": "专业注册师", "注册师姓名": "注册师姓名",
    "注册师专业": "注册师专业", "注册师证号": "注册师证号", "注册有效期": "注册有效期",
}
VERSION_ROWS_FIELDS = ("行号", "版本号", "日期", "版次", "日期_版日", "来源")

_VALUE_CHECK = {
    "图号": lambda s: bool(DNO_RE.fullmatch(s.strip().upper())),
    "图名": lambda s: len(s.strip()) >= 2 and bool(CJK_RE.search(s)),
    "工程名称": lambda s: len(s.strip()) >= 2 and bool(CJK_RE.search(s)),
    "子项名称": lambda s: 1 <= len(s.strip()) <= 20,
    "建设单位": lambda s: len(s.strip()) >= 4 and bool(CJK_RE.search(s)),
    "设计阶段": lambda s: 2 <= len(s.strip()) <= 12 and bool(CJK_RE.search(s)),
    "日期": lambda s: bool(DATE_RE.search(s)),
    "设计号": lambda s: 2 <= len(s.strip()) <= 24,
    "子项号": lambda s: 1 <= len(s.strip()) <= 24,
    "版次": lambda s: 1 <= len(s.strip()) <= 12,
    "比例": lambda s: bool(re.search(r"\d+\s*[:：]\s*\d+|^-+$", s.strip())),
}


def norm_key(s: str) -> str:
    return re.sub(r"[\s:：]+", "", s or "")


def _box(t: dict) -> tuple[float, float, float, float]:
    """返回 (x0, y0, x1, y1)。兼容 bbox 与 x/y/height 两种结构。"""
    if isinstance(t.get("bbox"), (list, tuple)) and len(t["bbox"]) == 4:
        x0, y0, x1, y1 = [float(v) for v in t["bbox"]]
        return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)
    x = float(t.get("x", 0.0))
    y = float(t.get("y", 0.0))
    h = float(t.get("height") or 0.0) or 1.0
    w = float(t.get("width") or 0.0) or max(h * 0.6 * max(len((t.get("text") or "")), 1), h)
    return x - w / 2.0, y - h / 2.0, x + w / 2.0, y + h / 2.0


def load_texts(path: Path) -> list[dict]:
    """读 texts JSON，统一为 {text,layer,cx,cy,h,x0,y0,x1,y1}。"""
    d = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(d, dict):
        if "entities" in d:
            raw = d["entities"]
        elif "inspect" in d and isinstance(d["inspect"], dict):
            raw = d["inspect"].get("texts") or []
        else:
            raw = d.get("texts") or []
    elif isinstance(d, list):
        raw = d
    else:
        raw = []
    out: list[dict] = []
    for t in raw:
        text = (t.get("text") or "").strip()
        if not text:
            continue
        x0, y0, x1, y1 = _box(t)
        out.append({
            "text": text,
            "layer": str(t.get("layer") or ""),
            "x0": x0, "y0": y0, "x1": x1, "y1": y1,
            "cx": (x0 + x1) / 2.0, "cy": (y0 + y1) / 2.0,
            "h": max(y1 - y0, 1.0),
            "w": max(x1 - x0, 1.0),
        })
    return out


def load_instances(path: Path) -> list[dict]:
    """读 maiyulao-cad instances JSON（含块属性 attribs），返回实例列表。"""
    if path is None or not Path(path).is_file():
        return []
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(d, dict):
        raw = d.get("instances") or d.get("items") or []
    elif isinstance(d, list):
        raw = d
    else:
        raw = []
    return [x for x in raw if isinstance(x, dict)]


def _inst_box(inst: dict) -> tuple[float, float, float, float] | None:
    b = inst.get("bbox")
    if not isinstance(b, (list, tuple)) or len(b) != 4:
        return None
    try:
        x0, y0, x1, y1 = [float(v) for v in b]
    except (TypeError, ValueError):
        return None
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def match_titleblock_attrs(instances: list[dict], box: tuple[float, float, float, float],
                           tol: float = 2.0) -> tuple[dict, str]:
    """按 bbox 把图签块属性挂到图框；仅接受含图签属性键的块。返回 (attribs, block_name)。"""
    tb_keys = {"设计号", "子项号", "图号", "版次", "设计阶段", "图别", "设计日期", "建设单位", "工程名称"}
    hits = []
    for inst in instances:
        ib = _inst_box(inst)
        if ib is None:
            continue
        if all(abs(a - b) <= tol for a, b in zip(ib, box)):
            attrs = inst.get("attribs") or {}
            if not isinstance(attrs, dict):
                continue
            if any(_ATTR_MAP.get(k) in tb_keys for k in attrs):
                score = sum(1 for k in attrs if _ATTR_MAP.get(k) in tb_keys)
                hits.append((score, attrs, str(inst.get("block_name") or "")))
    if not hits:
        return {}, ""
    hits.sort(key=lambda a: -a[0])
    return hits[0][1], hits[0][2]


def extract_version_rows(attrs: dict, drawing_id: str = "", dno: str = "",
                         source: str = "块属性") -> list[dict]:
    """从版本记录表属性逐行登记：版本号 / 日期 / 版次 / 日期。空值不编造。"""
    rows: list[dict] = []
    vers: dict[int, str] = {}
    dates: dict[int, str] = {}
    for k, v in attrs.items():
        val = str(v or "").strip()
        if not val:
            continue
        m = re.fullmatch(r"(?:版次|版号)(\d{1,2})", str(k))
        if m:
            vers[int(m.group(1))] = val
        m = re.fullmatch(r"版日(\d{1,2})", str(k))
        if m:
            dates[int(m.group(1))] = val
    single_rev = str(attrs.get("版次") or "").strip()
    nums = sorted(set(vers) | set(dates))
    for i, n in enumerate(nums, 1):
        rows.append({
            "drawing_id": drawing_id, "图号": dno, "行号": i,
            "版本号": vers.get(n, ""), "日期": "",
            "版次": vers.get(n, (single_rev if i == 1 else "")),
            "日期_版日": dates.get(n, ""),
            "来源": source,
        })
    # 单列「版次 + 版日01」模板：无编号行时登记一行
    if not rows and (single_rev or str(attrs.get("版日01") or "").strip()):
        rows.append({
            "drawing_id": drawing_id, "图号": dno, "行号": 1,
            "版本号": "", "日期": "",
            "版次": single_rev,
            "日期_版日": str(attrs.get("版日01") or "").strip(),
            "来源": source,
        })
    return rows


def _norm_attr_key(k: str) -> str:
    return re.sub(r"[\s:：]+", "", str(k or "")).upper()


def _attr_value(attrs: dict, *keys: str) -> str:
    for k in keys:
        nk = _norm_attr_key(k)
        for ak, av in attrs.items():
            if _norm_attr_key(ak) == nk:
                s = str(av or "").strip()
                if s:
                    return s
    return ""


def texts_in_frame(frame: dict, texts: list[dict], margin_ratio: float = 0.002) -> list[dict]:
    x0, y0, x1, y1 = frame
    m = max(x1 - x0, y1 - y0) * margin_ratio
    return [t for t in texts
            if x0 - m <= t["cx"] <= x1 + m and y0 - m <= t["cy"] <= y1 + m]


def _is_label(t: dict) -> bool:
    return norm_key(t["text"]) in _CANON


def _pair_labels(inside: list[dict], frame: tuple[float, float, float, float]) -> list[tuple[str, str, dict, dict]]:
    """标签→同行右侧最近值（或同列下方值）。返回 [(字段, 值, 标签对象, 值对象)]。"""
    x0, y0, x1, y1 = frame
    w, h = x1 - x0, y1 - y0
    labels = [t for t in inside if _is_label(t)]
    pairs: list[tuple[str, str, dict, dict]] = []
    for lab in labels:
        field = _CANON[norm_key(lab["text"])]
        tol = max(1.4 * lab["h"], 0.004 * h)
        cands = []
        for v in inside:
            if v is lab or _is_label(v):
                continue
            if not v["text"].strip() or SIZE_RE.fullmatch(v["text"].strip()):
                continue
            # 同行右侧
            if abs(v["cy"] - lab["cy"]) <= tol and v["cx"] > lab["cx"] + 0.2 * lab["w"]:
                dx = v["cx"] - lab["cx"]
                if dx <= max(0.22 * w, 14000):
                    cands.append((dx, v))
        if not cands:
            # 同列下方（少数模板标签在上、值在下）
            for v in inside:
                if v is lab or _is_label(v):
                    continue
                if not v["text"].strip() or SIZE_RE.fullmatch(v["text"].strip()):
                    continue
                if abs(v["cx"] - lab["cx"]) <= max(0.02 * w, 1500) \
                        and 0 < lab["cy"] - v["cy"] <= max(0.06 * h, 3000):
                    cands.append((lab["cy"] - v["cy"] + 5000, v))
        if not cands:
            continue
        cands.sort(key=lambda a: a[0])
        val = cands[0][1]
        sval = val["text"].strip()
        chk = _VALUE_CHECK.get(field)
        if chk and not chk(sval):
            # 选下一个通过校验的候选
            alt = next((v for _, v in cands if chk(v["text"].strip())), None)
            if alt is None:
                continue
            val = alt
            sval = val["text"].strip()
        pairs.append((field, sval, lab, val))
    return pairs


def _find_dno(inside: list[dict], fallback: str = "") -> dict | None:
    """定位本框图号文字对象：优先与 fallback 逐字相同；否则取图签区（右下/底部）候选。"""
    fb = (fallback or "").strip().upper()
    if fb:
        # 逐字精确匹配优先，不受 DNO_RE 限制（如 D-XF1 / D-SM1 这类字母-字母数字图号）
        same = [t for t in inside if t["text"].strip().upper() == fb]
        if same:
            # 若有重复（目录页行与图签），取最靠近右下的一个
            return max(same, key=lambda t: (t["cx"], -t["cy"]))
    # 排除设计单位资质证编号（如 A123456789）：字母+6 位以上长数字
    hits = [t for t in inside
            if DNO_RE.fullmatch(t["text"].strip().upper())
            and not re.fullmatch(r"[A-Z]{1,3}\d{6,}", t["text"].strip().upper())]
    if not hits:
        return None
    # 图签图号一般在右下区域：cx 大、cy 低；排除明显表格行
    mx = sum(t["cx"] for t in inside) / max(len(inside), 1)
    my = sum(t["cy"] for t in inside) / max(len(inside), 1)
    ranked = sorted(hits, key=lambda t: (-(t["cx"] - mx), (t["cy"] - my)))
    return ranked[0]


def _extract_title(inside: list[dict], dno_obj: dict | None, frame, exclude_ids: set[int] | None = None) -> str:
    """图名：图号单元格附近的 CJK 文本（同列上方 / 左侧），最近者。"""
    if dno_obj is None:
        return ""
    x0, y0, x1, y1 = frame
    w, h = x1 - x0, y1 - y0
    tiers: dict[int, list[tuple[float, dict]]] = {0: [], 1: [], 2: []}
    exclude_ids = exclude_ids or set()
    for t in inside:
        if t is dno_obj or _is_label(t) or id(t) in exclude_ids:
            continue
        s = t["text"].strip()
        if len(s) < 2 or not CJK_RE.search(s):
            continue
        if DNO_RE.fullmatch(s.upper()) or DATE_RE.fullmatch(s) or SIZE_RE.fullmatch(s):
            continue
        if "公司" in s or "设计院" in s or "有限公司" in s or "审图" in s or "专用章" in s:
            continue
        dx = t["cx"] - dno_obj["cx"]
        dy = t["cy"] - dno_obj["cy"]
        # 邻域：图签单元格通常在 x 方向 ±0.25W、y 方向 ±0.12H
        if abs(dx) > 0.28 * w or abs(dy) > 0.12 * h:
            continue
        # 排除目录页表头/行内相距较远的标题：要求更近（0.14W × 0.085H）
        if abs(dx) > 0.14 * w or abs(dy) > 0.085 * h:
            continue
        score = abs(dx) * 0.6 + abs(dy) * 1.4
        if abs(dx) <= 0.03 * w and dy >= 0:
            score *= 0.7
        if len(s) > 30 or re.search(r"[。；;，,]", s):
            score *= 3.0
        # 分层：0=图号上方（无标签模板图名在图号上方）；1=同排（部分模板图名在图号左侧同排）；2=下方
        if dy > 0.015 * h:
            tier = 0
        elif abs(dy) <= 0.015 * h:
            tier = 1
        else:
            tier = 2
        # 图层优先：图名与图号通常同图层（如 E-文字 / PUB_TITLE）；注释文字图层次之
        layer_rank = 0 if (t.get("layer") or "") == (dno_obj.get("layer") or "") else 1
        tiers[tier].append(((layer_rank, tier, score), t))
    allc = [x for tier in (0, 1, 2) for x in tiers[tier]]
    if not allc:
        return ""
    allc.sort(key=lambda a: a[0])
    return allc[0][1]["text"].strip()


def _extract_positional(inside: list[dict], dno_obj: dict | None, title: str, frame) -> dict:
    """无标签模板兜底：按图号列向上找子项/工程名称/建设单位；图号附近找设计阶段/日期。"""
    out: dict[str, str] = {}
    if dno_obj is None:
        return out
    x0, y0, x1, y1 = frame
    w, h = x1 - x0, y1 - y0
    # 1) 图号下方/同排：设计阶段、日期
    for t in inside:
        s = t["text"].strip()
        if t is dno_obj:
            continue
        if abs(t["cx"] - dno_obj["cx"]) <= 0.09 * w and -0.09 * h <= t["cy"] - dno_obj["cy"] <= 0.02 * h:
            if "设计阶段" not in out and re.search(r"(施工图|初设|初步设计|方案|招标|竣工)", s) and len(s) <= 8:
                out["设计阶段"] = s
            if "日期" not in out and DATE_RE.fullmatch(s):
                out["日期"] = s
    # 2) 图名同列向上：子项名称 / 工程名称 / 建设单位
    if title:
        title_obj = None
        for t in inside:
            if t["text"].strip() == title:
                dx = abs(t["cx"] - dno_obj["cx"])
                dy = abs(t["cy"] - dno_obj["cy"])
                if abs(dx) <= 0.15 * w and abs(dy) <= 0.09 * h:
                    if title_obj is None or abs(t["cx"] - dno_obj["cx"]) < abs(title_obj["cx"] - dno_obj["cx"]):
                        title_obj = t
        if title_obj is not None:
            col = []
            for t in inside:
                if t is title_obj or t is dno_obj or _is_label(t):
                    continue
                s = t["text"].strip()
                if len(s) < 1 or len(s) > 24:
                    continue
                if DNO_RE.fullmatch(s.upper()) or DATE_RE.fullmatch(s) or SIZE_RE.fullmatch(s):
                    continue
                if not (CJK_RE.search(s) or re.fullmatch(r"\d+#", s)):
                    continue
                if abs(t["cx"] - title_obj["cx"]) > 0.08 * w:
                    continue
                dy = t["cy"] - title_obj["cy"]
                if dy <= 0 or dy > 0.35 * h:
                    continue
                col.append((dy, t))
            col.sort(key=lambda a: a[0])
            for _, t in col:
                s = t["text"].strip()
                if re.search(r"(公司|集团|设计院|研究院|事务所|建设单位)", s) and "建设单位" not in out:
                    out["建设单位"] = s
                elif re.search(r"(#|楼|栋|幢|期|区)", s) and len(s) <= 12 and "子项名称" not in out:
                    out["子项名称"] = s
                elif "工程名称" not in out and len(s) >= 2:
                    out["工程名称"] = s
    return out


CORE_FIELDS = ("建设单位", "工程名称", "子项名称", "图名", "设计号",
               "子项号", "图号", "版次", "设计阶段", "日期")


def _sign_and_stamp(fields: dict[str, str], attrs: dict | None = None) -> dict[str, str]:
    """六栏签字只登记有/无/是否可识别；注册/执业章有无只登记，不判 FAIL。"""
    out: dict[str, str] = {}
    attrs = attrs or {}
    for k in SIGN_SIX:
        if attrs:
            v = _attr_value(attrs, k)
            out[f"签字状态_{k}"] = SIGN_STATUS if v else SIGN_ABSENT
        else:
            v = (fields.get(k) or "").strip()
            out[f"签字状态_{k}"] = SIGN_STATUS if v else SIGN_ABSENT
    # 注册/执业章只按章信息（证号/注册师姓名/有效期）登记；「专业注册师」人名栏不算章
    reg = any(_attr_value(attrs, k) for k in ("注册师证号", "注册师姓名", "注册有效期"))
    out["注册执业章"] = SIGN_STATUS if reg else SIGN_ABSENT
    return out


def _extract_from_attrs(attrs: dict, frame: dict, box: tuple[float, float, float, float],
                        block_name: str) -> dict:
    """块属性模板：逐字段映射，来源标「块属性」，不猜空值。"""
    fields: dict[str, str] = {}
    srcs: dict[str, str] = {}
    for k, v in attrs.items():
        f = _ATTR_MAP.get(k)
        if not f or f in ("制图", "专业注册师", "注册师姓名", "注册师专业", "注册师证号", "注册有效期"):
            continue
        s = str(v or "").strip()
        if not s:
            continue
        chk = _VALUE_CHECK.get(f)
        if chk and not chk(s):
            continue
        if f not in fields:
            fields[f] = s
            srcs[f] = "块属性"
    # 上游图框清单锚定优先校准图号（防块属性与图框坐标错配）
    anchored = str(frame.get("图号来源层") or "").strip()
    if anchored and str(frame.get("图号") or "").strip():
        want = str(frame["图号"]).strip()
        if fields.get("图号") and fields["图号"].upper() != want.upper():
            srcs["图号冲突"] = f"块属性={fields['图号']} / 图框清单锚定={want}（保留块属性，待人工核）"
        elif not fields.get("图号"):
            fields["图号"] = want
            srcs["图号"] = f"图框清单锚定（{anchored}）"
    # 绘图人员（制图）不覆盖设计栏
    if not fields.get("设计") and _attr_value(attrs, "制图"):
        fields["设计"] = _attr_value(attrs, "制图")
        srcs["设计"] = "块属性（制图栏）"
    fields.update(_sign_and_stamp(fields, attrs))
    fields["模板类型"] = "块属性" + (f"（{block_name}）" if block_name else "")
    filled = sum(1 for f in CORE_FIELDS if (fields.get(f) or "").strip())
    fields["字段抽取率"] = f"{filled}/{len(CORE_FIELDS)}"
    out = {f: fields.get(f, "") for f in FIELDS}
    out["字段来源"] = "；".join(f"{k}={v}" for k, v in srcs.items() if v)
    return out


def extract_frame(frame: dict, texts: list[dict], dno_fallback: str = "",
                  instances: list[dict] | None = None) -> dict:
    """抽取单个图框的图签字段。frame 需含 xmin/ymin/xmax/ymax（plan_sheets 输出）。"""
    box = (float(frame["xmin"]), float(frame["ymin"]), float(frame["xmax"]), float(frame["ymax"]))
    if instances:
        attrs, block_name = match_titleblock_attrs(instances, box)
        if attrs:
            return _extract_from_attrs(attrs, frame, box, block_name)
    inside = texts_in_frame(box, texts)
    fields: dict[str, str] = {}
    srcs: dict[str, str] = {}

    dno_anchored = str(frame.get("图号来源层") or "").strip()
    if dno_anchored and str(frame.get("图号") or "").strip():
        want = str(frame["图号"]).strip().upper()
        dno_obj = next((t for t in inside if t["text"].strip().upper() == want), None)
        if dno_obj is None:
            # 图签文字落在图框块边界外时，不猜测其他图号，直接沿用上游锚定值
            dno_obj = {"text": str(frame["图号"]).strip(), "cx": box[2], "cy": box[1]}
            srcs["图号"] = f"图框清单锚定（{dno_anchored}，文字在图框块外）"
        else:
            srcs["图号"] = f"图框清单锚定（{dno_anchored}）"
    else:
        dno_obj = _find_dno(inside, dno_fallback or str(frame.get("图号") or ""))
    pairs = _pair_labels(inside, box)
    paired_value_ids = {id(v) for _, _, _, v in pairs}
    # 只接受图签区附近的标签配对（排除平面图内会签表/说明表格的同名标签）
    for field, val, lab, _ in pairs:
        if field in fields:
            continue
        if dno_obj is not None:
            w0, h0 = box[2] - box[0], box[3] - box[1]
            if abs(lab["cx"] - dno_obj["cx"]) > 0.35 * w0 or abs(lab["cy"] - dno_obj["cy"]) > 0.35 * h0:
                continue
        fields[field] = val
        srcs[field] = "图签标签配对"

    # 图号：上游锚定优先；否则用图签位置锚定的 DNO 文字对象（防表格/正文同名标签误配）
    if "图号" not in srcs and dno_obj is not None:
        fields["图号"] = dno_obj["text"].strip()
        srcs["图号"] = "图签位置锚定"

    # 图名：若上游图框清单已带经图层锚定的图名（plan_sheets_text.py 的 `图名来源层` 列），
    # 直接采用并标来源，不再在图号邻域猜测；旧上游无该列时沿用原锚定逻辑。
    anchored = str(frame.get("图号来源层") or "").strip()
    if anchored:
        # 上游已做文字锚定：有图名则采用，无图名则留空待人工核，不再邻域猜测
        if str(frame.get("图名") or "").strip():
            fields["图名"] = str(frame["图名"]).strip()
            srcs["图名"] = f"图框清单锚定（{frame.get('图名来源层') or '上游'}）"
        else:
            srcs["图名"] = "未锚定（待人工核）"
    else:
        title = _extract_title(inside, dno_obj, box, paired_value_ids)
        if title:
            fields["图名"] = title
            srcs["图名"] = "图签位置锚定"

    # 无标签模板其余字段
    if dno_obj is not None:
        pos = _extract_positional(inside, dno_obj, fields.get("图名", ""), box)
        for k, v in pos.items():
            if not fields.get(k):
                fields[k] = v
                srcs[k] = "图签位置锚定"

    # 若仍缺图号/图名，回退 plan_sheets 的初步值（并标注来源）
    if not fields.get("图号") and frame.get("图号"):
        fields["图号"] = str(frame["图号"]).strip()
        srcs["图号"] = "图框清单回退"
    if not fields.get("图名") and frame.get("图名"):
        fields["图名"] = str(frame["图名"]).strip()
        srcs["图名"] = "图框清单回退"

    fields.update(_sign_and_stamp(fields))
    tag_paired = any(v == "图签标签配对" for v in srcs.values())
    fields["模板类型"] = "带标签模板" if tag_paired else "无标签模板"
    filled = sum(1 for f in CORE_FIELDS if (fields.get(f) or "").strip())
    fields["字段抽取率"] = f"{filled}/{len(CORE_FIELDS)}"
    out = {f: fields.get(f, "") for f in FIELDS}
    out["字段来源"] = "；".join(f"{k}={v}" for k, v in srcs.items() if v)
    return out


def extract_all(frames: list[dict], texts: list[dict],
                instances: list[dict] | None = None) -> list[dict]:
    rows = []
    for i, fr in enumerate(frames, 1):
        fields = extract_frame(fr, texts, dno_fallback=str(fr.get("图号") or ""),
                               instances=instances)
        rows.append({
            "图框序号": i,
            **fields,
            "图框块": fr.get("图框块", ""),
            "xmin": fr.get("xmin", ""), "ymin": fr.get("ymin", ""),
            "xmax": fr.get("xmax", ""), "ymax": fr.get("ymax", ""),
            "plan_sheets图号": fr.get("图号", ""),
            "plan_sheets图名": fr.get("图名", ""),
        })
    return rows


def extract_version_table(frames: list[dict], texts: list[dict],
                          instances: list[dict] | None = None) -> list[dict]:
    """逐图逐行登记版本记录表（版本号/日期/版次/日期）。"""
    rows: list[dict] = []
    for i, fr in enumerate(frames, 1):
        box = (float(fr["xmin"]), float(fr["ymin"]), float(fr["xmax"]), float(fr["ymax"]))
        attrs, _ = match_titleblock_attrs(instances or [], box)
        f = extract_frame(fr, texts, dno_fallback=str(fr.get("图号") or ""),
                          instances=instances)
        rows.extend(extract_version_rows(attrs, f"D{i:03d}", f.get("图号", ""), "块属性"))
    return rows


def self_test() -> int:
    """正例：块属性 / 带标签 / 无标签；反例：空版本表、六栏缺签不填人名。"""
    fr = {"图号": "DS-02", "图名": "配电箱系统图（一）", "图框块": "A1",
          "xmin": 162564, "ymin": 734343, "xmax": 246664, "ymax": 793743,
          "图号来源层": "PUB_TITLE"}
    attrs = {
        "建设单位": "某房地产开发有限公司（脱敏代称）", "工程名称": "项目A（脱敏代称）",
        "子项名称": "A#", "图名": "配电箱系统图（一）", "设计号": "26-26",
        "子项号": "03-S", "图号": "DS-02", "版次": "", "图别": "电气施工图",
        "设计日期": "2026.12", "审定": "甲", "审核": "乙", "项目负责人": "丙",
        "专业负责人": "", "校审": "丁", "设计": "戊", "注册师证号": "",
        "版日01": "", "版日02": "",
    }
    inst = [{"block_name": "A1", "bbox": [162564, 734343, 246664, 793743], "attribs": attrs}]
    out = extract_frame(fr, [], instances=inst)
    assert out["设计号"] == "26-26" and out["子项号"] == "03-S" and out["图号"] == "DS-02"
    assert out["设计阶段"] == "电气施工图" and out["日期"] == "2026.12"
    assert out["模板类型"].startswith("块属性") and out["字段抽取率"] == "9/10"
    assert out["签字状态_审定"] == SIGN_STATUS and out["签字状态_专业负责人"] == SIGN_ABSENT
    assert out["注册执业章"] == SIGN_ABSENT
    assert not out["版次"]  # 空值不猜
    assert extract_version_rows(attrs) == []

    attrs2 = dict(attrs, **{"版次": "A", "版日01": "2026.12.01", "注册师证号": "X001"})
    vrows = extract_version_rows(attrs2, "D001", "DS-02")
    assert len(vrows) == 1 and vrows[0]["版次"] == "A" and vrows[0]["日期_版日"] == "2026.12.01"
    o2 = extract_frame(fr, [], instances=[{"bbox": inst[0]["bbox"], "attribs": attrs2}])
    assert o2["注册执业章"] == SIGN_STATUS and o2["字段抽取率"] == "10/10"

    # 带标签模板
    tx = [
        {"text": s, "layer": "0", "cx": x, "cy": y, "h": 10, "w": 40,
         "x0": x - 20, "y0": y - 5, "x1": x + 20, "y1": y + 5}
        for s, x, y in (("设计号", 100, 100), ("26-26", 200, 100),
                        ("子项号", 100, 80), ("03-S", 200, 80))
    ]
    o3 = extract_frame({"xmin": 0, "ymin": 0, "xmax": 1000, "ymax": 500}, tx)
    assert o3["模板类型"] == "带标签模板" and o3["设计号"] == "26-26" and o3["子项号"] == "03-S"
    assert o3["签字状态_设计"] == SIGN_ABSENT
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="图签字段抽取（图框清单 + texts/instances JSON）")
    if "--self-test" in sys.argv:
        return self_test()
    ap.add_argument("--texts", type=Path, required=True, help="全量文字 JSON（entities 或 inspect.texts）")
    ap.add_argument("--instances", type=Path, help="块实例 JSON（图签块属性，优先）")
    ap.add_argument("--frames", type=Path, required=True, help="plan_sheets 输出的图框清单.csv")
    ap.add_argument("--out", type=Path, required=True, help="输出 图签字段.csv")
    ap.add_argument("--versions-out", type=Path, help="输出 版本记录表.csv（逐行登记）")
    args = ap.parse_args()
    texts = load_texts(args.texts)
    instances = load_instances(args.instances)
    with args.frames.open(encoding="utf-8-sig", newline="") as f:
        frames = list(csv.DictReader(f))
    rows = extract_all(frames, texts, instances)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    if args.versions_out:
        vrows = extract_version_table(frames, texts, instances)
        with args.versions_out.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=("drawing_id", "图号") + VERSION_ROWS_FIELDS)
            w.writeheader()
            w.writerows(vrows)
    miss_d = sum(1 for r in rows if not r["图号"])
    miss_t = sum(1 for r in rows if not r["图名"])
    print(f"图签字段 {len(rows)} 框 → {args.out}（缺图号 {miss_d} / 缺图名 {miss_t}；"
          f"块属性 {sum(1 for r in rows if r['模板类型'].startswith('块属性'))} 框）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
