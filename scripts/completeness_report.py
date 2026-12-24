#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""解析完整性报告（阶段 3 · shared/cad-parser）。

读 `normalize_cad.py` 产出的 `<stem>.parsed.json` / `parsed_manifest.json`，输出：
- 解析完整性报告.csv（逐文件一行计数）
- 解析完整性报告.md（含「计数口径」逐条定义 + 逐文件表 + 完整性事项）
- 解析完整性汇总.json（合计与失败清单）

计数口径（不得混数，报告内逐条写明）：
1. 顶层实体总数 = inspect.visible_entities = entity_types 分类计数合计；不一致即标「计数一致=否」。
2. entity_rows 条数 = 可枚举实体行，不含 ATTDEF/UNKNOWN，可小于顶层实体数，不得拿 rows 当实体总数。
3. 顶层文字实体 = entity_types.TEXT + MTEXT；展开文字片段 = inspect.texts_total
   （含块内文字与拆行），两者不得混数。
4. 块实例 = 顶层 INSERT 实体数；展开实例 = query --instances（含嵌套与属性），两者口径不同。
5. 未知实体分两层：probe.unknown_entities（解析记录层）vs entity_types.UNKNOWN（顶层可见层）。
6. 天正：suspected / markers / enabler 匹配数；官方解码范围仅管道/柱/尺寸，电气符号未承诺。
7. 单位与比例：measure.units（insunits）+ calibrated_scale；缺失即「未确认/未校准」。
8. 外部参照缺失取 xrefs.missing；字体缺失取 missing_shx_fonts；OLE 记 records/extracted/not_extracted。
9. 失败清单来自 parsed_manifest.json failures，不静默跳过。

用法：
  python scripts/completeness_report.py --dir <parsed 输出目录> --out <报告目录>
  python scripts/completeness_report.py --self-test
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import normalize_cad as nc  # noqa: E402

FIELDS = [
    "序号", "文件名", "源文件哈希", "解析状态", "顶层实体总数", "分类计数合计", "计数一致",
    "顶层TEXT", "顶层MTEXT", "顶层文字实体数", "展开文字片段数", "块实例顶层", "块实例展开",
    "含属性实例", "未知实体_记录层", "未知实体_顶层", "天正enabler匹配", "天正疑似",
    "缺失SHX字体数", "缺失XREF数", "OLE记录数", "OLE未提取", "单位", "单位确认", "单位来源",
    "比例校准", "比例来源", "降级标记", "降级原因", "警告数", "备注",
]

KOUJING = [
    "顶层实体总数 = inspect.visible_entities = entity_types 分类计数合计（不等即标「计数一致=否」）。",
    "entity_rows 条数 = 可枚举实体行，不含 ATTDEF/UNKNOWN，可小于顶层实体数；不得拿 entity_rows 当实体总数。",
    "顶层文字实体 = entity_types.TEXT + MTEXT；展开文字片段 = inspect.texts_total（含块内文字与拆行）；两者不得混数。",
    "块实例：顶层 INSERT 实体数 vs query --instances 展开实例（含嵌套、含属性），两者口径不同、不得互代。",
    "未知实体分两层：probe.unknown_entities（解析记录层）vs entity_types.UNKNOWN（顶层可见层），实测可不等。",
    "天正：probe.tianzheng_suspected / tianzheng_markers / custom_object_enablers 匹配数；官方解码范围仅管道/柱/尺寸，电气天正符号未承诺。",
    "单位与比例：measure.units（insunits）确认单位；calibrated_scale 为尺寸标注校准，缺失即「未确认/未校准」，不得估数。",
    "外部参照缺失取 xrefs.missing；字体缺失取 missing_shx_fonts；OLE 记 records / extracted / not_extracted；图框数一律以 drawing-registry 注册表为准。",
    "解析失败清单来自 parsed_manifest.json failures（文件、阶段、原因、退出码），失败文件不静默跳过。",
]


def _load(parsed_dir: Path) -> tuple[dict | None, list[dict], list[dict]]:
    """返回 (manifest, docs, failures)。docs 元素为 (文件名, doc)。"""
    manifest = None
    mp = parsed_dir / "parsed_manifest.json"
    if mp.is_file():
        manifest = json.loads(mp.read_text(encoding="utf-8"))
    docs: list[tuple[str, dict]] = []
    seen = set()
    if manifest:
        for it in manifest.get("items") or []:
            pp = it.get("parsed_path")
            if it.get("ok") and pp and Path(pp).is_file():
                docs.append((it["file_name"], json.loads(Path(pp).read_text(encoding="utf-8"))))
                seen.add(Path(pp).resolve())
    for p in sorted(parsed_dir.glob("*.parsed.json")):
        if p.resolve() in seen:
            continue
        docs.append((p.name.replace(".parsed.json", ".dwg"), json.loads(p.read_text(encoding="utf-8"))))
    failures = list((manifest or {}).get("failures") or [])
    return manifest, docs, failures


def _row(idx: int, name: str, doc: dict) -> dict:
    src = doc.get("source") or {}
    top = (doc.get("entities") or {}).get("top_level") or {}
    rows = (doc.get("entities") or {}).get("rows") or {}
    tx = doc.get("texts") or {}
    bl = (doc.get("blocks") or {}).get("instances") or {}
    un = doc.get("unknown") or {}
    ole = doc.get("ole") or {}
    u = doc.get("units") or {}
    cal = u.get("calibrated_scale") or {}
    top_count, type_sum = top.get("count"), top.get("type_sum")
    consistent = bool(top_count is not None and type_sum is not None and int(top_count) == int(type_sum))
    notes = []
    if not consistent:
        notes.append(f"顶层计数不一致 visible={top_count}/分类合计={type_sum}")
    if (doc.get("source") or {}).get("readonly_ok") is False:
        notes.append("源文件哈希前后不一致")
    if rows.get("count") is not None and rows.get("reported_total") is not None \
            and rows.get("count") != rows.get("reported_total"):
        notes.append("entity_rows 实际条数与 reported_total 不符")
    if doc.get("warnings"):
        notes.append("；".join(str(w) for w in doc["warnings"])[:200])
    deg = doc.get("degraded") or {}
    return {
        "序号": idx,
        "文件名": name,
        "源文件哈希": (src.get("sha256") or "")[:16],
        "解析状态": "成功",
        "顶层实体总数": top_count,
        "分类计数合计": type_sum,
        "计数一致": "是" if consistent else "否",
        "顶层TEXT": tx.get("top_level_text_entity_count"),
        "顶层MTEXT": tx.get("top_level_mtext_entity_count"),
        "顶层文字实体数": (tx.get("top_level_text_entity_count") or 0) + (tx.get("top_level_mtext_entity_count") or 0),
        "展开文字片段数": tx.get("expanded_count"),
        "块实例顶层": (doc.get("blocks") or {}).get("insert_top_level_count"),
        "块实例展开": bl.get("count"),
        "含属性实例": bl.get("with_attributes"),
        "未知实体_记录层": un.get("probe_unknown_entities"),
        "未知实体_顶层": un.get("top_level_unknown"),
        "天正enabler匹配": un.get("enabler_matched_total"),
        "天正疑似": "是" if (doc.get("tianzheng") or {}).get("suspected") else "否",
        "缺失SHX字体数": (doc.get("missing_resources") or {}).get("shx_font_count"),
        "缺失XREF数": len((doc.get("xrefs") or {}).get("missing") or []),
        "OLE记录数": ole.get("records_count"),
        "OLE未提取": ole.get("not_extracted"),
        "单位": u.get("insunits_name") or "未确认",
        "单位确认": "是" if u.get("unit_confirmed") else "否",
        "单位来源": u.get("units_source") or "",
        "比例来源": u.get("scale_source") or "",
        "比例校准": (f"value={cal.get('value')} n_dims={cal.get('n_dims')} confidence={cal.get('confidence')}"
                   if cal else "未校准"),
        "降级标记": "是" if deg.get("flag") else "否",
        "降级原因": "；".join(deg.get("reasons") or []),
        "警告数": len(doc.get("warnings") or []),
        "备注": "；".join(notes),
    }


def build_report(parsed_dir: Path, out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest, docs, failures = _load(parsed_dir)
    rows = [_row(i + 1, name, doc) for i, (name, doc) in enumerate(docs)]
    # 失败文件也逐行列明（不静默跳过）
    for j, f in enumerate(failures):
        r = {k: "" for k in FIELDS}
        r.update({"序号": len(rows) + 1, "文件名": f.get("file_name", ""), "解析状态": "失败",
                  "计数一致": "—", "备注": f"{f.get('stage', '')}: {f.get('error', '')}"})
        rows.append(r)

    with (out_dir / "解析完整性报告.csv").open("w", encoding="utf-8-sig", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)

    parser = (manifest or {}).get("parser") or {}
    total = {
        "文件数": len(rows),
        "成功数": sum(1 for r in rows if r["解析状态"] == "成功"),
        "失败数": sum(1 for r in rows if r["解析状态"] == "失败"),
        "计数不一致文件数": sum(1 for r in rows if r["计数一致"] == "否"),
        "顶层实体合计": sum(int(r["顶层实体总数"]) for r in rows if r["顶层实体总数"] not in ("", None)),
        "展开文字片段合计": sum(int(r["展开文字片段数"]) for r in rows if r["展开文字片段数"] not in ("", None)),
        "缺失SHX字体数合计": sum(int(r["缺失SHX字体数"]) for r in rows if r["缺失SHX字体数"] not in ("", None)),
        "缺失XREF合计": sum(int(r["缺失XREF数"]) for r in rows if r["缺失XREF数"] not in ("", None)),
        "OLE记录合计": sum(int(r["OLE记录数"]) for r in rows if r["OLE记录数"] not in ("", None)),
        "降级文件数": sum(1 for r in rows if r["降级标记"] == "是"),
        "单位未确认文件数": sum(1 for r in rows if r.get("单位确认") == "否"),
        "解析器": parser, "生成时间": datetime.now().astimezone().isoformat(timespec="seconds"),
        "失败清单": failures,
    }
    (out_dir / "解析完整性汇总.json").write_text(
        json.dumps(total, ensure_ascii=False, indent=1), encoding="utf-8")

    L = ["# 解析完整性报告", "",
         f"- 生成时间：{total['生成时间']}",
         f"- 解析器：{parser.get('name', 'maiyulao-cad')} {parser.get('version', '')}",
         f"- 文件数：{total['文件数']}（成功 {total['成功数']} / 失败 {total['失败数']}）",
         f"- 口径说明：本报告只记录解析完整性事实，不宣称图纸内容无遗漏、不替代人工看图。", "",
         "## 一、计数口径（不得混数）", ""]
    L += [f"{i + 1}. {s}" for i, s in enumerate(KOUJING)]
    L += ["", "## 二、逐文件计数", "",
          "| # | 文件名 | 顶层实体 | 分类合计 | 一致 | TEXT+MTEXT | 展开文字片段 | INSERT 顶层 | 实例展开(含属性) | 未知(记录/顶层) | 字体缺失 | XREF 缺失 | OLE(未提取) | 单位(确认) | 降级 |",
          "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        if r["解析状态"] != "成功":
            L.append(f"| {r['序号']} | {r['文件名']} | 失败 | — | — | — | — | — | — | — | — | — | — | — | {r['备注']} |")
            continue
        L.append(f"| {r['序号']} | {r['文件名']} | {r['顶层实体总数']} | {r['分类计数合计']} | {r['计数一致']} | "
                 f"{r['顶层文字实体数']} | {r['展开文字片段数']} | {r['块实例顶层']} | "
                 f"{r['块实例展开']}({r['含属性实例']}) | {r['未知实体_记录层']}/{r['未知实体_顶层']} | "
                 f"{r['缺失SHX字体数']} | {r['缺失XREF数']} | {r['OLE记录数']}({r['OLE未提取']}) | "
                 f"{r['单位']}({r['单位确认']}) | {r['降级标记']} |")
    L += ["", "## 三、完整性事项", ""]
    L.append("- **天正实体**：")
    for name, doc in docs:
        tz = doc.get("tianzheng") or {}
        L.append(f"  - {name}：疑似={'是' if tz.get('suspected') else '否'}；标记 "
                 f"{', '.join(tz.get('markers') or []) or '无'}；enabler 匹配 "
                 f"{(doc.get('unknown') or {}).get('enabler_matched_total')}；范围：{tz.get('decoded_scope')}")
    L.append("- **外部参照（XREF）缺失**：")
    any_x = False
    for name, doc in docs:
        miss = (doc.get("xrefs") or {}).get("missing") or []
        if miss:
            any_x = True
            L.append(f"  - {name}：{json.dumps(miss, ensure_ascii=False)[:300]}")
    if not any_x:
        L.append("  - 全部文件未报缺失外部参照（xrefs.missing 为空）。")
    L.append("- **字体缺失（SHX）**：")
    for name, doc in docs:
        shx = (doc.get("missing_resources") or {}).get("shx_fonts") or []
        if shx:
            L.append(f"  - {name}：{len(shx)} 个，如 {', '.join(shx[:8])}（渲染时字体回退，字宽/字位可能偏移，须看渲染原图复核）")
    L.append("- **单位与比例确认**：")
    for name, doc in docs:
        u = doc.get("units") or {}
        cal = u.get("calibrated_scale") or {}
        L.append(f"  - {name}：{u.get('insunits_name') or '未确认'}（确认={'是' if u.get('unit_confirmed') else '否'}；"
                 f"units 来源 {u.get('units_source') or '—'}，scale_source={u.get('scale_source') or '—'}）；"
                 f"calibrated_scale={cal.get('value')}（n_dims={cal.get('n_dims')}，confidence={cal.get('confidence')}）；"
                 f"{'单位已由 INSUNITS 确认' if u.get('unit_confirmed') else 'INSUNITS 未给单位：仅能参照标注校准值，不得直接引用面积/长度米制数值'}")
    L.append("- **未知实体 / OLE 记录**：")
    for name, doc in docs:
        un, ole = doc.get("unknown") or {}, doc.get("ole") or {}
        L.append(f"  - {name}：未知记录层 {un.get('probe_unknown_entities')} / 顶层 {un.get('top_level_unknown')}；"
                 f"OLE 记录 {ole.get('records_count')}（已提取 {ole.get('extracted')} / 未提取 {ole.get('not_extracted')}）")
    L += ["", "## 四、解析失败清单", ""]
    if failures:
        L += ["| 文件 | 阶段 | 原因 |", "| --- | --- | --- |"]
        L += [f"| {f.get('file_name')} | {f.get('stage')} | {str(f.get('error', ''))[:200]} |" for f in failures]
    else:
        L.append("无（全部文件解析成功或已逐行登记）。")
    L += ["", "## 五、结论", "",
          f"- 解析成功 {total['成功数']}/{total['文件数']}；计数不一致 {total['计数不一致文件数']} 个；"
          f"降级文件 {total['降级文件数']} 个（降级原因见逐文件表）；单位未确认 {total['单位未确认文件数']} 个。",
          "- 图框数不得以 inspect.frames.frame_count 代替 drawing-registry 注册表数（见 parsed.json frames.registry）。"]
    (out_dir / "解析完整性报告.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    return total


def self_test() -> int:
    failures = 0

    def chk(name: str, ok: bool, detail: str = ""):
        nonlocal failures
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail and not ok else ""))
        if not ok:
            failures += 1

    with tempfile.TemporaryDirectory() as td:
        t = Path(td)
        pd = t / "parsed"
        pd.mkdir()
        ri, rm, rinst = nc._fixture_raw()
        src = {"file_name": "a.dwg", "path": "a.dwg", "sha256": "a" * 64, "size_bytes": 1,
               "sha256_after": "a" * 64, "readonly_ok": True}
        doc = nc.normalize_doc(ri, rm, rinst, src, {"name": "maiyulao-cad", "version": "test"})
        (pd / "a.parsed.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        # 故意造一个计数不一致 + 失败清单
        doc2 = json.loads(json.dumps(doc))
        doc2["source"]["file_name"] = "b.dwg"
        doc2["entities"]["top_level"]["count"] = 999
        (pd / "b.parsed.json").write_text(json.dumps(doc2, ensure_ascii=False), encoding="utf-8")
        (pd / "parsed_manifest.json").write_text(json.dumps({
            "parser": {"name": "maiyulao-cad", "version": "test"},
            "items": [{"file_name": "a.dwg", "ok": True, "parsed_path": str(pd / "a.parsed.json")}],
            "failures": [{"file_name": "c.dwg", "stage": "inspect", "error": "exit=1 模拟失败"}],
        }, ensure_ascii=False), encoding="utf-8")
        tot = build_report(pd, t / "out")
        rows = list(csv.DictReader((t / "out" / "解析完整性报告.csv").open(encoding="utf-8-sig")))
        md = (t / "out" / "解析完整性报告.md").read_text(encoding="utf-8")
        chk("逐文件行数 = 2 成功/扫描 + 1 失败", len(rows) == 3, f"实际 {len(rows)}")
        chk("成功数/失败数统计正确", tot["成功数"] == 2 and tot["失败数"] == 1, str(tot))
        chk("计数不一致被标记", tot["计数不一致文件数"] == 1
            and any(r["计数一致"] == "否" for r in rows))
        chk("失败文件逐行列明且带原因", any(r["解析状态"] == "失败" and "模拟失败" in r["备注"] for r in rows))
        chk("顶层文字实体与展开文字片段分列取值（2 vs 4）",
            rows[0]["顶层文字实体数"] == "2" and rows[0]["展开文字片段数"] == "4")
        chk("口径说明写入报告（9 条，含不得混数关键词）",
            all(k in md for k in ("计数口径（不得混数）", "entity_rows", "texts_total",
                                  "--instances", "unknown_entities", "电气天正符号未承诺",
                                  "calibrated_scale", "失败清单")))
        chk("失败清单写入 markdown", "c.dwg" in md and "模拟失败" in md)
        chk("汇总 json 字段齐全", all(k in tot for k in ("文件数", "成功数", "失败数", "失败清单")))
    print("自测结果：" + ("全部通过" if failures == 0 else f"{failures} 项失败"))
    return 1 if failures else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="解析完整性报告（计数口径 + 完整性事项 + 失败清单）")
    ap.add_argument("--dir", type=Path, help="normalize_cad 输出目录")
    ap.add_argument("--out", type=Path, help="报告输出目录")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if not args.dir or not args.out:
        ap.error("需要 --dir 与 --out")
    tot = build_report(args.dir, args.out)
    print(f"解析完整性：文件 {tot['文件数']}（成功 {tot['成功数']} / 失败 {tot['失败数']}）；"
          f"计数不一致 {tot['计数不一致文件数']}；顶层实体合计 {tot['顶层实体合计']}；"
          f"展开文字片段合计 {tot['展开文字片段合计']}；字体缺失合计 {tot['缺失SHX字体数合计']}")
    return 0 if tot["失败数"] == 0 and tot["计数不一致文件数"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
