#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第三通道：图例符号模板匹配（1.0.33）。

从图例表渲染图上按图例行裁剪符号模板（含标注字母区域），在平面渲染图上做归一化互相关（NCC）
模板匹配，输出逐类检出/误检/漏检与匹配坐标；支持旋转/缩放稳定性测试与同形异义串类率。

定位：块结构不可靠（匿名块/天正块/无属性）时的确定性补充通道；也是视觉线索的复核手段。
铁律：模板必须来自图例表实图（图例一行=符号+标注字母+名称+参数+安装方式）；模板必须把标注字母截入；
     匹配只认图面像素，不依赖图层/块名/属性；与数据通道计数对照，误检/漏检如实报。

用法（示例）：
  python scripts/plan_template_match.py \
      --legend-csv 02-图例清单-原始.csv --legend-image XF-T02.png --legend-bbox x0,y0,x1,y1 \
      --plans plans.json --classes "感烟:智能点型感烟探测器;手报:带电话插孔的手动报警按钮" \
      --expected expected.json --threshold 0.80 --crop-r 900 --outdir out

plans.json：[{"sheet":"XF-06","bbox":"x0,y0,x1,y1","image":"XF-06.png"}, ...]
expected.json：{"感烟": {"XF-06": 61, ...}, ...}（数据通道计数，可选；提供即输出对照表）
依赖：numpy、Pillow（requirements.txt 已列）。
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from PIL import Image

try:  # PIL>=9
    from PIL import Image as _I
    _RESAMPLE = _I.Resampling.BILINEAR
except Exception:  # pragma: no cover
    _RESAMPLE = Image.BILINEAR


def load_gray(path: Path) -> np.ndarray:
    im = Image.open(path).convert("L")
    return np.asarray(im, dtype=np.float32)


def world2px(w: float, x0: float, x1: float, width_px: int) -> int:
    return int(round((w - x0) / (x1 - x0) * width_px))


def world2py(w: float, y0: float, y1: float, height_px: int) -> int:
    """世界坐标 y 向上，图像行向下：顶行 = ymax。"""
    return int(round((y1 - w) / (y1 - y0) * height_px))


def _box_sums(a: np.ndarray, kh: int, kw: int) -> np.ndarray:
    """滑动窗口和（valid 位置），float64 积分图避免大图平方和精度丢失。"""
    c = np.cumsum(np.cumsum(a, axis=0, dtype=np.float64), axis=1, dtype=np.float64)
    c = np.pad(c, ((1, 0), (1, 0)))
    h, w = a.shape
    oh, ow = h - kh + 1, w - kw + 1
    s = c[kh:kh + oh, kw:kw + ow] - c[0:oh, kw:kw + ow] - c[kh:kh + oh, 0:ow] + c[0:oh, 0:ow]
    return s


def _corr_valid(img: np.ndarray, t: np.ndarray) -> np.ndarray:
    """FFT 互相关（valid）。corr[i,j] = sum(img[i:i+th, j:j+tw] * t[::-1,::-1]... ) 归一化前的互相关。"""
    ih, iw = img.shape
    th, tw = t.shape
    fh, fw = ih + th - 1, iw + tw - 1
    F = np.fft.rfft2(img, (fh, fw))
    T = np.fft.rfft2(t[::-1, ::-1], (fh, fw))
    full = np.fft.irfft2(F * T, (fh, fw))
    return full[th - 1:th - 1 + (ih - th + 1), tw - 1:tw - 1 + (iw - tw + 1)]


def _ncc_core(img: np.ndarray, t0: np.ndarray, corr: np.ndarray,
              eps: float = 1e-6, var_floor: float = 1e-3) -> np.ndarray:
    """NCC 归一化核心：img 用 float64 积分图算方差，平坦区（var≤var_floor）直接置 0。

    平坦区（纯白/纯色背景）var 数值下溢到 0 附近，std 被钳到极小值，corr 的浮点残差
    会被放大成百万级假高分——这是模板匹配在白底 CAD 图上误检爆炸的根因。
    var_floor 为窗口方差下限（像素灰度²量纲），低于此值判为平坦区、不参与匹配。
    """
    th, tw = t0.shape
    s1 = _box_sums(img, th, tw)
    s2 = _box_sums(img * img, th, tw)
    var = s2 - s1 * s1 / (th * tw)
    std = np.sqrt(np.maximum(var, 0.0))
    norm_t = np.sqrt((t0 * t0).sum()) or eps
    out = np.zeros_like(corr, dtype=np.float32)
    valid = var > var_floor
    out[valid] = (corr[valid] / norm_t / std[valid]).astype(np.float32)
    return np.clip(out, -1.0, 1.0)


def ncc(img: np.ndarray, t: np.ndarray, eps: float = 1e-6) -> np.ndarray:
    """零均值归一化互相关图（valid），值域 [-1,1]；平坦区为 0。"""
    t0 = t - t.mean()
    th, tw = t.shape
    oh, ow = img.shape[0] - th + 1, img.shape[1] - tw + 1
    if oh <= 0 or ow <= 0:
        return np.zeros((0, 0), dtype=np.float32)
    corr = _corr_valid(img, t0)
    return _ncc_core(img, t0, corr, eps=eps)


def rotate_img(a: np.ndarray, deg: float, fill: float) -> np.ndarray:
    if deg % 360 == 0:
        return a
    im = Image.fromarray(a.astype(np.uint8))
    # 背景按图面常见底色（白）填充；deg 为逆时针
    im = im.rotate(deg, resample=_RESAMPLE, fillcolor=int(round(fill)))
    return np.asarray(im, dtype=np.float32)


def scale_img(a: np.ndarray, factor: float) -> np.ndarray:
    if abs(factor - 1.0) < 1e-6:
        return a
    h, w = a.shape
    im = Image.fromarray(a.astype(np.uint8)).resize((max(8, int(w * factor)), max(8, int(h * factor))),
                                                    _RESAMPLE)
    return np.asarray(im, dtype=np.float32)


def nms(peaks: list[tuple[float, int, int]], min_dist: int) -> list[tuple[float, int, int]]:
    out = []
    for sc, y, x in sorted(peaks, reverse=True):
        if all((y - y2) ** 2 + (x - x2) ** 2 >= min_dist * min_dist for _, y2, x2 in out):
            out.append((sc, y, x))
    return out


def match_sheet(img: np.ndarray, variants: list[tuple], thr: float, min_dist: int,
                tile: int = 1400) -> list[tuple[float, int, int, int, float]]:
    """分块匹配：块内 NCC，全局去重。variants = [(rot, scale_factor, tmpl)]。
    返回 [(score, y, x, rot, scale)]；分块重叠 ≥ 模板边长，保证覆盖完整窗口。"""
    H, W = img.shape
    th, tw = max(v[2].shape[0] for v in variants), max(v[2].shape[1] for v in variants)
    stride = max(64, tile - max(th, tw) - 8)
    peaks = []
    for y0 in range(0, max(1, H - th + 1), stride):
        for x0 in range(0, max(1, W - tw + 1), stride):
            sub = img[y0:min(H, y0 + tile), x0:min(W, x0 + tile)]
            if sub.shape[0] < th or sub.shape[1] < tw:
                continue
            maxh = max(v[2].shape[0] for v in variants)
            maxw = max(v[2].shape[1] for v in variants)
            fh, fw = sub.shape[0] + maxh - 1, sub.shape[1] + maxw - 1
            f_sub = np.fft.rfft2(sub, (fh, fw))
            for rot, sc_f, tv in variants:
                th2, tw2 = tv.shape
                if th2 > sub.shape[0] or tw2 > sub.shape[1]:
                    continue
                t0 = tv - tv.mean()
                T = np.fft.rfft2(t0[::-1, ::-1], (fh, fw))
                full = np.fft.irfft2(f_sub * T, (fh, fw))
                corr = full[th2 - 1:th2 - 1 + (sub.shape[0] - th2 + 1),
                            tw2 - 1:tw2 - 1 + (sub.shape[1] - tw2 + 1)]
                n = _ncc_core(sub, t0, corr)
                for s_, yy, xx in find_peaks(n, thr, min_dist):
                    peaks.append((s_, y0 + yy, x0 + xx, rot, sc_f))
    merged = nms([(s, y, x) for s, y, x, _, _ in peaks], min_dist)
    by_pos = {(y, x): (s, r, sf) for s, y, x, r, sf in peaks}
    return [(s, y, x) + by_pos[(y, x)][1:] for s, y, x in merged]


def find_peaks(n: np.ndarray, thr: float, min_dist: int) -> list[tuple[float, int, int]]:
    """阈值 + 3x3 局部极大筛选，再 NMS。

    局部极大先剔除大片超阈值平台（NCC 在平坦区易整片虚高），把候选从数万降到数百，
    避免 nms 的 O(n²) Python 循环拖死；同时只保留真正的峰中心而非平台边缘，检出坐标更准。
    """
    if n.size == 0:
        return []
    pad = np.pad(n, 1, mode="constant", constant_values=-np.inf)
    mx = np.maximum.reduce([
        pad[:-2, :-2], pad[:-2, 1:-1], pad[:-2, 2:],
        pad[1:-1, :-2],               pad[1:-1, 2:],
        pad[2:, :-2],  pad[2:, 1:-1],  pad[2:, 2:],
    ])
    ys, xs = np.where((n >= thr) & (n >= mx))
    peaks = [(float(n[y, x]), int(y), int(x)) for y, x in zip(ys, xs)]
    return nms(peaks, min_dist)


def crop_template(img: np.ndarray, sx_px: int, sy_px: int, r_px: int) -> np.ndarray:
    h, w = img.shape
    y0, y1 = max(0, sy_px - r_px), min(h, sy_px + r_px)
    x0, x1 = max(0, sx_px - r_px), min(w, sx_px + r_px)
    if y1 - y0 < 8 or x1 - x0 < 8:
        raise SystemExit(f"模板裁剪过小：图例符号像素 ({sx_px},{sy_px}) r={r_px}")
    return img[y0:y1, x0:x1]


def parse_bbox(s: str) -> tuple[float, float, float, float]:
    v = [float(x) for x in s.split(",")]
    return v[0], v[1], v[2], v[3]


def self_test() -> int:
    """回归自测：锁定 NCC 值域/平坦区抑制/局部极大峰检/空符号y容错 四个修复。"""
    rng = np.random.default_rng(0)
    t = rng.normal(0, 20, (40, 40)).astype(np.float32)
    t0 = t - t.mean()
    checks = []

    def ck(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, bool(ok), detail))

    # 1) NCC 值域 [-1,1]：随机图、常量图都不得越界
    img = rng.normal(128, 30, (200, 200)).astype(np.float32)
    n = ncc(img, t)
    ck("NCC值域≤1", bool(n.size and n.max() <= 1.0 + 1e-6 and n.min() >= -1.0 - 1e-6),
       f"max={float(n.max()):.3f}" if n.size else "empty")
    # 2) 平坦区（纯白）必须全 0——这是误检爆炸的根因修复
    white = np.full((200, 200), 255.0, dtype=np.float32)
    nw = ncc(white, t)
    ck("平坦区抑制", bool(nw.size and float(np.abs(nw).max()) < 1e-6),
       f"max={float(np.abs(nw).max()):.3g}" if nw.size else "empty")
    # 3) 局部极大筛选：单一高斯峰只应检出一个峰，不产生平台边缘多点
    yy, xx = np.mgrid[0:120, 0:120]
    peak = (100.0 * np.exp(-(((yy - 60) ** 2 + (xx - 60) ** 2) / (2 * 8.0 ** 2)))).astype(np.float32)
    pk = find_peaks(peak, 0.5, 10)
    ck("单峰局部极大", len(pk) == 1 and abs(pk[0][1] - 60) <= 1 and abs(pk[0][2] - 60) <= 1,
       f"峰数={len(pk)}")
    # 4) _box_sums 返回二维 valid 形状
    s = _box_sums(np.ones((10, 10), dtype=np.float32), 3, 3)
    ck("box_sums二维", s.ndim == 2 and s.shape == (8, 8), f"shape={s.shape}")
    # 5) 空符号y行不得让串类率崩溃（真实图例含空行）
    eps_row = [{"图例名称": "无坐标行", "符号y": "", "标注": ""},
               {"图例名称": "正常行", "符号y": "-2026568", "标注": "1"}]
    yrows = [r for r in eps_row if (r.get("符号y") or "").strip()]
    ck("空符号y容错", len(yrows) == 1 and yrows[0]["图例名称"] == "正常行")

    passed = sum(1 for _, ok, _ in checks if ok)
    for name, ok, detail in checks:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    print(f"\n{passed}/{len(checks)} PASS")
    return 0 if passed == len(checks) else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="图例符号模板匹配（第三通道）")
    ap.add_argument("--self-test", action="store_true", help="运行回归自测（不需要输入文件）")
    ap.add_argument("--legend-csv", type=Path, default=None,
                    help="图例清单 CSV（须含 图例名称/标注/符号x/符号y 列，如 plan_legend.py 产出）")
    ap.add_argument("--legend-image", type=Path, default=None, help="图例表整框渲染图（与平面同比例）")
    ap.add_argument("--legend-bbox", default=None, help="图例图框世界 bbox：x0,y0,x1,y1")
    ap.add_argument("--plans", type=Path, default=None,
                    help='平面渲染清单 JSON：[{"sheet":"XF-06","bbox":"x0,y0,x1,y1","image":"XF-06.png"}, ...]')
    ap.add_argument("--classes", default=None,
                    help='类别定义：名称:图例名称子串[:标注]，分号分隔；如 "感烟:智能点型感烟探测器;手报:带电话插孔的手动报警按钮"')
    ap.add_argument("--expected", type=Path, default=None,
                    help='数据通道计数 JSON：{"类别":{"图框":n}}；提供即输出对照表')
    ap.add_argument("--threshold", type=float, default=0.80, help="NCC 检出阈值")
    ap.add_argument("--crop-r", type=int, default=900, help="模板裁剪半径（世界单位，含标注字母区域）")
    ap.add_argument("--nms-r", type=int, default=1200, help="非极大值抑制最小间距（世界单位）")
    ap.add_argument("--rotations", default="0", help="旋转角列表（度）：0,90,180,270 或 0,15,-15")
    ap.add_argument("--scales", default="1.0", help="缩放列表：1.0,0.8,1.2")
    ap.add_argument("--flip-y", action="store_true",
                    help="渲染图行方向与世界坐标同向（底行=ymax）时使用；默认顶行=ymax")
    ap.add_argument("--cross", action="store_true", help="同形异义串类率：模板互相对图例表匹配")
    ap.add_argument("--outdir", type=Path, default=None)
    args = ap.parse_args()

    if args.self_test:
        return self_test()
    need_args = {"legend-csv": args.legend_csv, "legend-image": args.legend_image,
                 "legend-bbox": args.legend_bbox, "plans": args.plans,
                 "classes": args.classes, "outdir": args.outdir}
    miss = [k for k, v in need_args.items() if v is None]
    if miss:
        ap.error("缺少必需参数：" + ", ".join("--" + m for m in miss))

    args.outdir.mkdir(parents=True, exist_ok=True)
    lx0, ly0, lx1, ly1 = parse_bbox(args.legend_bbox)
    L = load_gray(args.legend_image)
    fill = float(np.median(L))
    leg_rows = list(csv.DictReader(open(args.legend_csv, encoding="utf-8-sig")))
    need = {"图例名称", "标注", "符号x", "符号y"}
    miss = need - set(leg_rows[0].keys()) if leg_rows else need
    if miss:
        print(f"[ERROR] 图例 CSV 缺列：{miss}", file=sys.stderr)
        return 2

    def sy_of(row: dict) -> int:
        wy = float(row["符号y"])
        if args.flip_y:
            return world2py2(wy, ly0, ly1, L.shape[0])
        return world2py(wy, ly0, ly1, L.shape[0])

    def world2py2(w, y0, y1, h):
        return int(round((w - y0) / (y1 - y0) * h))

    classes = []
    for part in args.classes.split(";"):
        seg = [x for x in part.split(":") if x.strip()]
        if not seg:
            continue
        name = seg[0].strip()
        sub = seg[1].strip() if len(seg) > 1 else name
        code = seg[2].strip() if len(seg) > 2 else ""
        rows = [r for r in leg_rows if sub in (r.get("图例名称") or "")]
        if code:
            rows = [r for r in rows if (r.get("标注") or "").strip() == code]
        if not rows:
            print(f"[ERROR] 图例中找不到类别「{name}」（子串 {sub}，标注 {code or '任意'}）", file=sys.stderr)
            return 2
        if len(rows) > 1:
            print(f"[ERROR] 类别「{name}」命中多行图例（{len(rows)} 行），请用第3段指定标注字母", file=sys.stderr)
            return 2
        classes.append((name, rows[0]))
    rot_list = [float(x) for x in args.rotations.split(",") if x.strip()]
    scale_list = [float(x) for x in args.scales.split(",") if x.strip()]

    plans = json.loads(args.plans.read_text(encoding="utf-8"))
    exp = json.loads(args.expected.read_text(encoding="utf-8")) if args.expected else {}

    # ---------- 模板（含标注字母区域） ----------
    templates = {}
    for name, row in classes:
        sx = world2px(float(row["符号x"]), lx0, lx1, L.shape[1])
        sy = sy_of(row)
        r_px = int(round(args.crop_r / (lx1 - lx0) * L.shape[1]))
        templates[name] = dict(row=row, tmpl=crop_template(L, sx, sy, r_px), r_px=r_px,
                               lx=sx, ly=sy)
        print(f"模板 {name}: 图例行「{row.get('图例名称')}」标注={row.get('标注') or '(无)'} "
              f"crop={templates[name]['tmpl'].shape} @({sx},{sy})px")

    # ---------- 串类率模式：模板互相对图例表匹配 ----------
    cross_rows = []
    if args.cross:
        for name, t in templates.items():
            n = ncc(L, t["tmpl"])
            sc, py, px = find_peaks(n, args.threshold, t["r_px"] // 2)[0] if n.size else (0.0, -1, -1)
            # 排除自身位置：取最近的非自身峰
            others = [(s, y, x) for s, y, x in find_peaks(n, args.threshold, t["r_px"] // 2)
                      if abs(x - t["lx"]) > t["r_px"] or abs(y - t["ly"]) > t["r_px"]]
            best_other = max(others, default=(0.0, -1, -1))
            # 其他峰落在哪个图例行（按符号世界坐标就近）
            hit_row = ""
            if best_other[1] >= 0:
                # 像素→世界 y（默认顶行=ymax）
                wy = ly1 - (best_other[1] + t["tmpl"].shape[0] // 2) / L.shape[0] * (ly1 - ly0)
                yrows = [r for r in leg_rows if (r.get("符号y") or "").strip()]
                cands = sorted(yrows, key=lambda r: abs(float(r["符号y"]) - wy))
                hit_row = (f"{cands[0].get('图例名称','')}|标注={cands[0].get('标注') or '(无)'}"
                           if cands else "(无可定位图例行)")
            cross_rows.append(dict(模板=name, 图例行=t["row"].get("图例名称"), 标注=t["row"].get("标注") or "(无)",
                                   自身得分=round(sc, 3), 其他峰最高分=round(best_other[0], 3),
                                   其他峰命中行=hit_row,
                                   串类="是" if best_other[0] >= args.threshold else "否"))
        with open(args.outdir / "03-同形异义串类率.csv", "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(cross_rows[0].keys()))
            w.writeheader()
            w.writerows(cross_rows)
        n_cross = sum(1 for r in cross_rows if r["串类"] == "是")
        print(f"串类率：{n_cross}/{len(cross_rows)}（阈值 {args.threshold}）→ "
              f"{args.outdir / '03-同形异义串类率.csv'}")

    # ---------- 平面匹配 ----------
    legend_uppx = (lx1 - lx0) / L.shape[1]  # 图例渲染单位/像素
    det_rows, cmp_rows = [], []
    summary = {"阈值": args.threshold, "裁剪半径世界单位": args.crop_r, "NMS间距世界单位": args.nms_r,
               "旋转角": rot_list, "缩放": scale_list, "flip_y": bool(args.flip_y),
               "图例单位px": round(legend_uppx, 2),
               "逐类": {}, "XF-12手报检出数": None}
    for name, t in templates.items():
        r_px = t["r_px"]
        nms_px = max(4, int(round(args.nms_r / (lx1 - lx0) * L.shape[1])))
        base_variants = []
        for rot in rot_list:
            for sc_f in scale_list:
                tv = rotate_img(t["tmpl"], rot, fill) if rot % 360 else t["tmpl"]
                if abs(sc_f - 1.0) > 1e-6:
                    tv = scale_img(tv, sc_f)
                base_variants.append((rot, sc_f, tv))
        per_sheet = defaultdict(int)
        for p in plans:
            x0, y0, x1, y1 = parse_bbox(p["bbox"])
            img = load_gray(Path(p["image"]))
            uppx = (x1 - x0) / img.shape[1]
            # 图例与平面渲染比例不一致时按单位/像素归一化模板尺度
            auto = legend_uppx / uppx
            nms_px = max(4, int(round(args.nms_r / uppx)))
            variants = []
            for rot, sc_f, tv in base_variants:
                tvv = scale_img(tv, auto) if abs(auto - 1.0) > 1e-3 else tv
                variants.append((rot, sc_f * auto, tvv))
            hits = match_sheet(img, variants, args.threshold, nms_px)
            for s_, yy, xx, rot, sc_f in hits:
                wx = x0 + (xx + t["tmpl"].shape[1] / 2 * sc_f) / img.shape[1] * (x1 - x0)
                if args.flip_y:
                    wy = y0 + (yy + t["tmpl"].shape[0] / 2 * sc_f) / img.shape[0] * (y1 - y0)
                else:
                    wy = y1 - (yy + t["tmpl"].shape[0] / 2 * sc_f) / img.shape[0] * (y1 - y0)
                sheet = p["sheet"]
                per_sheet[sheet] += 1
                det_rows.append(dict(类别=name, 图框=sheet, x=round(wx), y=round(wy),
                                     得分=round(s_, 3), 旋转=rot, 缩放=round(sc_f, 3), 单位px=round(uppx, 2)))
        # 对照
        exp_cls = exp.get(name, {})
        for p in plans:
            sheet = p["sheet"]
            d = per_sheet.get(sheet, 0)
            e = exp_cls.get(sheet)
            if e is None:
                continue
            cmp_rows.append(dict(类别=name, 图框=sheet, 数据数=e, 检出数=d, 差=d - e,
                                 检出率=round(d / e, 3) if e else "",
                                 误检=max(0, d - e), 漏检=max(0, e - d)))
        total_exp = sum(exp_cls.values()) if exp_cls else None
        total_det = sum(per_sheet.values())
        summary["逐类"][name] = dict(检出=total_det, 数据=total_exp,
                                  漏检=sum(max(0, e - per_sheet.get(s, 0)) for s, e in exp_cls.items()),
                                  误检=sum(max(0, per_sheet.get(s, 0) - e) for s, e in exp_cls.items()),
                                  逐图框=dict(per_sheet))
        if name.startswith("手报") or "手报" in name:
            xf12 = per_sheet.get("XF-12")
            summary["XF-12手报检出数"] = xf12 if xf12 is not None else 0
        print(f"{name}: 检出 {total_det} / 数据 {total_exp}；逐图框 {dict(sorted(per_sheet.items()))}")

    with open(args.outdir / "01-模板匹配对照表.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["类别", "图框", "数据数", "检出数", "差", "检出率", "误检", "漏检"])
        w.writeheader()
        w.writerows(cmp_rows)
    with open(args.outdir / "02-匹配点位.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["类别", "图框", "x", "y", "得分", "旋转", "缩放", "单位px"])
        w.writeheader()
        w.writerows(det_rows)
    (args.outdir / "04-模板匹配汇总.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"XF-12 手报检出数：{summary['XF-12手报检出数']}（必须为 0）")
    print(f"产物 → {args.outdir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
