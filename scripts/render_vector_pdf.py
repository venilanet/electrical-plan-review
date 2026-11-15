# -*- coding: utf-8 -*-
"""转曲矢量 PDF 诊断 + 分区渲染（无文字层图纸专用）。

典型用法：
    python render_vector_pdf.py 图纸.pdf --diagnose
    python render_vector_pdf.py 图纸.pdf --all --scale 0.8 --gray
    python render_vector_pdf.py 图纸.pdf --page 1 --clip 0.03,0.03,0.31,0.34 --scale 4.0

设计约束：
- 整页只用低倍率（0.6～1.0）看版式；高倍率必须配 --clip，避免 A0 图内存不足。
- 每次渲染后立刻释放 pixmap 并 gc.collect()。
- --clip 为页面归一化坐标：左,上,右,下（0~1），按页面实际尺寸换算。
- 成果须声明「视觉辨认，小字可能误读，正式出单前须放大复核原图」。
"""
from __future__ import annotations

import argparse
import gc
import sys
from pathlib import Path

try:
    import fitz  # PyMuPDF
except ImportError:
    raise SystemExit(
        "缺少 PyMuPDF。请先执行：pip install -r requirements.txt\n"
        "（或 pip install PyMuPDF>=1.23）"
    )


def diagnose(doc: fitz.Document) -> None:
    print(f"页数：{doc.page_count}")
    print(f"{'页':>4} {'尺寸(pt)':>16} {'文字字符':>10} {'字体':>6} {'图片':>6} {'绘图对象':>10}  判定")
    for i, page in enumerate(doc, 1):
        chars = len(page.get_text())
        fonts = len(page.get_fonts())
        images = len(page.get_images())
        drawings = len(page.get_drawings())
        rect = page.rect
        verdict = "转曲矢量（无文字层）" if chars == 0 and fonts == 0 else "有文字层，可直接抽取"
        print(f"{i:>4} {f'{rect.width:.0f}x{rect.height:.0f}':>16} "
              f"{chars:>10} {fonts:>6} {images:>6} {drawings:>10}  {verdict}")
    print("\n提示：文字字符=0 且字体=0 时，不得宣称「已读全文」，须渲染后视觉辨认。")


def parse_clip(value: str) -> tuple[float, float, float, float]:
    parts = [p.strip() for p in value.split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("--clip 需要 4 个数字：左,上,右,下")
    try:
        l, t, r, b = (float(p) for p in parts)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"--clip 含非数字：{exc}") from exc
    if not (0 <= l < r <= 1 and 0 <= t < b <= 1):
        raise argparse.ArgumentTypeError("--clip 需满足 0<=左<右<=1 且 0<=上<下<=1")
    return l, t, r, b


def render(doc: fitz.Document, out_dir: Path, *, pages: list[int], scale: float,
           clip: tuple[float, float, float, float] | None, gray: bool,
           prefix: str) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    colorspace = fitz.csGRAY if gray else fitz.csRGB
    made: list[Path] = []
    for pno in pages:
        if not 1 <= pno <= doc.page_count:
            print(f"跳过：页码 {pno} 超出范围 1~{doc.page_count}", file=sys.stderr)
            continue
        page = doc[pno - 1]
        rect = page.rect
        target = rect
        if clip:
            l, t, r, b = clip
            target = fitz.Rect(rect.x0 + rect.width * l, rect.y0 + rect.height * t,
                               rect.x0 + rect.width * r, rect.y0 + rect.height * b)
        pix = None
        try:
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale),
                                  clip=target, colorspace=colorspace, alpha=False)
            suffix = "clip" if clip else "full"
            name = f"{prefix}_p{pno:02d}_{suffix}_{scale:g}x.png"
            path = out_dir / name
            pix.save(str(path))
            made.append(path)
            print(f"OK  p{pno:02d}  {pix.width}x{pix.height}  -> {path}")
        finally:
            del pix
            gc.collect()
    return made


def main() -> int:
    ap = argparse.ArgumentParser(
        description="转曲矢量 PDF 诊断与分区渲染",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__)
    ap.add_argument("pdf", help="图纸 PDF 路径")
    ap.add_argument("--diagnose", action="store_true", help="只输出文字层/字体/图片/绘图对象统计")
    ap.add_argument("--all", action="store_true", help="渲染全部页（整页低倍）")
    ap.add_argument("--page", type=int, action="append", help="指定页码（1 起），可重复")
    ap.add_argument("--clip", type=parse_clip, help="局部裁切：左,上,右,下（0~1 归一化）")
    ap.add_argument("--scale", type=float, default=0.8, help="渲染倍率，默认 0.8")
    ap.add_argument("--gray", action="store_true", help="灰度输出，文件更小")
    ap.add_argument("--out", help="输出目录；缺省为 <PDF 同目录>/<文件名>_render")
    ap.add_argument("--prefix", default="dwg", help="输出文件名前缀")
    args = ap.parse_args()

    src = Path(args.pdf).expanduser().resolve()
    if not src.is_file():
        raise SystemExit(f"找不到 PDF：{src}")
    if args.scale <= 0 or args.scale > 8:
        raise SystemExit("--scale 需在 (0, 8] 范围内")
    if args.clip and args.scale < 2:
        print("提示：局部裁切通常需 --scale 3.0 以上才能读清小字", file=sys.stderr)
    if not args.clip and args.scale > 1.5:
        print("⚠️ 整页高倍渲染可能内存不足，建议改用 --clip 或降低 --scale", file=sys.stderr)

    doc = None
    try:
        doc = fitz.open(str(src))
        if args.diagnose or not (args.all or args.page):
            diagnose(doc)
            if not (args.all or args.page):
                print("\n未指定 --all / --page，仅做诊断。渲染示例：")
                print(f"  python render_vector_pdf.py \"{src.name}\" --all --scale 0.8 --gray")
                print(f"  python render_vector_pdf.py \"{src.name}\" --page 1 --clip 0.03,0.03,0.31,0.34 --scale 4.0")
                return 0
        out_dir = (Path(args.out).expanduser().resolve() if args.out
                   else src.with_name(src.stem + "_render"))
        pages = list(range(1, doc.page_count + 1)) if args.all else sorted(set(args.page or []))
        if not pages:
            raise SystemExit("没有指定要渲染的页码")
        made = render(doc, out_dir, pages=pages, scale=args.scale,
                      clip=args.clip, gray=args.gray, prefix=args.prefix)
        print(f"\n共生成 {len(made)} 张，目录：{out_dir}")
        print("⚠️ 视觉辨认，小字可能误读，正式出单前须放大复核原图。")
        return 0
    finally:
        if doc is not None:
            doc.close()
        gc.collect()


if __name__ == "__main__":
    raise SystemExit(main())
