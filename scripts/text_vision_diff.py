# -*- coding: utf-8 -*-
"""3c-5 补充校验：图元文字清单 × 图面视觉文字 差集（漏字/转曲系统排查）。

背景：双通道里「数据定事实、视觉提线索」。视觉逐张目视只能发现『看见的漏字』，
没有系统性的「图元里有、图面上没显示」清单。本脚本把
  A. 数据通道：maiyulao-cad query <dwg> --text "." --regex --limit 0 --json 的图元文字全量
  B. 视觉通道：审查者目视/放大记录下的图面可见文字清单
做规范化差集，输出线索清单；**是线索不是判定**：判「成立」须 ≥3.2× 放大回原图复核并
进 `视觉疑似清单.csv` 走既有复核流程，不得直接判 FAIL/PASS。

用法：
  python scripts/text_vision_diff.py --texts 3#电气-texts-all.json \
      --vision 图面视觉文字清单.csv --out-dir <目录> [--drawing 3#电气] [--include-matched]
  python scripts/text_vision_diff.py --self-test

视觉文字清单支持：
  - CSV：自动识别 文字/内容/图面文字/text/视觉文字 列，可选 图号/区块/位置 列
  - JSON：字符串数组，或 [{"text": "...", "图号": "..."}]，或 {"items":[...]}
  - TXT：每行一个文字片段

输出（--out-dir）：
  - 文字视觉差集清单.csv  差异行：图元有_图面未见 / 疑似缺字 / 部分匹配 / 图面有_图元无
  - 文字视觉差集汇总.json  计数、匹配率、字体缺失提示、口径声明
纯标准库；不修改输入。退出码 0=完成（存在差异线索并不等于失败）；2=输入错误。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
import tempfile
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

VERSION = "1.0.37"
DIFF_COLS = ["序号", "图号", "差异类型", "文字内容", "图元句柄", "坐标", "出现次数",
             "匹配方式", "建议复核", "复核结果", "复核说明"]
PUNCT = "，。、；：！？（）()【】[]{}「」『』《》〈〉\"'“”‘’·.,;:!?~～—–-_/\\|*#＆&"
SUSPECT_GLYPH = ("□", "\ufffd", "\u25a1", "\u2610", "■")
MIN_COVER = 0.8


def norm_key(s: str) -> str:
    """匹配键：NFKC + 去空白 + 去常见标点 + 小写。"""
    if not s:
        return ""
    t = unicodedata.normalize("NFKC", str(s))
    t = "".join(ch for ch in t if not ch.isspace() and ch not in PUNCT)
    return t.lower()


def char_cover(short: str, long: str) -> float:
    """short 的字符被 long 覆盖的比例（多重集口径，防重复字符虚高）。"""
    if not short:
        return 0.0
    pool = Counter(long)
    hit = 0
    for ch in short:
        if pool.get(ch, 0) > 0:
            pool[ch] -= 1
            hit += 1
    return hit / len(short)


def load_texts(path: Path) -> tuple[list[dict], dict]:
    """读 maiyulao-cad query --json 结果，返回 [{text,handle,bbox,layer,etype}], meta。"""
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    d = json.loads(raw)
    ents = d.get("entities")
    if ents is None:
        ents = d.get("hits") or []
    items = []
    for e in ents:
        t = e.get("text")
        if t is None:
            continue
        t = str(t).strip()
        if not t:
            continue
        bbox = e.get("bbox") or []
        cx = cy = None
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            try:
                cx = round((float(bbox[0]) + float(bbox[2])) / 2.0, 1)
                cy = round((float(bbox[1]) + float(bbox[3])) / 2.0, 1)
            except (TypeError, ValueError):
                cx = cy = None
        items.append({
            "text": t,
            "handle": str(e.get("handle_hex") or e.get("handle") or ""),
            "bbox": bbox,
            "cx": cx, "cy": cy,
            "layer": e.get("layer", ""),
            "etype": e.get("etype", ""),
        })
    meta = {
        "total": d.get("total"),
        "returned": d.get("returned"),
        "truncated": bool(d.get("truncated", False)),
        "missing_shx_fonts": d.get("missing_shx_fonts") or [],
        "units": (d.get("units") or {}).get("name") if isinstance(d.get("units"), dict) else None,
        "doc_id": d.get("doc_id"),
    }
    return items, meta


VISION_COL_CANDIDATES = ("文字", "内容", "图面文字", "视觉文字", "text", "Text", "TEXT", "文字内容", "可见文字")


def load_vision(path: Path) -> tuple[list[dict], str]:
    """读视觉文字清单，返回 [{text,图号,区块,位置}], 格式名。"""
    suf = path.suffix.lower()
    if suf == ".json":
        d = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
        seq = d.get("items") if isinstance(d, dict) else d
        out = []
        for it in seq or []:
            if isinstance(it, str):
                out.append({"text": it, "图号": "", "区块": "", "位置": ""})
            elif isinstance(it, dict):
                t = it.get("text") or it.get("文字") or it.get("内容") or it.get("图面文字") or ""
                if t:
                    out.append({"text": str(t), "图号": str(it.get("图号", "")),
                                "区块": str(it.get("区块", "")), "位置": str(it.get("位置", it.get("位置描述", "")))})
        return out, "json"
    if suf == ".txt":
        lines = [x.strip() for x in path.read_text(encoding="utf-8-sig", errors="replace").splitlines()]
        return [{"text": x, "图号": "", "区块": "", "位置": ""} for x in lines if x], "txt"
    # CSV（utf-8-sig 优先，退回 gbk）
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        text = path.read_text(encoding="gbk", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    cols = reader.fieldnames or []
    col = next((c for c in VISION_COL_CANDIDATES if c in cols), None)
    if not col:
        col = next((c for c in cols if "文字" in c or "text" in c.lower()), None)
    if not col:
        raise ValueError(f"视觉文字清单缺少文字列，现有列: {cols}")
    out = []
    for r in reader:
        t = (r.get(col) or "").strip()
        if t:
            out.append({"text": t,
                        "图号": (r.get("图号") or "").strip(),
                        "区块": (r.get("区块") or "").strip(),
                        "位置": (r.get("位置") or r.get("位置描述") or "").strip()})
    return out, f"csv:{col}"


def suspect_glyph(s: str) -> bool:
    return any(g in s for g in SUSPECT_GLYPH)


def compare(data_items: list[dict], vision_items: list[dict], include_matched: bool = False) -> tuple[list[dict], dict]:
    """核心比对。返回 (差异行列表, 汇总字典)。"""
    # 图元文字按匹配键聚合
    dmap: dict[str, dict] = {}
    for it in data_items:
        k = norm_key(it["text"])
        if not k:
            continue
        rec = dmap.setdefault(k, {"key": k, "text": it["text"], "count": 0, "handle": "", "bbox": None,
                                  "cx": None, "cy": None, "glyph": False, "variants": Counter()})
        rec["count"] += 1
        rec["variants"][it["text"]] += 1
        if not rec["handle"] and it.get("handle"):
            rec["handle"] = it["handle"]
            rec["bbox"] = it.get("bbox")
            rec["cx"], rec["cy"] = it.get("cx"), it.get("cy")
        if suspect_glyph(it["text"]):
            rec["glyph"] = True
    # 视觉文字按匹配键去重
    vmap: dict[str, dict] = {}
    for it in vision_items:
        k = norm_key(it["text"])
        if not k:
            continue
        rec = vmap.setdefault(k, {"key": k, "text": it["text"], "count": 0, "src": it})
        rec["count"] += 1
        if len(it["text"]) < len(rec["text"]):
            rec["text"] = it["text"]

    dkeys = list(dmap.keys())
    vkeys = list(vmap.keys())
    d_matched: dict[str, tuple[str, str]] = {}   # data key -> (匹配方式, 对应视觉文字)
    v_used: set[str] = set()

    # 1) 精确
    for k in dkeys:
        if k in vmap:
            d_matched[k] = ("精确", vmap[k]["text"])
            v_used.add(k)
    # 2) 包含（≥2 字，短串包含于长串）
    for k in dkeys:
        if k in d_matched:
            continue
        best = None
        for vk in vkeys:
            if vk in v_used:
                continue
            if len(min(k, vk, key=len)) >= 2 and (k in vk or vk in k):
                if best is None or abs(len(vk) - len(k)) < abs(len(best) - len(k)):
                    best = vk
        if best:
            d_matched[k] = ("包含", vmap[best]["text"])
            v_used.add(best)
    # 3) 字符覆盖（≥ MIN_COVER 且 ≥3 键长）：疑似渲染略字 / 视觉漏读
    for k in dkeys:
        if k in d_matched:
            continue
        if len(k) < 3:
            continue
        best, best_c = None, 0.0
        for vk in vkeys:
            if vk in v_used:
                continue
            c = char_cover(k, vk)
            if c > best_c:
                best, best_c = vk, c
        if best and best_c >= MIN_COVER:
            d_matched[k] = (f"字符覆盖{int(round(best_c * 100))}%", vmap[best]["text"])
            v_used.add(best)

    # 视觉独有：既未被用，也不被任何图元键包含/覆盖
    rows: list[dict] = []
    seq = 0

    def add_row(**kw):
        nonlocal seq
        seq += 1
        r = {c: "" for c in DIFF_COLS}
        r.update(kw)
        r["序号"] = str(seq)
        rows.append(r)

    cnt = Counter()
    for k, rec in dmap.items():
        if rec["glyph"]:
            cnt["glyph_keys"] += 1
            cnt["glyph_tokens"] += rec["count"]
            add_row(图号="", 差异类型="疑似缺字", 文字内容=rec["text"], 图元句柄=rec["handle"],
                    坐标=(f"{rec['cx']},{rec['cy']}" if rec["cx"] is not None else ""),
                    出现次数=str(rec["count"]), 匹配方式="未匹配",
                    建议复核="文字含□/�等缺字符；核对缺失SHX字体或图面是否显示方块/空白",
                    复核结果="待复核", 复核说明="")
            continue
        if k in d_matched:
            way, vtext = d_matched[k]
            if way == "精确":
                cnt["exact_keys"] += 1
                cnt["exact_tokens"] += rec["count"]
                if include_matched:
                    add_row(图号="", 差异类型="一致", 文字内容=rec["text"], 图元句柄=rec["handle"],
                            坐标=(f"{rec['cx']},{rec['cy']}" if rec["cx"] is not None else ""),
                            出现次数=str(rec["count"]), 匹配方式="精确",
                            建议复核="—", 复核结果="", 复核说明="")
                continue
            # 部分匹配：只在视觉清单不完整/略字时作为线索行输出
            cnt["partial_keys"] += 1
            cnt["partial_tokens"] += rec["count"]
            add_row(图号="", 差异类型="部分匹配", 文字内容=rec["text"], 图元句柄=rec["handle"],
                    坐标=(f"{rec['cx']},{rec['cy']}" if rec["cx"] is not None else ""),
                    出现次数=str(rec["count"]), 匹配方式=way,
                    建议复核=f"图面疑似只显示「{vtext[:40]}」；≥3.2×放大或裁切核对是否漏字/被遮挡",
                    复核结果="待复核", 复核说明="")
            continue
        cnt["data_only_keys"] += 1
        cnt["data_only_tokens"] += rec["count"]
        add_row(图号="", 差异类型="图元有_图面未见", 文字内容=rec["text"], 图元句柄=rec["handle"],
                坐标=(f"{rec['cx']},{rec['cy']}" if rec["cx"] is not None else ""),
                出现次数=str(rec["count"]), 匹配方式="未匹配",
                建议复核="视觉未记录到该文字；≥3.2×放大/裁切复核：转曲、字体缺失、图层关闭、被遮挡或视觉漏读",
                复核结果="待复核", 复核说明="")

    for vk, rec in vmap.items():
        if vk in v_used:
            continue
        # 反向：被某个图元键包含（视觉读到的片段/更长串）→ 归为部分匹配线索，不记独有
        owner = None
        for k in dkeys:
            if len(min(k, vk, key=len)) >= 2 and (k in vk or vk in k):
                owner = k
                break
        if owner is None:
            for k in dkeys:
                if len(vk) >= 3 and char_cover(vk, k) >= MIN_COVER:
                    owner = k
                    break
        if owner is not None:
            if dmap[owner]["glyph"]:
                continue  # 已按疑似缺字记过
            cnt["vision_fragment_keys"] += 1
            add_row(图号=rec["src"].get("图号", ""), 差异类型="部分匹配(图面片段)",
                    文字内容=rec["text"], 图元句柄=dmap[owner]["handle"],
                    坐标="", 出现次数=str(rec["count"]), 匹配方式=f"对应图元文字「{dmap[owner]['text'][:40]}」",
                    建议复核="图面文字与图元文字不一致（略字/异体）；≥3.2×放大复核",
                    复核结果="待复核", 复核说明="")
            continue
        cnt["vision_only_keys"] += 1
        cnt["vision_only_tokens"] += rec["count"]
        add_row(图号=rec["src"].get("图号", ""), 差异类型="图面有_图元无", 文字内容=rec["text"],
                图元句柄="", 坐标="", 出现次数=str(rec["count"]), 匹配方式="未匹配",
                建议复核="图元文字清单无此文字：疑似视觉误读/幻觉、转曲文字、或文字位于未解析对象/XREF；回原图核对",
                复核结果="待复核", 复核说明="")

    total_keys = len(dkeys)
    exact_keys = cnt["exact_keys"]
    matched_any = exact_keys + cnt["partial_keys"] + cnt["glyph_keys"]
    summary = {
        "version": VERSION,
        "口径": "图元文字取自 maiyulao-cad query --text . --regex --limit 0 --json；视觉文字由审查者目视/放大记录；"
                "差集仅作线索，不得单独判 PASS/FAIL；判成立须≥3.2×放大复核并进视觉疑似清单。",
        "图元文字": {"token总数": sum(r["count"] for r in dmap.values()), "去重键数": total_keys},
        "视觉文字": {"token总数": sum(r["count"] for r in vmap.values()), "去重键数": len(vmap)},
        "匹配结果": {
            "精确_键": exact_keys,
            "部分匹配_键": cnt["partial_keys"],
            "疑似缺字_键": cnt["glyph_keys"],
            "图元有_图面未见_键": cnt["data_only_keys"],
            "图面有_图元无_键": cnt["vision_only_keys"],
            "图面片段_键": cnt["vision_fragment_keys"],
            "精确匹配率_%": round(exact_keys / total_keys * 100, 1) if total_keys else 0.0,
            "已匹配率_%_含部分": round(matched_any / total_keys * 100, 1) if total_keys else 0.0,
        },
        "差异行数": len(rows),
        "提示": "差异行须逐条复核回填「复核结果」（成立/误报/待人工）；成立的按既有流程进 视觉疑似清单.csv。",
    }
    return rows, summary


def write_outputs(rows: list[dict], summary: dict, out_dir: Path, data_meta: dict | None = None,
                  drawing: str = "") -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_p = out_dir / "文字视觉差集清单.csv"
    with open(csv_p, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=DIFF_COLS)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    if drawing:
        summary["图号_或文件"] = drawing
    if data_meta:
        summary["数据通道元信息"] = {
            "total": data_meta.get("total"), "returned": data_meta.get("returned"),
            "truncated": data_meta.get("truncated"), "missing_shx_fonts": data_meta.get("missing_shx_fonts"),
            "units": data_meta.get("units"), "doc_id": data_meta.get("doc_id"),
        }
        if data_meta.get("truncated"):
            summary["警告"] = "texts JSON 为分页截断结果（truncated=true），请用 --limit 0 重取全量后再比对。"
        if data_meta.get("missing_shx_fonts"):
            summary["警告_字体"] = f"缺失SHX字体 {len(data_meta['missing_shx_fonts'])} 个，图面中文可能显示为方块/空白，须以放大渲染核对。"
    json_p = out_dir / "文字视觉差集汇总.json"
    json_p.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return csv_p, json_p


def self_test() -> int:
    ok_all = True

    def chk(name: str, cond: bool):
        nonlocal ok_all
        print(f"[{'PASS' if cond else 'FAIL'}] {name}")
        ok_all = ok_all and cond

    data = [
        {"text": "GB 17945-2024", "handle": "A1", "bbox": [0, 0, 10, 10], "cx": 5, "cy": 5},
        {"text": "预留顶层景观照明", "handle": "A2", "bbox": [0, 0, 10, 10], "cx": 5, "cy": 5},
        {"text": "3APC1配电总箱", "handle": "A3", "bbox": [0, 0, 10, 10], "cx": 5, "cy": 5},
        {"text": "应急照明□", "handle": "A4", "bbox": [0, 0, 10, 10], "cx": 5, "cy": 5},
        {"text": "3APC1配电总箱", "handle": "A5", "bbox": [0, 0, 10, 10], "cx": 5, "cy": 5},
    ]
    vision = [
        {"text": "GB17945-2024", "图号": "", "区块": "", "位置": ""},     # 精确（去空白）
        {"text": "预留顶层景观明", "图号": "", "区块": "", "位置": ""},     # 部分（字符覆盖）
        {"text": "XYZZQ幻觉", "图号": "", "区块": "", "位置": ""},        # 图面有_图元无
        {"text": "应急照明□", "图号": "", "区块": "", "位置": ""},         # 疑似缺字（视觉也没漏，但含缺字符）
    ]
    rows, s = compare(data, vision)
    by = {(r["差异类型"], r["文字内容"]): r for r in rows}
    chk("精确匹配去空白(GB 17945-2024)", s["匹配结果"]["精确_键"] == 1)
    chk("部分匹配(景观照明确认覆盖)", ("部分匹配", "预留顶层景观照明") in by)
    chk("图元有_图面未见(3APC1配电总箱)", ("图元有_图面未见", "3APC1配电总箱") in by
        and by[("图元有_图面未见", "3APC1配电总箱")]["出现次数"] == "2")
    chk("图面有_图元无(XYZZQ幻觉)", ("图面有_图元无", "XYZZQ幻觉") in by)
    chk("疑似缺字优先于精确(应急照明□)", ("疑似缺字", "应急照明□") in by
        and s["匹配结果"]["疑似缺字_键"] == 1)
    # 截断/空输入容错
    rows2, s2 = compare([], [])
    chk("空输入不崩且差异0", rows2 == [] and s2["差异行数"] == 0)

    with tempfile.TemporaryDirectory(prefix="tvd-") as td:
        tp = Path(td) / "texts.json"
        tp.write_text(json.dumps({"ok": True, "total": 1, "returned": 1, "truncated": False,
                                  "entities": [{"text": "AL1", "handle_hex": "FF", "bbox": [0, 0, 2, 2]}]},
                                 ensure_ascii=False), encoding="utf-8")
        items, meta = load_texts(tp)
        chk("load_texts 读取 entities", len(items) == 1 and items[0]["handle"] == "FF" and items[0]["cx"] == 1.0)
        vp = Path(td) / "vision.csv"
        vp.write_text("图号,文字\nDS-01,AL1\nDS-01,AL2\n", encoding="utf-8-sig")
        vitems, fmt = load_vision(vp)
        chk("load_vision 识别CSV文字列", len(vitems) == 2 and fmt.startswith("csv:"))
        r3, s3 = compare(items, vitems)
        chk("CSV链路：AL1精确 / AL2图面有图元无", s3["匹配结果"]["精确_键"] == 1
            and s3["匹配结果"]["图面有_图元无_键"] == 1)
        cp, jp = write_outputs(r3, s3, Path(td) / "out")
        chk("输出CSV/JSON落盘", cp.is_file() and jp.is_file())
    print("SELF-TEST", "ALL PASS" if ok_all else "HAS FAIL")
    return 0 if ok_all else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="图元文字清单 × 图面视觉文字 差集（线索清单）")
    ap.add_argument("--texts", help="maiyulao-cad query --json 输出（可多次传）", action="append")
    ap.add_argument("--vision", help="图面视觉文字清单 CSV/JSON/TXT")
    ap.add_argument("--out-dir", help="输出目录")
    ap.add_argument("--drawing", default="", help="图号/文件标识（写入清单图号列与汇总）")
    ap.add_argument("--include-matched", action="store_true", help="已匹配(精确)行也输出到清单（默认不输出）")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if not (a.texts and a.vision and a.out_dir):
        ap.error("--texts、--vision、--out-dir 均为必需（或使用 --self-test）")
    try:
        items: list[dict] = []
        meta_merged = {"total": 0, "returned": 0, "truncated": False, "missing_shx_fonts": [], "doc_id": []}
        for tp in a.texts:
            it, m = load_texts(Path(tp))
            items += it
            meta_merged["total"] = (meta_merged["total"] or 0) + (m.get("total") or 0)
            meta_merged["returned"] = (meta_merged["returned"] or 0) + (m.get("returned") or 0)
            meta_merged["truncated"] = meta_merged["truncated"] or bool(m.get("truncated"))
            meta_merged["missing_shx_fonts"] += [f for f in (m.get("missing_shx_fonts") or [])
                                                 if f not in meta_merged["missing_shx_fonts"]]
            if m.get("doc_id"):
                meta_merged["doc_id"].append(m.get("doc_id"))
        vision, fmt = load_vision(Path(a.vision))
    except Exception as e:
        print(f"ERROR 输入读取失败: {e}", file=sys.stderr)
        return 2
    rows, summary = compare(items, vision)
    if not a.include_matched:
        pass
    summary["视觉清单格式"] = fmt
    if a.drawing:
        for r in rows:
            if not r["图号"]:
                r["图号"] = a.drawing
    cp, jp = write_outputs(rows, summary, Path(a.out_dir), data_meta=meta_merged, drawing=a.drawing)
    m = summary["匹配结果"]
    print(f"图元文字 {summary['图元文字']['token总数']} tokens/{summary['图元文字']['去重键数']} 键；"
          f"视觉文字 {summary['视觉文字']['token总数']} tokens/{summary['视觉文字']['去重键数']} 键")
    print(f"精确匹配 {m['精确_键']} 键（{m['精确匹配率_%']}%）；部分匹配 {m['部分匹配_键']}；疑似缺字 {m['疑似缺字_键']}；"
          f"图元有_图面未见 {m['图元有_图面未见_键']}；图面有_图元无 {m['图面有_图元无_键']}；图面片段 {m['图面片段_键']}")
    print(f"差异行 {len(rows)} 条 → {cp}")
    print(f"汇总 → {jp}")
    if meta_merged.get("truncated"):
        print("WARN texts JSON truncated=true，请用 --limit 0 重取全量")
    if meta_merged.get("missing_shx_fonts"):
        print(f"WARN 缺失SHX字体 {len(meta_merged['missing_shx_fonts'])} 个：{', '.join(meta_merged['missing_shx_fonts'][:6])}")
    print("提醒：差集仅为线索，不得单独判 PASS/FAIL；成立须≥3.2×放大复核并进视觉疑似清单。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
