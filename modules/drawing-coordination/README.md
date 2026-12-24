# modules/drawing-coordination · 平面图与跨图纸/跨专业关联

## 职责
1. **平面图元审查（3c-3）**：图框逐框拆 → 图例说明提取 → 几何指纹图例映射（识别等级：指纹确定 / 模板确定 / 待确认 / 未识别；旧称「属性辅助」并入待确认）→ 设备清单与间距计算 → 计数口径对账 → 平面类强条按证据类型分流。
2. **跨专业接口与跨图纸关联（3g 等）**：8 类接口（建筑/结构/给排水/暖通/电梯/消防/工艺/光伏充电）＋消防联动因果矩阵；电气相关对撞项（A3/A4/A6/A7/A9/A12/A13/A14/A17/A18/A19）与 E01~E08 去重成一张对撞表。
3. **专业固化状态（1.0.48 阶段 6 批次 2）**：火灾自动报警平面已固化并按双通道口径复核（122 待确认 + 40 未识别逐类处置）；照明/应急照明/疏散指示平面程序通道已固化（1089 顶层实例、7 类错漏检查清单；G507 程序 PASS 待双通道复核，待使用者核数）；跨专业对撞 CD-01～CD-16 承接 X01～X12；其余专业平面未固化 → 计未覆盖并注明专业，人防/节能/抗震正推规则为 0 维持未覆盖。

## 输入
- `instances/texts` JSON（来自 cad-parser）、图框清单、图例表、渲染图（分幅，重叠 15%）
- 适用清单中证据类型含「平面图元」的强条行
- 其他专业图纸/提资文件（跨专业对撞用）

## 输出
- 平面数字化：`01-图框清单.csv`、`02-图例清单-原始.csv`、`02-图例映射表.csv`、`02-平面未匹配块清单.csv`、`03-设备清单.csv`、`04-间距计算-明细.csv`、`05-房间名标签与最近探测器.csv`、`01-计数口径对账.json`
- 跨专业对撞表、接口清单（BLOCKED 写清缺什么资料）
- 平面类五数（适用/已审/未覆盖/BLOCKED/N/A）供覆盖汇总单列

## 依赖
cad-parser、render-engine、calculation-engine（间距/覆盖计算）、evidence-engine（证据等级、双通道、G11/G12）、standards-engine（证据类型）

## 调用条件
- 收到平面图（DWG/PDF）即触发 3c-3；适用清单存在「平面图元」条目也触发
- 第 6 步接其他专业资料时触发跨专业关联；缺他专业资料 → 对撞项 BLOCKED 并写缺什么

## 禁止事项
- 平面布置类强条没有平面图元证据，不得判符合；不得拿文字证据冒充平面审查
- 设备身份以图纸图例说明为唯一依据（符号几何 + 邻近标注字母双重对到图例行）；属性自述只作辅助信息
- 回路只认设备属性里的回路编号并与系统图对照；无编号报「无编号」，不按图层/管线猜
- 最近邻距离只作筛查线索；手报直线超限可坐实，直线未超不得直接判符合
- 模板确定不得单独作判定/计数依据；未识别计未覆盖；待确认须标注
- 缺闭合房间边界/层高/保护面积分档 → BLOCKED，不硬判

## 完成判定
- 已收平面图图框/图例/映射/设备/间距/计数对账六类产物齐全；计数子集≤全集
- 适用平面类强条逐条有六态结论，结论挂图号+坐标（G11）
- 平面类五数单列，未覆盖>0 写「平面范围受限」
- 跨专业对撞表每项有状态（命中 / BLOCKED 写缺资料 / N/A 写理由）

## 现有文件归属
- `references/平面图审查.md`（双通道口径以 evidence-engine 为准，本文件只写平面落地）、`references/专业平面固化-照明与应急疏散.md`、`references/跨专业关联与对撞表.md`
- `references/跨专业接口审查.md`、`references/视觉审查清单.md`
- `scripts/plan_sheets.py`（与 drawing-register 共用）、`scripts/plan_legend.py`、`scripts/plan_mapping.py`、`scripts/plan_devices.py`、`scripts/plan_counts.py`、`scripts/plan_template_match.py`、`scripts/plan_disposition.py`、`scripts/plan_lighting_solidify.py`、`scripts/cross_discipline_collision.py`
- `references/data/平面未匹配块处置清单.csv`、`references/data/照明平面固化-实测基准/`、`references/data/跨专业对撞表-基准.csv`
- `assets/视觉疑似清单-模板.csv`（与 evidence-engine 共用）
