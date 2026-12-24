# modules/shared/cad-parser · CAD 解析输出标准化

## 职责
调用 `maiyulao-cad`（唯一解析器，不替换）并把输出规范成统一 schema：实体、文字、块实例、块属性、图层、图框、坐标单位、未知实体/OLE、失败清单；产出完整性报告（解析失败文件、缺失 XREF、字体缺失、实体分类计数）。批量解析给出每文件成功/失败/原因，失败不得静默跳过。

## 输入
- DWG/DXF 文件、项目 `.maiyulao-context.toml`（图层/块名映射）
- `maiyulao-cad inspect/query/doctor --json` 原始输出

## 输出
- 统一 `parsed.json`（必选/可选字段分层）＋完整性报告
- 文字索引（跨文件检索用，阶段 3 后）
- 失败清单（文件、原因、缺失资源）

## 依赖
maiyulao-cad（本机已装）；可选 PyMuPDF 仅用于 PDF 兜底诊断（`render_vector_pdf.py` 属 render-engine）

## 调用条件
- 第 3 步数字化前置及任何需要图元/文字的步骤前调用
- maiyulao-cad 不可用时降级为 PDF 兜底并在成果说明，不得伪造解析结果

## 禁止事项
- 不引入 ODA / ezdxf / Ollama / 外部 VLM 等第二解析链
- 不静默跳过解析失败文件；不把 `frame_count` 当图框数
- 不将 OCR 用于 DWG（DWG 只走结构化解析）
- 不修改原始 DWG

## 完成判定
- 全部已收 DWG 有解析结果或失败原因；失败文件在成果中列明
- schema 必选字段齐全；实体/文字/块计数与旧提取对账一致
- 完整性报告列出未知实体/OLE/缺失 XREF/字体缺失

## 现有文件归属
- `references/图元级核查接口说明.md`（§五 解析输出标准化 schema 与调用）
- `scripts/verify_install.py`（环境自检部分由 tests 维护）
- **阶段 3 已落地（1.0.41）**：`scripts/normalize_cad.py`（统一 `parsed.json` schema 1.0.0，固定 `inspect --json --full --include-entities --include-occluded` + `measure --json` + `query --instances --json` 分页；源文件 sha256 前后只读校验；失败逐文件登记 `parsed_manifest.json`；`--self-test`）与 `scripts/completeness_report.py`（计数口径 + 天正/XREF/字体/单位/OLE/失败清单，`--self-test`）；夹具为脚本内置合成样本。
- 阶段 3 实测（2026-12-24，4 DWG）：`parsed.json` 顶层实体 3 142 / 1 495 / 20 048 / 9 934（计数一致 4/4，失败 0）；顶层文字实体（TEXT+MTEXT）与展开文字片段分列（如 T23：5 941 vs 22 702）；块实例顶层 vs 展开（T23：4 667 vs 23 659，含属性 12 114）；未知实体两层口径分列（T23：记录层 34 / 顶层 1）；SHX 字体缺失合计 77 个、XREF 缺失 0、OLE 记录 36 条（未提取 4）；单位仅 3#电气 由 INSUNITS 确认毫米，另 3 个文件 INSUNITS=0（Unitless，单位未确认）。图框数仍以注册表为准（T23 inspect 1 框 / 注册表 67 框）。
