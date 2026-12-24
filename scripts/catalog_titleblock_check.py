#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""目录↔图签双列锚点核对（拼版 DWG 目录页适配）。

register_ledger.py 的目录识别面向独立目录页文件；当目录与多张图拼在同一 DWG 时，
可能把说明正文中的 T1/T2 等表格编号误当目录行，产生大量假阳性 FAIL。
本脚本按目录页「图号列 + 图名列」的 y 坐标严格对齐提取目录条目，再与上游
可靠的图框清单（plan_sheets_text.py 输出）逐条核对：
- 按图号匹配：同号不同名 / 同名不同号（错位）/ 仅目录有 / 仅图签有；
- 只输出可定位的确定异常与待人工项，不把解析假阳性判 FAIL；
- 产出 `目录核对表-文字锚点.csv`、`目录异常清单-文字锚点.csv`、`目录核对统计.json`。

用法：
  python scripts/catalog_titleblock_check.py --texts <texts.json> --frames <01-图框清单.csv> --out <dir>
  python scripts/catalog_titleblock_check.py --self-test
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path

DNO_RE = re.compile(r"^[A-Z]{1,3}-[A-Z0-9]{1,4}$")
CATALOG_TITLE_HINT = ("说明", "系统图", "平面图", "目录", "专篇")


def load_json(path: Path) -> list[dict]:
    d = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(d, dict) and "texts" in d:
        return d["texts"]
    if isinstance(d, list):
        return d
    raise SystemExit(f"texts JSON 结构不符：{path}")


def load_frames(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def extract_catalog(texts: list[dict], dno_layer: str = "PUB_TEXT",
                    title_layer: str = "PUB_TEXT", y_tol: float = 20.0) -> list[dict]:
    """从双列目录文字中按 y 对齐配对 (目录图号, 目录图名)。不猜、不补缺行。"""
    dnos = [t for t in texts if t.get("layer") == dno_layer
            and DNO_RE.fullmatch((t.get("text") or "").strip())]
    titles = [t for t in texts if t.get("layer") == title_layer
              and (t.get("text") or "").strip()
              and any(k in t["text"] for k in CATALOG_TITLE_HINT)]
    if not dnos or not titles:
        return []
    # 同一 y 带内取 x 最大者为图号列、x 最小者为图名列（实测目录图号列在右、图名列在左）
    bands: dict[int, tuple[list[dict], list[dict]]] = {}
    for t in dnos + titles:
        band = round(float(t["y"]) / y_tol) * y_tol
        bands.setdefault(band, ([], []))
        bands[band][0 if t in dnos else 1].append(t)
    out = []
    for band in sorted(bands, reverse=True):
        ds, ts = bands[band]
        if not ds or not ts:
            continue
        # 目录标题行（右侧无图号列）不录
        d = max(ds, key=lambda a: float(a["x"]))
        t = min(ts, key=lambda a: float(a["x"]))
        if abs(float(d["y"]) - float(t["y"])) > y_tol:
            continue
        out.append(dict(行y=round(float(d["y"])), 目录图号=d["text"].strip(),
                        目录图名=t["text"].strip(), 图号x=round(float(d["x"])),
                        图名x=round(float(t["x"]))))
    return out


def check(catalog: list[dict], frames: list[dict]) -> tuple[list[dict], list[dict], dict]:
    by_dno = {r["图号"].strip().upper(): r for r in frames if r.get("图号")}
    by_title = {r["图名"].strip(): r for r in frames if r.get("图名")}
    cat_dnos = {r["目录图号"].upper() for r in catalog}
    rows: list[dict] = []
    errs: list[dict] = []
    for c in catalog:
        dno, title = c["目录图号"], c["目录图名"]
        fr = by_dno.get(dno.upper())
        result = "一致"
        note = ""
        if fr is None:
            same_title = by_title.get(title)
            if same_title:
                result = "不一致（图号错位）"
                note = f"同名图签图号={same_title['图号']}（目录写 {dno}）"
                errs.append(dict(异常类型="目录图号与图签不一致", 目录图号=dno, 目录图名=title,
                                 图签图号=same_title["图号"], 图签图名=title,
                                 定位=f"目录行y={c['行y']}；图签坐标={fr and '' or same_title.get('坐标范围','')}",
                                 异常状态="确定异常", 判定依据="图名逐字相同的图签图号与目录图号不同",
                                 建议处置="人工核目录图号列是否错位/漏列，不得自动改图签或目录"))
            else:
                result = "目录有_图签无"
                errs.append(dict(异常类型="目录有_图签无", 目录图号=dno, 目录图名=title,
                                 图签图号="", 图签图名="", 定位=f"目录行y={c['行y']}",
                                 异常状态="确定异常", 判定依据="目录条目在已收图签中无对应",
                                 建议处置="核对是否漏收图纸或目录为旧版"))
        elif fr.get("图名", "").strip() != title:
            result = "不一致（图名）"
            errs.append(dict(异常类型="目录图名与图签不一致", 目录图号=dno, 目录图名=title,
                             图签图号=dno, 图签图名=fr["图名"],
                             定位=f"目录行y={c['行y']}", 异常状态="确定异常",
                             判定依据="图号相同但图名文字不同",
                             建议处置="人工核目录与图签版本，以现行图签为准"))
        rows.append(dict(目录行y=c["行y"], 目录图号=dno, 目录图名=title,
                         对应图签图号=fr["图号"] if fr else "",
                         对应图签图名=fr["图名"] if fr else "",
                         核对结果=result, 备注=note))
    for fr in frames:
        dno = (fr.get("图号") or "").strip()
        if dno and dno.upper() not in cat_dnos:
            errs.append(dict(异常类型="图签有_目录无", 目录图号="", 目录图名="",
                             图签图号=dno, 图签图名=fr.get("图名", ""),
                             定位=f"图签坐标={fr.get('xmin')},{fr.get('ymin')},{fr.get('xmax')},{fr.get('ymax')}",
                             异常状态="确定异常", 判定依据="已收图签未出现在目录中",
                             建议处置="核对目录是否漏列/旧版"))
    stats = dict(目录条目=len(catalog), 图签框数=len(frames),
                 一致=sum(1 for r in rows if r["核对结果"] == "一致"),
                 确定异常=len(errs),
                 异常类型分布={k: sum(1 for e in errs if e["异常类型"] == k)
                            for k in sorted({e["异常类型"] for e in errs})})
    return rows, errs, stats


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def main() -> int:
    ap = argparse.ArgumentParser(description="目录↔图签双列锚点核对")
    ap.add_argument("--texts", type=Path)
    ap.add_argument("--frames", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        tx = [
            {"text": "D-01", "layer": "PUB_TEXT", "x": 100, "y": 300},
            {"text": "动力配电平面图", "layer": "PUB_TEXT", "x": 0, "y": 300},
            {"text": "D-02", "layer": "PUB_TEXT", "x": 100, "y": 200},
            {"text": "照明平面图", "layer": "PUB_TEXT", "x": 0, "y": 200},
            {"text": "T1", "layer": "DQ", "x": 50, "y": 100},
        ]
        fr = [{"图号": "D-01", "图名": "动力配电平面图", "xmin": "0", "ymin": "0", "xmax": "10", "ymax": "10"},
              {"图号": "D-03", "图名": "照明平面图", "xmin": "20", "ymin": "0", "xmax": "30", "ymax": "10"}]
        cat = extract_catalog(tx)
        assert len(cat) == 2, cat
        rows, errs, st = check(cat, fr)
        assert st["一致"] == 1 and st["异常类型分布"]["目录图号与图签不一致"] == 1, st
        assert st["异常类型分布"]["图签有_目录无"] == 1, st
        print("catalog_titleblock_check.py --self-test OK（双列对齐、图号错位与漏列检出）")
        return 0
    if not (args.texts and args.frames and args.out):
        ap.error("需 --texts --frames --out 或 --self-test")
    cat = extract_catalog(load_json(args.texts))
    rows, errs, st = check(cat, load_frames(args.frames))
    write_csv(args.out / "目录核对表-文字锚点.csv", rows)
    write_csv(args.out / "目录异常清单-文字锚点.csv", errs)
    (args.out / "目录核对统计.json").write_text(
        json.dumps(st, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"目录核对 {st['目录条目']} 条 / 图签 {st['图签框数']} 框：一致 {st['一致']} / 确定异常 {st['确定异常']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
