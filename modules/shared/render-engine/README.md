# shared/render-engine · 渲染引擎

## 职责
提供整图 / 分图框 / 区域（bbox）渲染的标准化：固定渲染参数、输出 `render_meta.json` 与 `tiles_index.json`（图号、bbox、像素尺寸、主题、重叠率、源文件哈希），保证任一疑似点可回溯 bbox 并重渲染。含转曲矢量 PDF 的诊断与渲染（`render_vector_pdf.py`）。

## 输入
DWG/DXF、图框 bbox（来自 drawing-register/plan_sheets）、页面/区域坐标

## 输出
- PNG/JPEG 渲染图（分幅默认**重叠 15%、`--theme color --max-px 2200`**）
- `render_meta.json` / `tiles_index.json`
- 转曲 PDF 诊断结果（`text_chars`/`fonts`）

## 依赖
maiyulao-cad `render --bbox/--split-frames`；PyMuPDF（`render_vector_pdf.py`）

## 调用条件
- 需要看图/裁切取证的步骤前调用（0.6 视觉通道、3.2× 放大复核、转曲 PDF 读图）
- 坐标须来自图框 bbox 或已记录的页面归一化坐标，不凭印象裁切

## 禁止事项
- 不得只凭低倍整页图读关键数值；关键数值须 ≥3.2× 放大复核
- 不得用 bw 主题或过大裁切造成漏字后仍下结论（须彩色小裁切复核）
- 不得丢弃渲染参数/源文件哈希导致无法回溯
- 不内置 OCR；转曲图只做诊断+视觉辨认，并声明「小字可能误读，须放大复核原图」

## 完成判定
- 渲染产物带源文件哈希、bbox、像素尺寸、主题、重叠率
- 任取一结论可据 meta 重新渲染同一区域
- 转曲 PDF 有诊断结论；无文字层时不得宣称已读全文

## 现有文件归属
- `scripts/render_vector_pdf.py`
- 0.6 数字化前置的渲染参数（见根 SKILL 与 `references/平面图审查.md`）
- **阶段 3 已落地（1.0.41）**：`scripts/render_std.py`（整图 / 分图框 / 区域分幅，默认参数固化 `theme=color`、`max_px=2200`、`max_kb=2000`、`overlap=0.15`；图框取 drawing-registry 注册表，缺注册表回退 inspect 并告警；输出 `render_meta.json` 与 `tiles_index.csv/.json`，字段含 render_id / 图号 / drawing_id / bbox / 像素 / 图片 sha256 / 源哈希；`--dry-run` 计划与 `--self-test`）。原计划的 `render_dwg.py` 由本脚本承担，不再另建。
