#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""渲染标准化（阶段 3 · shared/render-engine）。

统一封装 `maiyulao-cad render`，只做三件事：固定参数、产物可回溯、索引可查。
参数固化（默认且记录在 render_meta.json.params）：
  theme=color、max_px=2200、max_kb=2000、format=jpg、区域分幅重叠 overlap=15%。

三类渲染：
- overview：整图（不加 bbox）
- frames：分图框（图框取自 drawing-registry 注册表；无注册表才回退 inspect 启发式并标 warning）
- region：指定 CAD 世界坐标 bbox 的区域；可分幅（--region-cols/--region-rows），相邻幅重叠 15%
每条渲染记录写进 <out>/tiles_index.csv|.json，字段含 render_id、图号、drawing_id、图框序号、
CAD 世界 bbox、像素尺寸、主题/参数、图片文件哈希、源文件哈希——任一结论可按 meta 重新渲染同一区域。
原文件只读：渲染前后各算一次 sha256，不一致记入 failures。

用法：
  python scripts/render_std.py --file <a.dwg> --out-dir <dir> [--frames-csv 图纸注册表.csv]
  python scripts/render_std.py --file <a.dwg> --out-dir <dir> --mode region --bbox "x0,y0,x1,y1" --region-cols 2 --region-rows 2
  python scripts/render_std.py --self-test
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import normalize_cad as nc  # noqa: E402

SCHEMA_VERSION = "1.0.0"
DEFAULTS = {
    "theme": "color",
    "max_px": 2200,
    "max_kb": 2000,
    "format": "jpg",
    "overlap": 0.15,
}
DEFAULT_NOTE = "参数固化：分幅重叠 15%、theme color、max-px 2200（见 references/图元级核查接口说明.md 第六节）"
TILES_FIELDS = [
    "render_id", "kind", "file_name", "drawing_id", "drawing_no", "frame_index", "bbox",
    "px_width", "px_height", "theme", "max_px", "overlap", "tile_col", "tile_row",
    "out_path", "rel_path", "image_sha256", "size_kb", "source_sha256",
    "render_backend", "degraded_reasons", "font_source", "created_at",
]
KINDS = ("overview", "frames", "region")


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _safe_name(s: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\s]+', "_", str(s or "").strip())
    return s.strip("._") or "NA"


def _fmt_num(x: float) -> str:
    return f"{x:.3f}".rstrip("0").rstrip(".")


def parse_bbox(s: str) -> list[float]:
    try:
        parts = [float(p) for p in str(s).replace("，", ",").split(",")]
    except ValueError as e:
        raise ValueError(f"bbox 非法：{s!r}（应为 x0,y0,x1,y1）") from e
    if len(parts) != 4:
        raise ValueError(f"bbox 需 4 个数：{s!r}")
    x0, y0, x1, y1 = parts
    if x1 <= x0 or y1 <= y0:
        raise ValueError(f"bbox 范围非法（需 x1>x0 且 y1>y0）：{s!r}")
    return [x0, y0, x1, y1]


def tile_bbox(bbox: list[float], cols: int, rows: int, overlap: float) -> list[dict]:
    """把 bbox 分成 cols×rows 块；相邻块重叠 overlap（占单块步长的比例），末块裁剪到边界。"""
    cols, rows = max(1, int(cols)), max(1, int(rows))
    overlap = max(0.0, min(float(overlap), 0.9))
    x0, y0, x1, y1 = [float(v) for v in bbox]
    w, h = x1 - x0, y1 - y0
    step_x, step_y = w / cols, h / rows
    tw, th = step_x * (1 + overlap), step_y * (1 + overlap)
    out = []
    for r in range(rows):
        for c in range(cols):
            tx0 = x0 + c * step_x
            ty0 = y0 + r * step_y
            tx1 = min(tx0 + tw, x1) if cols > 1 else x1
            ty1 = min(ty0 + th, y1) if rows > 1 else y1
            out.append({"tile_row": r + 1, "tile_col": c + 1,
                        "bbox": [round(tx0, 3), round(ty0, 3), round(tx1, 3), round(ty1, 3)]})
    return out


def frames_from_registry(registry_csv: Path, file_name: str) -> list[dict]:
    rows = []
    with registry_csv.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if (r.get("文件名") or "").strip() != file_name:
                continue
            try:
                bbox = parse_bbox(r.get("坐标范围") or "")
            except ValueError:
                continue
            rows.append({
                "drawing_id": (r.get("drawing_id") or "").strip(),
                "frame_index": int(str(r.get("图框序号") or len(rows) + 1).strip() or len(rows) + 1),
                "drawing_no": (r.get("图号") or "").strip(),
                "bbox": bbox,
            })
    rows.sort(key=lambda x: x["frame_index"])
    return rows


def frames_from_inspect(cad_bin: str, file: Path) -> list[dict]:
    raw = nc._run_json([cad_bin, "inspect", str(file), "--json"], "inspect")
    ins = nc._split_inspect(raw)
    out = []
    for f in (ins.get("frames") or {}).get("frames") or []:
        bb = f.get("bbox")
        if not (isinstance(bb, list) and len(bb) == 4):
            continue
        out.append({"drawing_id": "", "frame_index": int(f.get("index") or len(out) + 1),
                    "drawing_no": f.get("drawing_no") or "", "bbox": [float(v) for v in bb]})
    return out


def _render_one(cad_bin: str, file: Path, out_path: Path, bbox: list[float] | None,
                params: dict, timeout: int = 600) -> dict:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        out_path.unlink()
    cmd = [cad_bin, "render", str(file), "-o", str(out_path), "--theme", params["theme"],
           "--max-px", str(params["max_px"]), "--max-kb", str(params["max_kb"]), "--json"]
    if bbox is not None:
        cmd.append("--bbox=" + ",".join(_fmt_num(v) for v in bbox))
    r = nc._run_json(cmd, "render", timeout=timeout)
    if not out_path.is_file():
        raise nc.NormalizeError("render", f"render 返回 ok 但文件未生成：{out_path}")
    return {
        "px_width": r.get("width"), "px_height": r.get("height"),
        "size_kb": r.get("size_kb"), "render_backend": r.get("render_backend"),
        "degraded": r.get("degraded_reasons") or [], "font_source": r.get("font_source"),
        "ok": True,
    }


def _img_sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def merge_index(index_path: Path, new_entries: list[dict], replace_keys: list[tuple]) -> list[dict]:
    """按 (file_name, kind, drawing_id/frame_index/tile 定位键) 替换旧条目，保证重复运行不重复。"""
    old: list[dict] = []
    if index_path.is_file():
        try:
            old = json.loads(index_path.read_text(encoding="utf-8")).get("entries", [])
        except (json.JSONDecodeError, OSError):
            old = []
    drop = set()
    for e in old:
        for k in replace_keys:
            if (e.get("file_name"), e.get("kind")) == (k[0], k[1]) and e.get(k[2]) == k[3]:
                drop.add(e.get("render_id"))
                break
    kept = [e for e in old if e.get("render_id") not in drop]
    merged = kept + new_entries
    index_path.write_text(json.dumps({"schema_version": SCHEMA_VERSION, "entries": merged},
                                     ensure_ascii=False, indent=1), encoding="utf-8")
    csv_path = index_path.with_suffix(".csv")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=TILES_FIELDS)
        w.writeheader()
        for e in merged:
            w.writerow({k: e.get(k, "") for k in TILES_FIELDS})
    return merged


def render_file(file: Path, out_dir: Path, cad_bin: str, modes: list[str],
                frames_csv: Path | None = None, bbox: list[float] | None = None,
                region_cols: int = 1, region_rows: int = 1, params: dict | None = None,
                dry_run: bool = False) -> dict:
    if not file.is_file():
        raise nc.NormalizeError("input", f"源文件不存在：{file}")
    params = {**DEFAULTS, **(params or {})}
    params["fixed"] = True
    params["note"] = DEFAULT_NOTE
    out_dir.mkdir(parents=True, exist_ok=True)
    sha_before = nc.sha256_file(file)
    h8 = sha_before[:8]
    ver = nc._parser_version(cad_bin)
    warnings: list[str] = []
    failures: list[dict] = []
    new_entries: list[dict] = []
    replace_keys: list[tuple] = []
    stem_safe = _safe_name(file.stem)

    def emit(kind: str, rid: str, out_path: Path, bb: list[float] | None,
             meta: dict, tile: tuple[int, int] | None = None):
        rel = out_path.relative_to(out_dir).as_posix()
        e = {
            "render_id": rid, "kind": kind, "file_name": file.name,
            "drawing_id": meta.get("drawing_id", ""), "drawing_no": meta.get("drawing_no", ""),
            "frame_index": meta.get("frame_index", ""),
            "bbox": ",".join(_fmt_num(v) for v in bb) if bb else "",
            "px_width": meta.get("px_width"), "px_height": meta.get("px_height"),
            "theme": params["theme"], "max_px": params["max_px"], "overlap": params["overlap"],
            "tile_col": tile[1] if tile else "", "tile_row": tile[0] if tile else "",
            "out_path": str(out_path.resolve()), "rel_path": rel,
            "image_sha256": meta.get("image_sha256", ""), "size_kb": meta.get("size_kb", ""),
            "source_sha256": sha_before, "render_backend": meta.get("render_backend", ""),
            "degraded_reasons": ";".join(meta.get("degraded") or []),
            "font_source": meta.get("font_source") or "",
            "created_at": _now(),
        }
        new_entries.append(e)

    def do_render(kind: str, rid: str, out_path: Path, bb: list[float] | None, meta: dict,
                  tile: tuple[int, int] | None = None):
        if dry_run:
            m = {"px_width": None, "px_height": None, "size_kb": None, "image_sha256": "",
                 "render_backend": "", "degraded": [], "font_source": ""}
            emit(kind, rid, out_path, bb, {**meta, **m}, tile)
            return
        try:
            r = _render_one(cad_bin, file, out_path, bb, params)
            r["image_sha256"] = _img_sha(out_path)
            emit(kind, rid, out_path, bb, {**meta, **r}, tile)
        except nc.NormalizeError as e:
            failures.append({"render_id": rid, "stage": e.stage, "error": str(e)})

    # 1) overview
    if "overview" in modes:
        do_render("overview", f"RD-{h8}-O-01", out_dir / "overviews" / f"{stem_safe}_overview.{params['format']}",
                  None, {})
        replace_keys.append((file.name, "overview", "render_id", f"RD-{h8}-O-01"))

    # 2) frames
    if "frames" in modes:
        frames = []
        src = ""
        if frames_csv and frames_csv.is_file():
            frames = frames_from_registry(frames_csv, file.name)
            src = "drawing-registry"
        if not frames:
            if frames_csv:
                warnings.append("注册表中无该文件图框记录，回退 inspect 启发式图框（可能少计）")
            else:
                warnings.append("未提供 --frames-csv，回退 inspect 启发式图框（图框数不得报 frame_count）")
            if not dry_run:
                try:
                    frames = frames_from_inspect(cad_bin, file)
                    src = "inspect-fallback"
                except nc.NormalizeError as e:
                    failures.append({"render_id": f"RD-{h8}-F", "stage": e.stage, "error": str(e)})
        for fm in frames:
            idx = int(fm["frame_index"] or 0)
            dno = _safe_name(fm.get("drawing_no") or f"F{idx:03d}")
            out = out_dir / "frames" / f"F{idx:03d}_{dno}.{params['format']}"
            rid = f"RD-{h8}-F-{idx:03d}"
            do_render("frames", rid, out, fm["bbox"],
                      {"drawing_id": fm.get("drawing_id", ""), "drawing_no": fm.get("drawing_no", ""),
                       "frame_index": idx}, tile=None)
            replace_keys.append((file.name, "frames", "frame_index", idx))
        if frames and src == "inspect-fallback":
            warnings.append(f"frames 来源：inspect-fallback（{len(frames)} 框，可能少计，须以注册表为准）")

    # 3) region（可重叠分幅）
    if "region" in modes:
        if not bbox:
            if modes == ["region"]:
                warnings.append("region 模式未给 --bbox，跳过")
        else:
            tiles = tile_bbox(bbox, region_cols, region_rows, params["overlap"])
            for i, t in enumerate(tiles, 1):
                r, c = t["tile_row"], t["tile_col"]
                if len(tiles) > 1:
                    out = out_dir / "regions" / f"{stem_safe}_region_r{r}_c{c}.{params['format']}"
                else:
                    out = out_dir / "regions" / f"{stem_safe}_region.{params['format']}"
                rid = f"RD-{h8}-R-{i:02d}"
                do_render("region", rid, out, t["bbox"], {"tile_col": c, "tile_row": r},
                          tile=(r, c) if len(tiles) > 1 else None)
                replace_keys.append((file.name, "region", "render_id", rid))

    sha_after = nc.sha256_file(file)
    readonly_ok = sha_before == sha_after
    if not readonly_ok:
        failures.append({"render_id": "-", "stage": "readonly",
                         "error": "渲染前后源文件哈希不一致（原文件被改动）"})
    meta_path = out_dir / f"{stem_safe}.render_meta.json"
    merged_renders = new_entries
    merged_modes = list(modes)
    if meta_path.is_file() and not dry_run:
        try:
            old = json.loads(meta_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            old = {}
        if (old.get("source") or {}).get("sha256") == sha_before:
            new_ids = {r["render_id"] for r in new_entries}
            merged_renders = [r for r in (old.get("renders") or []) if r.get("render_id") not in new_ids] + new_entries
            merged_modes = sorted(set(old.get("modes") or []) | set(modes))
    meta_doc = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _now(),
        "tool": {"name": "maiyulao-cad", "version": ver},
        "source": {"file_name": file.name, "path": str(file.resolve()), "sha256": sha_before,
                   "size_bytes": file.stat().st_size, "sha256_after": sha_after,
                   "readonly_ok": readonly_ok},
        "params": params,
        "modes": merged_modes,
        "dry_run": dry_run,
        "frames_source": ("drawing-registry" if (frames_csv and "frames" in modes) else
                          ("inspect-fallback" if "frames" in modes else "")),
        "renders": merged_renders,
        "renders_this_run": len(new_entries),
        "failures": failures,
        "warnings": [w for w in warnings if w],
        "tiles_index": str((out_dir / "tiles_index.csv").resolve()),
    }
    meta_path.write_text(json.dumps(meta_doc, ensure_ascii=False, indent=1), encoding="utf-8")
    if not dry_run and new_entries:
        merge_index(out_dir / "tiles_index.json", new_entries, replace_keys)
    return meta_doc


def self_test() -> int:
    failures = 0

    def chk(name: str, ok: bool, detail: str = ""):
        nonlocal failures
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail and not ok else ""))
        if not ok:
            failures += 1

    # 分幅重叠计算：2×2、15% 重叠
    tiles = tile_bbox([0, 0, 100, 100], 2, 2, 0.15)
    chk("分幅数量 2×2=4", len(tiles) == 4)
    chk("相邻幅重叠 15%（横向 50→57.5 与 50→100，重叠 7.5）",
        tiles[0]["bbox"] == [0.0, 0.0, 57.5, 57.5] and tiles[1]["bbox"] == [50.0, 0.0, 100.0, 57.5])
    chk("覆盖完整（末块贴边界、无缝无外溢）",
        max(t["bbox"][2] for t in tiles) == 100.0 and min(t["bbox"][0] for t in tiles) == 0.0)
    one = tile_bbox([0, 0, 10, 10], 1, 1, 0.15)
    chk("单块不扩展（保持原 bbox）", one[0]["bbox"] == [0.0, 0.0, 10.0, 10.0])
    chk("负坐标 bbox 解析", parse_bbox("-10,-20,30,40") == [-10.0, -20.0, 30.0, 40.0])
    try:
        parse_bbox("1,2,3")
        chk("非法 bbox 被拒", False)
    except ValueError:
        chk("非法 bbox 被拒", True)

    with tempfile.TemporaryDirectory() as td:
        t = Path(td)
        reg = t / "reg.csv"
        reg.write_text("drawing_id,文件名,图框序号,图号,图名,坐标范围,状态\n"
                       "D001,a.dwg,1,DS-01,平面图,\"0,0,100,50\",已登记\n"
                       "D002,a.dwg,2,DS-02,系统图,\"-10,-20,30,40\",已登记\n"
                       "D003,b.dwg,1,XF-01,火报,\"0,0,10,10\",已登记\n", encoding="utf-8-sig")
        fr = frames_from_registry(reg, "a.dwg")
        chk("注册表图框按文件名过滤且保留图号/drawing_id",
            len(fr) == 2 and fr[0]["drawing_no"] == "DS-01" and fr[1]["drawing_id"] == "D002"
            and fr[1]["bbox"] == [-10.0, -20.0, 30.0, 40.0])
        src = t / "a.dwg"
        src.write_bytes(b"dummy")
        m = render_file(src, t / "out", "maiyulao-cad", ["overview", "frames", "region"],
                        frames_csv=reg, bbox=[0, 0, 100, 100], region_cols=2, region_rows=2,
                        dry_run=True)
        chk("dry-run 产出 meta 且记录固定参数",
            m["params"]["max_px"] == 2200 and m["params"]["theme"] == "color"
            and abs(m["params"]["overlap"] - 0.15) < 1e-9 and m["params"]["fixed"] is True)
        kinds = [r["kind"] for r in m["renders"]]
        chk("三类渲染都生成计划（overview 1 + frames 2 + region 4）",
            kinds.count("overview") == 1 and kinds.count("frames") == 2 and kinds.count("region") == 4,
            str(kinds))
        rids = [r["render_id"] for r in m["renders"]]
        chk("render_id 唯一且带源哈希前缀", len(set(rids)) == len(rids) and all(r.startswith(f"RD-{m['source']['sha256'][:8]}-") for r in rids))
        chk("每条记录含源哈希/输出路径，非整图记录含 bbox，图框记录含图号",
            all(r["source_sha256"] and r["out_path"] for r in m["renders"])
            and all(r["bbox"] for r in m["renders"] if r["kind"] != "overview")
            and any(r["drawing_no"] == "DS-01" for r in m["renders"]))
        chk("meta 含只读校验与参数说明", m["source"]["readonly_ok"] and "重叠 15%" in m["params"]["note"])
        # 索引替换幂等：重复渲染同一文件不会堆重复条目
        idx = t / "out" / "tiles_index.json"
        idx.write_text(json.dumps({"entries": [{"render_id": "OLD", "file_name": "a.dwg",
                                                "kind": "frames", "frame_index": 1}]}),
                       encoding="utf-8")
        merge_index(idx, [r for r in m["renders"] if r["kind"] == "frames"],
                    [(x["file_name"], x["kind"], "frame_index", x["frame_index"]) for x in m["renders"] if x["kind"] == "frames"])
        entries = json.loads(idx.read_text(encoding="utf-8"))["entries"]
        chk("索引按 (文件,类型,图框号) 替换旧条目",
            sum(1 for e in entries if e["kind"] == "frames") == 2 and all(e["render_id"] != "OLD" for e in entries))
    print("自测结果：" + ("全部通过" if failures == 0 else f"{failures} 项失败"))
    return 1 if failures else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="渲染标准化（整图/分图框/区域重叠分幅 + tiles_index）")
    ap.add_argument("--file", type=Path)
    ap.add_argument("--out-dir", type=Path)
    ap.add_argument("--frames-csv", type=Path)
    ap.add_argument("--mode", default="all", choices=["all", "overview", "frames", "region"])
    ap.add_argument("--bbox", default=None)
    ap.add_argument("--region-cols", type=int, default=1)
    ap.add_argument("--region-rows", type=int, default=1)
    ap.add_argument("--max-px", type=int, default=DEFAULTS["max_px"])
    ap.add_argument("--max-kb", type=int, default=DEFAULTS["max_kb"])
    ap.add_argument("--theme", default=DEFAULTS["theme"], choices=["color", "dark", "bw"])
    ap.add_argument("--overlap", type=float, default=DEFAULTS["overlap"])
    ap.add_argument("--cad-bin", default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if not args.file or not args.out_dir:
        ap.error("需要 --file 与 --out-dir")
    try:
        cad_bin = nc.find_cad_bin(args.cad_bin)
    except FileNotFoundError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2
    modes = ["overview", "frames", "region"] if args.mode == "all" else [args.mode]
    bbox = parse_bbox(args.bbox) if args.bbox else None
    m = render_file(args.file, args.out_dir, cad_bin, modes, frames_csv=args.frames_csv,
                    bbox=bbox, region_cols=args.region_cols, region_rows=args.region_rows,
                    params={"max_px": args.max_px, "max_kb": args.max_kb,
                            "theme": args.theme, "overlap": args.overlap},
                    dry_run=args.dry_run)
    print(f"本次渲染 {m.get('renders_this_run', len(m['renders']))} 项 / 累计 {len(m['renders'])} 项（{'dry-run' if args.dry_run else '已执行'}）；"
          f"失败 {len(m['failures'])}；警告 {len(m['warnings'])}")
    for w in m["warnings"]:
        print("  warn:", w)
    for f in m["failures"]:
        print("  fail:", f["render_id"], f["error"][:160])
    return 0 if not m["failures"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
