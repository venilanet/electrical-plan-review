#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CAD 解析输出标准化（阶段 3 · shared/cad-parser）。

不换解析器：只调用本机 `maiyulao-cad`（inspect / measure / query），把输出统一成
可跨模块消费的 `parsed.json`（schema 1.0.0），并做只读校验与失败登记。

统一 schema 顶层：
  schema_version / generated_at / parser / source（含源文件 sha256 与只读校验）
  layout / coordinate_system / units / bbox / sheet_bbox
  layers / frames（inspect 启发式图框 + 可选注册表图框）
  entities（顶层分类计数 + entity_rows 明细） / texts（顶层文字实体数 vs 展开文字片段）
  blocks（顶层 INSERT 数 vs query --instances 展开实例含嵌套与属性）
  unknown（probe.unknown_entities 记录层 vs entity_types.UNKNOWN 顶层）
  ole / xrefs / missing_resources / tianzheng / degraded / failures / warnings

口径铁律（详见 references/图元级核查接口说明.md 第五节）：
- 顶层实体数、entity_rows 条数、展开文字片段数、展开块实例数是四个不同口径，不得混数；
- `inspect --json` 默认截断/省略（summary 模式、texts 上限 80、entity_rows 默认不含），
  本脚本固定加 `--full --include-entities --include-occluded`，否则计数不可对账；
- 图框数不得以 `frames.frame_count` 代替 drawing-registry 注册表；
- 原文件只读：解析前后各算一次 sha256，不一致记入 failures 并报错；
- 失败不静默跳过：每个文件成功/失败/原因都写进 parsed_manifest.json。

用法：
  python scripts/normalize_cad.py build --file <a.dwg> --out <dir> [--registry 图纸注册表.csv]
  python scripts/normalize_cad.py build --manifest <manifest.json> --out <dir>
  python scripts/normalize_cad.py --self-test
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

SCHEMA_VERSION = "1.0.0"
INSPECT_FLAGS = ["--json", "--full", "--include-entities", "--include-occluded"]
MEASURE_FLAGS = ["--json"]
INSTANCE_PAGE = 5000
INSTANCE_MAX_PAGES = 20
FRAME_WARN = ("inspect.frames 为启发式识别，多图框文件可能少计（实测项目B T23：inspect 1 框 / "
              "注册表 67 框）；图框数一律以 drawing-registry 注册表为准，不得报 frame_count")
TIANZHENG_SCOPE = "官方解码范围：管道/柱/尺寸；电气天正符号未承诺，读不出按 BLOCKED 处理"
ENTITY_ROW_FIELDS = ["handle", "type", "layer", "aci", "x0", "y0", "x1", "y1"]


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_cad_bin(explicit: str | None = None) -> str:
    if explicit:
        return explicit
    env = os.environ.get("MAIYULAO_CAD_BIN")
    if env:
        return env
    w = shutil.which("maiyulao-cad")
    if w:
        return w
    raise FileNotFoundError(
        "未找到 maiyulao-cad：请加入 PATH，或用 --cad-bin / 环境变量 MAIYULAO_CAD_BIN 指定")


class NormalizeError(RuntimeError):
    """解析阶段失败（文件、阶段、原始错误）。"""

    def __init__(self, stage: str, message: str, returncode: int | None = None):
        super().__init__(message)
        self.stage = stage
        self.returncode = returncode


def _run_json(cmd: list[str], stage: str, timeout: int = 600) -> dict:
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise NormalizeError(stage, f"超时 {timeout}s: {' '.join(cmd[:3])}") from e
    out = p.stdout.decode("utf-8", errors="replace")
    err = p.stderr.decode("utf-8", errors="replace")
    if p.returncode != 0:
        raise NormalizeError(stage, f"exit={p.returncode} stderr={err.strip()[-300:]}", p.returncode)
    try:
        d = json.loads(out)
    except json.JSONDecodeError as e:
        raise NormalizeError(stage, f"输出不是合法 JSON：{e}; head={out.strip()[:160]}", p.returncode) from e
    if isinstance(d, dict) and d.get("ok") is False:
        raise NormalizeError(stage, f"maiyulao-cad 返回 ok=false: {d.get('error_code')} {d.get('message')}",
                             p.returncode)
    return d


def _parser_version(cad_bin: str) -> str:
    try:
        p = subprocess.run([cad_bin, "--version"], capture_output=True, timeout=20)
        return p.stdout.decode("utf-8", errors="replace").strip().splitlines()[0]
    except Exception:
        return "unknown"


def _split_inspect(doc: dict) -> dict:
    """maiyulao-cad inspect 输出外层可能是 {doc_id, inspect:{...}} 或直接 {inspect 字段}。"""
    if isinstance(doc, dict) and isinstance(doc.get("inspect"), dict):
        return doc["inspect"]
    return doc if isinstance(doc, dict) else {}


def _bbox_obj(b: dict | None) -> dict | None:
    if not isinstance(b, dict):
        return None
    keys = ("xmin", "ymin", "xmax", "ymax", "width", "height")
    return {k: b.get(k) for k in keys if k in b}


def _frames_section(ins: dict) -> dict:
    fr = ins.get("frames") or {}
    items = []
    for f in fr.get("frames") or []:
        items.append({
            "index": f.get("index"),
            "bbox": f.get("bbox"),
            "width": f.get("width"),
            "height": f.get("height"),
            "aspect_ratio": f.get("aspect_ratio"),
            "source": f.get("source"),
            "layer": f.get("layer"),
            "drawing_no": f.get("drawing_no"),
            "drawing_title": f.get("drawing_title"),
            "text_count": f.get("text_count"),
        })
    return {
        "inspect": {
            "count": fr.get("frame_count", len(items)),
            "detected": fr.get("total_frames_detected", len(items)),
            "truncated": bool(fr.get("frames_truncated")),
            "multi_frame": ins.get("multi_frame"),
            "items": items,
            "warning": FRAME_WARN,
        },
        "registry": {"source": None, "count": 0, "items": []},
    }


def _registry_frames(registry_csv: Path | None, file_name: str) -> list[dict]:
    if not registry_csv or not registry_csv.is_file():
        return []
    out = []
    with registry_csv.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if (r.get("文件名") or "").strip() != file_name:
                continue
            cr = (r.get("坐标范围") or "").strip()
            bbox = None
            try:
                parts = [float(x) for x in cr.replace("，", ",").split(",")]
                if len(parts) == 4:
                    bbox = parts
            except ValueError:
                bbox = None
            out.append({
                "drawing_id": r.get("drawing_id"),
                "frame_index": r.get("图框序号"),
                "drawing_no": r.get("图号"),
                "drawing_title": r.get("图名"),
                "bbox": bbox,
                "coordinate_text": cr,
                "status": r.get("状态"),
            })
    return out


def _instances(cad_bin: str, file: Path) -> dict:
    """分页拉取全部块实例（含嵌套与属性）。失败不抛错，记入 warnings。"""
    base = [cad_bin, "query", str(file), "--instances", "--json"]
    items: list[dict] = []
    total = 0
    truncated = False
    offset = 0
    pages = 0
    try:
        while pages < INSTANCE_MAX_PAGES:
            d = _run_json(base + ["--limit", str(INSTANCE_PAGE), "--offset", str(offset)], "query")
            pages += 1
            total = d.get("total", total)
            batch = d.get("instances") or []
            for i in batch:
                items.append({
                    "handle_hex": i.get("handle_hex"),
                    "block_name": i.get("block_name"),
                    "raw_block_name": i.get("raw_block_name"),
                    "layer": i.get("layer"),
                    "space": i.get("space"),
                    "x": i.get("x"),
                    "y": i.get("y"),
                    "rotation_deg": i.get("rotation_deg"),
                    "scale_x": i.get("scale_x"),
                    "scale_y": i.get("scale_y"),
                    "bbox": i.get("bbox"),
                    "is_dynamic_block": i.get("is_dynamic_block"),
                    "minsert_row": i.get("minsert_row"),
                    "minsert_col": i.get("minsert_col"),
                    "insert_handle_path": i.get("insert_handle_path"),
                    "attribs": i.get("attribs") or {},
                })
            truncated = bool(d.get("truncated"))
            if not truncated or not batch:
                break
            nxt = d.get("next_offset")
            offset = int(nxt) if nxt is not None else offset + len(batch)
        if truncated and pages >= INSTANCE_MAX_PAGES:
            return {"ok": False, "count": len(items), "total": total, "truncated": True,
                    "with_attributes": sum(1 for x in items if x["attribs"]), "items": items,
                    "error": f"分页超过 {INSTANCE_MAX_PAGES} 页上限"}
        return {"ok": True, "count": len(items), "total": total, "truncated": truncated,
                "with_attributes": sum(1 for x in items if x["attribs"]), "items": items}
    except NormalizeError as e:
        return {"ok": False, "count": len(items), "total": total, "truncated": truncated,
                "with_attributes": sum(1 for x in items if x["attribs"]), "items": items,
                "error": f"{e.stage}: {e}"}


def _units_and_scale(ins: dict, meas: dict | None, warnings: list[str]) -> dict:
    cal = ins.get("calibrated_scale") or (meas or {}).get("calibrated_scale")
    u = (meas or {}).get("units") or {}
    if not u:
        warnings.append("未取得 measure 单位信息（units 缺失）：单位未确认，比例仅按 inspect.calibrated_scale")
    code = u.get("insunits_code")
    return {
        "insunits_code": code,
        "insunits_name": u.get("name"),
        "units_source": u.get("units_source") or (meas or {}).get("units_source"),
        "to_mm": u.get("to_mm"),
        "to_meters": u.get("to_meters"),
        "meters_per_scaled_unit": (meas or {}).get("meters_per_scaled_unit"),
        "length_basis": (meas or {}).get("length_basis"),
        "scale_source": (meas or {}).get("scale_source"),
        "calibrated_scale": cal,
        "unit_confirmed": bool(code not in (None, 0) or (meas or {}).get("scale_source") == "insunits"),
        "note": "单位来自 insunits；calibrated_scale 为尺寸标注校准值，未校准留空并注明",
    }


def normalize_doc(raw_inspect: dict, raw_measure: dict | None, raw_instances: dict | None,
                  source: dict, parser: dict, registry_frames: list[dict] | None = None) -> dict:
    """纯函数：把原始 inspect/measure/instances 规范成统一 schema（便于自测与复用）。"""
    ins = _split_inspect(raw_inspect)
    meas = raw_measure or {}
    warnings: list[str] = []
    probe = ins.get("probe") or {}
    et = ins.get("entity_types") or {}
    rows = ins.get("entity_rows") or []
    texts_raw = ins.get("texts") or []
    instances = raw_instances or {"ok": False, "count": 0, "total": 0, "truncated": False,
                                  "with_attributes": 0, "items": [], "error": "未执行"}
    ole_tables = ins.get("ole_tables") or []
    ole_items = [{
        "source": o.get("source"), "layer": o.get("layer"),
        "source_application": o.get("source_application"), "bbox": o.get("bbox"),
        "extracted": o.get("extracted"), "kind": o.get("kind"),
        "sheet_name": o.get("sheet_name"), "row_count": o.get("row_count"),
        "col_count": o.get("col_count"), "truncated": o.get("truncated"),
    } for o in ole_tables]
    ole_extracted = sum(1 for o in ole_items if o.get("extracted"))
    xrefs = ins.get("xref_status") or []
    enablers = ins.get("custom_object_enablers") or {}
    frames = _frames_section(ins)
    if registry_frames:
        frames["registry"] = {"source": "drawing-registry", "count": len(registry_frames),
                              "items": registry_frames}
    if not instances.get("ok"):
        warnings.append(f"块实例未取全：{instances.get('error') or '未知原因'}")
    top_entities = ins.get("visible_entities")
    type_sum = sum(int(v) for v in et.values()) if et else 0

    texts = []
    for t in texts_raw:
        texts.append({
            "handle": t.get("handle"), "text": t.get("text"), "type": t.get("type"),
            "layer": t.get("layer"), "aci": t.get("aci"),
            "x": t.get("x"), "y": t.get("y"), "height": t.get("height"),
        })

    layers_counts = ins.get("layers_counts") or {}
    layers_items = [{"name": k, "entity_count": v} for k, v in
                    sorted(layers_counts.items(), key=lambda kv: (-int(kv[1]), str(kv[0])))]
    units = _units_and_scale(ins, raw_measure, warnings)
    shx = ins.get("missing_shx_fonts") or []
    doc = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _now(),
        "parser": parser,
        "source": source,
        "layout": {
            "active": ins.get("active_layout"),
            "raw": ins.get("raw_layout"),
            "selection_reason": ins.get("layout_selection_reason"),
            "ucs_deg": ins.get("ucs_deg"),
            "layouts": [{"name": l.get("name"), "entities": l.get("entities")}
                        for l in (ins.get("layouts") or [])],
        },
        "coordinate_system": {
            "space": "CAD 世界坐标（WCS，二维；坐标为图纸单位，见 units）",
            "ucs_deg": ins.get("ucs_deg"),
            "note": "bbox 为 [xmin,ymin,xmax,ymax]，负坐标合法（如项目B 负值区）",
        },
        "units": units,
        "bbox": _bbox_obj(ins.get("bbox")),
        "sheet_bbox": _bbox_obj(ins.get("sheet_bbox")),
        "layers": {"count": len(layers_items), "items": layers_items},
        "frames": frames,
        "entities": {
            "top_level": {
                "count": top_entities,
                "by_type": dict(et),
                "type_sum": type_sum,
                "sum_matches_visible": (top_entities is not None and type_sum == int(top_entities)),
            },
            "rows": {
                "count": len(rows),
                "reported_total": ins.get("entity_rows_total", len(rows)),
                "fields": ENTITY_ROW_FIELDS,
                "note": "entity_rows 不含 ATTDEF/UNKNOWN，条数可小于顶层实体数，不得互相替代",
                "items": rows,
            },
        },
        "texts": {
            "expanded_count": ins.get("texts_total", len(texts_raw)),
            "top_level_text_entity_count": int(et.get("TEXT", 0) or 0),
            "top_level_mtext_entity_count": int(et.get("MTEXT", 0) or 0),
            "note": "顶层文字实体 = TEXT+MTEXT（顶层可见实体）；expanded_count 为展开文字片段"
                    "（含块内文字与拆行），两者不得混数",
            "items": texts,
        },
        "blocks": {
            "insert_top_level_count": int(et.get("INSERT", 0) or 0),
            "instances": instances,
            "note": "insert_top_level 为顶层 INSERT 实体数；instances 为 query --instances 展开实例"
                    "（含嵌套与属性），两者口径不同",
        },
        "unknown": {
            "probe_unknown_entities": probe.get("unknown_entities"),
            "extended_entities": probe.get("extended_entities"),
            "top_level_unknown": int(et.get("UNKNOWN", 0) or 0),
            "enabler_matched_total": enablers.get("matched_total"),
            "by_enabler": enablers.get("by_enabler"),
            "unmatched_total": enablers.get("unmatched_total"),
            "note": "probe.unknown_entities 为解析记录层未识别数；entity_types.UNKNOWN 为顶层可见"
                    "UNKNOWN 数，两值实测可不等，分列不混",
        },
        "ole": {
            "top_level_ole2frame": int(et.get("OLE2FRAME", 0) or 0),
            "records_count": len(ole_items),
            "extracted": ole_extracted,
            "not_extracted": len(ole_items) - ole_extracted,
            "items": ole_items,
        },
        "xrefs": {
            "count": len(xrefs),
            "status": xrefs,
            "missing": [x for x in xrefs if "missing" in json.dumps(x, ensure_ascii=False).lower()
                                              or "unresolved" in json.dumps(x, ensure_ascii=False).lower()],
        },
        "missing_resources": {
            "shx_fonts": shx,
            "shx_font_count": len(shx),
            "undecodable_percent_codes": ins.get("undecodable_percent_codes"),
        },
        "tianzheng": {
            "suspected": bool(probe.get("tianzheng_suspected")),
            "markers": probe.get("tianzheng_markers") or [],
            "decoded_scope": TIANZHENG_SCOPE,
        },
        "degraded": {
            "flag": bool(ins.get("degraded")),
            "reasons": ins.get("degraded_reasons") or [],
            "hints": ins.get("degraded_hints") or [],
        },
        "failures": [],
        "warnings": warnings,
    }
    if top_entities is not None and type_sum != int(top_entities):
        doc["warnings"].append(f"顶层实体计数不一致：visible_entities={top_entities} / 分类合计={type_sum}")
    return doc


def normalize_one(file: Path, out_dir: Path, cad_bin: str, parser_version: str,
                  registry_csv: Path | None = None, keep_raw: bool = False,
                  raw_inspect_path: Path | None = None,
                  raw_measure_path: Path | None = None,
                  skip_measure: bool = False,
                  skip_instances: bool = False) -> dict:
    """解析单个文件并写 <out>/<stem>.parsed.json。返回 manifest 条目。"""
    if not file.is_file():
        raise NormalizeError("input", f"源文件不存在：{file}")
    sha_before = sha256_file(file)
    size = file.stat().st_size
    parser = {"name": "maiyulao-cad", "version": parser_version,
              "inspect_flags": INSPECT_FLAGS, "measure_flags": MEASURE_FLAGS}

    if raw_inspect_path and raw_inspect_path.is_file():
        raw_inspect = json.loads(raw_inspect_path.read_text(encoding="utf-8"))
    else:
        raw_inspect = _run_json([cad_bin, "inspect", str(file)] + INSPECT_FLAGS, "inspect")

    raw_measure = None
    warnings_prefix = []
    if raw_measure_path and raw_measure_path.is_file():
        raw_measure = json.loads(raw_measure_path.read_text(encoding="utf-8"))
    elif not skip_measure:
        try:
            raw_measure = _run_json([cad_bin, "measure", str(file)] + MEASURE_FLAGS, "measure")
        except NormalizeError as e:
            raw_measure = None
            warnings_prefix.append(f"measure 失败（单位未确认）：{e}")

    instances = {"ok": False, "count": 0, "total": 0, "truncated": False,
                 "with_attributes": 0, "items": [], "error": "跳过"}
    if not skip_instances:
        instances = _instances(cad_bin, file)

    sha_after = sha256_file(file)
    readonly_ok = sha_before == sha_after
    source = {
        "file_name": file.name,
        "path": str(file.resolve()),
        "sha256": sha_before,
        "size_bytes": size,
        "sha256_after": sha_after,
        "readonly_ok": readonly_ok,
    }
    reg_frames = _registry_frames(registry_csv, file.name)
    doc = normalize_doc(raw_inspect, raw_measure, instances, source, parser, reg_frames)
    if warnings_prefix:
        doc["warnings"].extend(warnings_prefix)
    if not readonly_ok:
        doc["failures"].append({"stage": "readonly", "error": "解析前后源文件哈希不一致（原文件被改动）",
                                "returncode": None})
    doc["parser"]["commands"] = {
        "inspect": [cad_bin, "inspect", str(file)] + INSPECT_FLAGS,
        "measure": ([cad_bin, "measure", str(file)] + MEASURE_FLAGS) if raw_measure else None,
        "instances": [cad_bin, "query", str(file), "--instances", "--json", "--limit", str(INSTANCE_PAGE)],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = file.stem
    out_path = out_dir / f"{stem}.parsed.json"
    out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    if keep_raw and not raw_inspect_path:
        (out_dir / f"{stem}.inspect.raw.json").write_text(
            json.dumps(raw_inspect, ensure_ascii=False), encoding="utf-8")
    return {
        "file_name": file.name,
        "source_file": str(file.resolve()),
        "sha256": sha_before,
        "ok": readonly_ok and not doc["failures"],
        "parsed_path": str(out_path.resolve()),
        "error": "" if readonly_ok else "解析前后源文件哈希不一致",
        "counts": {
            "top_level_entities": doc["entities"]["top_level"]["count"],
            "entity_rows": doc["entities"]["rows"]["count"],
            "texts_expanded": doc["texts"]["expanded_count"],
            "block_instances_expanded": doc["blocks"]["instances"].get("count", 0),
            "frames_inspect": doc["frames"]["inspect"]["count"],
            "frames_registry": doc["frames"]["registry"]["count"],
            "unknown_probe": doc["unknown"]["probe_unknown_entities"],
            "unknown_top_level": doc["unknown"]["top_level_unknown"],
            "shx_font_count": doc["missing_resources"]["shx_font_count"],
            "xref_count": doc["xrefs"]["count"],
            "ole_records": doc["ole"]["records_count"],
        },
    }


def _manifest_items(manifest_path: Path) -> tuple[str, list[dict]]:
    m = json.loads(manifest_path.read_text(encoding="utf-8"))
    base = manifest_path.parent
    items = []
    for it in m.get("items") or []:
        sf = Path(it["source_file"])
        if not sf.is_absolute():
            sf = (base / sf).resolve()
        reg = it.get("registry")
        reg_p = None
        if reg:
            reg_p = Path(reg)
            if not reg_p.is_absolute():
                reg_p = (base / reg_p).resolve()
        elif m.get("registry"):
            reg_p = Path(m["registry"])
            if not reg_p.is_absolute():
                reg_p = (base / reg_p).resolve()
        items.append({"file": sf, "registry": reg_p, "raw_measure": None})
    return m.get("project", manifest_path.stem), items


def build(out: Path, cad_bin: str, file: Path | None = None, manifest: Path | None = None,
          registry: Path | None = None, keep_raw: bool = False, skip_measure: bool = False,
          skip_instances: bool = False) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    if manifest:
        project, items = _manifest_items(manifest)
    else:
        project = file.stem if file else "single"
        items = [{"file": file, "registry": registry, "raw_measure": None}]
    ver = _parser_version(cad_bin)
    entries, failures = [], []
    for it in items:
        f: Path = it["file"]
        try:
            e = normalize_one(f, out, cad_bin, ver, registry_csv=it.get("registry"),
                              keep_raw=keep_raw, skip_measure=skip_measure, skip_instances=skip_instances)
            entries.append(e)
            if not e["ok"]:
                failures.append({"file_name": f.name, "stage": "readonly", "error": e["error"]})
        except NormalizeError as e:
            entries.append({"file_name": f.name, "source_file": str(f), "sha256": "", "ok": False,
                            "parsed_path": "", "error": f"{e.stage}: {e}", "counts": {}})
            failures.append({"file_name": f.name, "stage": e.stage, "error": str(e)})
        except Exception as e:  # noqa: BLE001 — 单文件失败不影响其它文件
            entries.append({"file_name": f.name, "source_file": str(f), "sha256": "", "ok": False,
                            "parsed_path": "", "error": f"unexpected: {e!r}", "counts": {}})
            failures.append({"file_name": f.name, "stage": "unexpected", "error": repr(e)})
    manifest_out = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _now(),
        "project": project,
        "parser": {"name": "maiyulao-cad", "version": ver},
        "items": entries,
        "failures": failures,
    }
    (out / "parsed_manifest.json").write_text(
        json.dumps(manifest_out, ensure_ascii=False, indent=1), encoding="utf-8")
    return manifest_out


def _fixture_raw() -> tuple[dict, dict, dict]:
    raw_inspect = {"doc_id": "fixture", "inspect": {
        "ok": True,
        "probe": {"version_code": "AC1018", "tianzheng_suspected": True,
                  "tianzheng_markers": ["TCH_CABLETRY"], "file_size_bytes": 10,
                  "unknown_entities": 5, "recovered_errors": 0, "skipped_records": 0},
        "active_layout": "Model", "raw_layout": "Model", "layout_selection_reason": "richest",
        "ucs_deg": 0.0, "visible_entities": 6,
        "bbox": {"xmin": 0, "ymin": 0, "xmax": 100, "ymax": 50, "width": 100, "height": 50},
        "sheet_bbox": {"xmin": 0, "ymin": 0, "xmax": 100, "ymax": 50, "width": 100, "height": 50},
        "layouts": [{"name": "Model", "entities": 6}],
        "entity_types": {"TEXT": 1, "MTEXT": 1, "INSERT": 2, "UNKNOWN": 1, "LINE": 1},
        "layers_counts": {"0": 2, "E-TEXT": 4},
        "texts": [{"handle": "A1", "text": "图名", "type": "TEXT", "layer": "E-TEXT",
                   "aci": 7, "x": 1.0, "y": 2.0, "height": 3.0}],
        "texts_total": 4,
        "entity_rows": [["H1", "LINE", "0", 7, 0, 0, 10, 10]],
        "entity_rows_total": 1,
        "frames": {"frame_count": 1, "total_frames_detected": 1, "frames_truncated": False,
                   "frames": [{"index": 1, "bbox": [0, 0, 100, 50], "width": 100, "height": 50,
                               "aspect_ratio": 2.0, "source": "insert:A1", "layer": "PUB_TITLE",
                               "drawing_no": "DS-01", "drawing_title": "平面图", "text_count": 3}]},
        "multi_frame": False,
        "missing_shx_fonts": ["HZTXT", "SIMPLEX"],
        "xref_status": [{"name": "base.dwg", "status": "missing"}],
        "ole_tables": [{"source": "ole2frame", "layer": "E", "source_application": "Picture",
                        "bbox": [0, 0, 1, 1], "extracted": False, "kind": "metafile_or_linked"}],
        "custom_object_enablers": {"matched_total": 5, "by_enabler": {"enabler-tarch": 5},
                                   "unmatched_total": 0},
        "degraded": True, "degraded_reasons": ["tianzheng_suspected"],
        "degraded_hints": [], "calibrated_scale": {"value": 1.0, "n_dims": 2, "spread": 0.0},
        "undecodable_percent_codes": 0,
    }}
    raw_measure = {"ok": True, "units": {"insunits_code": 4, "name": "Millimeters", "to_mm": 1.0,
                                         "to_meters": 0.001, "units_source": "insunits"},
                   "units_source": "insunits", "scale_source": "insunits",
                   "calibrated_scale": {"value": 1.0, "n_dims": 2},
                   "meters_per_scaled_unit": 0.001, "length_basis": "model"}
    raw_instances = {"ok": True, "total": 2, "count": 2, "truncated": False, "with_attributes": 1,
                     "items": [{"handle_hex": "I1", "block_name": "LAMP", "layer": "E-LIGHT",
                                "x": 1.0, "y": 1.0, "bbox": [0, 0, 1, 1], "attribs": {"C": "1"}},
                               {"handle_hex": "I2", "block_name": "SW", "layer": "E-SW",
                                "x": 2.0, "y": 2.0, "bbox": [0, 0, 2, 2], "attribs": {}}]}
    return raw_inspect, raw_measure, raw_instances


def self_test() -> int:
    failures = 0

    def chk(name: str, ok: bool, detail: str = ""):
        nonlocal failures
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail and not ok else ""))
        if not ok:
            failures += 1

    with tempfile.TemporaryDirectory() as td:
        t = Path(td)
        src = t / "fixture.dwg"
        src.write_bytes(b"dummy-dwg-bytes")
        sha = sha256_file(src)
        ri, rm, rinst = _fixture_raw()
        reg = t / "图纸注册表.csv"
        reg.write_text("drawing_id,文件名,图框序号,图号,图名,坐标范围,状态\n"
                       "D001,fixture.dwg,1,DS-01,平面图,\"0,0,100,50\",OK\n", encoding="utf-8-sig")
        # 用原始 JSON 夹具走纯函数（避免自测依赖本机 maiyulao-cad）
        source = {"file_name": src.name, "path": str(src), "sha256": sha, "size_bytes": src.stat().st_size,
                  "sha256_after": sha, "readonly_ok": True}
        doc = normalize_doc(ri, rm, rinst, source, {"name": "maiyulao-cad", "version": "test"},
                            _registry_frames(reg, src.name))
        chk("统一 schema 顶层字段齐全",
            all(k in doc for k in ("schema_version", "source", "layout", "coordinate_system", "units",
                                   "layers", "frames", "entities", "texts", "blocks", "unknown",
                                   "ole", "xrefs", "missing_resources", "tianzheng", "degraded",
                                   "failures", "warnings")))
        chk("源文件哈希与只读字段记录", doc["source"]["sha256"] == sha and doc["source"]["readonly_ok"])
        chk("顶层实体分类计数与合计一致",
            doc["entities"]["top_level"]["count"] == 6 and doc["entities"]["top_level"]["type_sum"] == 6
            and doc["entities"]["top_level"]["sum_matches_visible"])
        chk("顶层文字实体与展开文字片段分列（1+1 vs 4）",
            doc["texts"]["top_level_text_entity_count"] == 1
            and doc["texts"]["top_level_mtext_entity_count"] == 1
            and doc["texts"]["expanded_count"] == 4)
        chk("未知实体两层口径分列（probe 5 / 顶层 1）",
            doc["unknown"]["probe_unknown_entities"] == 5 and doc["unknown"]["top_level_unknown"] == 1)
        chk("块实例展开与属性计数", doc["blocks"]["insert_top_level_count"] == 2
            and doc["blocks"]["instances"]["count"] == 2
            and doc["blocks"]["instances"]["with_attributes"] == 1)
        chk("OLE / XREF / 字体缺失登记",
            doc["ole"]["records_count"] == 1 and doc["ole"]["not_extracted"] == 1
            and doc["xrefs"]["count"] == 1 and doc["xrefs"]["missing"]
            and doc["missing_resources"]["shx_font_count"] == 2)
        chk("单位与比例确认（insunits=mm）",
            doc["units"]["insunits_name"] == "Millimeters" and doc["units"]["unit_confirmed"])
        chk("天正识别与解码范围声明",
            doc["tianzheng"]["suspected"] and "电气天正符号未承诺" in doc["tianzheng"]["decoded_scope"])
        chk("inspect 图框与注册表图框分列（1 vs 1，含注册表来源）",
            doc["frames"]["inspect"]["count"] == 1 and doc["frames"]["registry"]["count"] == 1
            and doc["frames"]["inspect"]["warning"])
        # 失败路径：坏 JSON / 文件不存在
        try:
            _run_json([sys.executable, "-c", "print('not-json')"], "inspect")
            chk("非 JSON 输出被识别为失败", False)
        except NormalizeError as e:
            chk("非 JSON 输出被识别为失败", e.stage == "inspect")
        try:
            normalize_one(t / "missing.dwg", t / "out2", "maiyulao-cad", "test")
            chk("缺文件被识别为失败", False)
        except NormalizeError as e:
            chk("缺文件被识别为失败", e.stage == "input")
        # 只读失败：解析前后哈希不同
        doc_bad = normalize_doc(ri, rm, rinst,
                                {"file_name": "x.dwg", "path": "x", "sha256": "a", "size_bytes": 1,
                                 "sha256_after": "b", "readonly_ok": False},
                                {"name": "maiyulao-cad", "version": "test"})
        chk("只读校验字段可承载失败（readonly_ok=False）", doc_bad["source"]["readonly_ok"] is False)
        pkg = {"ok": False, "total": 0, "truncated": False, "items": [], "error": "未执行"}
        doc2 = normalize_doc(ri, None, pkg, source, {"name": "maiyulao-cad", "version": "test"})
        chk("measure 缺失时单位未确认且有 warning",
            doc2["units"]["unit_confirmed"] is False
            and any("measure" in w or "单位" in w for w in doc2["warnings"]))

    print("自测结果：" + ("全部通过" if failures == 0 else f"{failures} 项失败"))
    return 1 if failures else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="CAD 解析输出标准化（maiyulao-cad → parsed.json）")
    sub = ap.add_subparsers(dest="cmd")
    b = sub.add_parser("build")
    b.add_argument("--file", type=Path)
    b.add_argument("--manifest", type=Path)
    b.add_argument("--registry", type=Path)
    b.add_argument("--out", type=Path, required=True)
    b.add_argument("--cad-bin", default=None)
    b.add_argument("--keep-raw", action="store_true")
    b.add_argument("--skip-measure", action="store_true")
    b.add_argument("--skip-instances", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if args.cmd == "build":
        if not args.file and not args.manifest:
            ap.error("build 需要 --file 或 --manifest")
        try:
            cad_bin = find_cad_bin(args.cad_bin)
        except FileNotFoundError as e:
            print(f"错误：{e}", file=sys.stderr)
            return 2
        m = build(args.out, cad_bin, file=args.file, manifest=args.manifest,
                  registry=args.registry, keep_raw=args.keep_raw,
                  skip_measure=args.skip_measure, skip_instances=args.skip_instances)
        ok_n = sum(1 for i in m["items"] if i["ok"])
        print(f"解析完成 {ok_n}/{len(m['items'])} 个文件；失败 {len(m['failures'])}："
              f"{[f['file_name'] for f in m['failures']]}")
        for it in m["items"]:
            c = it.get("counts") or {}
            print(f"  {it['file_name']}: 顶层实体 {c.get('top_level_entities')} / rows {c.get('entity_rows')} / "
                  f"文字片段 {c.get('texts_expanded')} / 图框(inspect) {c.get('frames_inspect')} "
                  f"(注册表 {c.get('frames_registry')})")
        return 0 if not m["failures"] else 1
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
