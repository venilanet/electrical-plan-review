# electrical-plan-review 模块索引（阶段 1：逻辑分离，文件未搬迁）

> 本目录是模块边界的唯一索引。**阶段 1 只做逻辑分离**：现有参考、脚本、资产文件全部原地保留，在下方「现有文件归属」标出所属模块；后续阶段逐模块搬迁，每迁一个跑全量回归，断链即回滚该模块。
>
> 模块间只通过**统一落盘数据**传递：图纸注册表、适用检查项清单、审查执行台账、证据编号、问题记录。模块之间不得直接 import 对方内部函数；新增能力先落模块 README，再写脚本。

## 一、模块总表（14 份 README）

| # | 模块 | 目录 | 职责一句话 | 主要输入 | 主要产出 |
|---|---|---|---|---|---|
| 0 | 根入口 | [`README.md`](README.md)（本文件） | 唯一入口：项目初始化→类型识别→模块调度→统一工作流→闸门→成果 | 用户资料 | 流程调度与成果要求 |
| 1 | 图纸注册 | [`drawing-register/`](drawing-register/README.md) | 图纸目录/图号/图名/图签三源核对、缺号重号版本异常 | DWG 图框/图签文字、目录页、文件名 | 图纸注册表、目录核对表、图签核对表、异常清单 |
| 2 | 电气各专业 | [`electrical-specialty/`](electrical-specialty/README.md) | 9 个电气专业规则包与专业覆盖表（阶段 5 再建 9 子目录） | 适用清单、图纸证据 | 专业结论、专业覆盖表 |
| 3 | 配电箱深度审查 | [`panel-deep-audit/`](panel-deep-audit/README.md) | 逐电箱逐回路（R01~R11/G9/G10）＋深度审查（D/C/X/G13） | 系统图 inspect、26 列清单、补充参数、跨图纸表 | 回路清单、校核结果、问题记录、计算明细、报告 |
| 4 | 图纸协调 | [`drawing-coordination/`](drawing-coordination/README.md) | 平面图元审查（图例/映射/设备/间距）＋跨图纸/跨专业对撞 | instances/texts、图框、图例、他专业图纸 | 图例映射、设备清单、间距明细、对撞表 |
| 5 | cad-parser | [`shared/cad-parser/`](shared/cad-parser/README.md) | 解析输出标准化：实体/文字/块/属性/图层/图框/坐标 | DWG/DXF、maiyulao-cad JSON | 统一 parsed.json ＋完整性报告 |
| 6 | drawing-registry | [`shared/drawing-registry/`](shared/drawing-registry/README.md) | 图纸注册表数据模型与读写（跨模块唯一图纸清单） | drawing-register 产物 | 注册表 JSON/CSV |
| 7 | project-data | [`shared/project-data/`](shared/project-data/README.md) | 项目/任务数据模型：项目标签、适用清单、台账、问题模型 | 用户输入、模块产物 | 统一 JSON/CSV、项目初始化 |
| 8 | render-engine | [`shared/render-engine/`](shared/render-engine/README.md) | 整图/分图框/区域渲染标准化；参数固化与坐标回溯 | DWG、bbox/图框 | PNG＋render_meta.json/tiles_index |
| 9 | calculation-engine | [`shared/calculation-engine/`](shared/calculation-engine/README.md) | 电气确定性计算：负荷/电流/压降/载流量/间距/极数 | 参数表 | 计算结果＋公式＋输入＋依据 |
| 10 | standards-engine | [`shared/standards-engine/`](shared/standards-engine/README.md) | 规范主库、强条库、适用性、证据类型、引用资格 | 主库/强条/原文增补/答疑 | 适用清单、引用判定、核查清单数据 |
| 11 | evidence-engine | [`shared/evidence-engine/`](shared/evidence-engine/README.md) | 证据定位/证据链、双通道冲突清单、识别等级、覆盖五数、质量闸门 G0~G14 | 各模块结论＋图元/视觉证据 | 证据编号、台账、冲突清单、覆盖报告、闸门报告 |
| 12 | report-engine | [`shared/report-engine/`](shared/report-engine/README.md) | 意见归类/措辞/四段四列意见单、xlsx、人工核查清单、复核销项 | 台账/问题记录/依据 | 意见单 md/xlsx、核查表、人工清单 |
| 13 | tests | [`tests/`](tests/README.md) | 自检、一致性、基准评测、真实 DWG 回归 | 仓库＋夹具＋答案集 | 退出码/报告 |

## 二、统一工作流与模块对应（顺序写死，详见根 `SKILL.md`）

| 步 | 工作流步骤 | 负责模块 |
|---|---|---|
| 1 | 图纸注册（项目初始化＋资料完整性＋图纸注册表） | project-data、drawing-register、drawing-registry |
| 2 | 适用清单生成（641+26 全量＋131＋143，带证据类型） | standards-engine |
| 3 | 数字化前置（0.6：图框/图例/映射/设备/计数对账） | cad-parser、render-engine、drawing-coordination、calculation-engine |
| 4 | 分专业审查（含平面 3c-3；9 专业、强条、正推/反查、补充资料） | electrical-specialty、drawing-coordination |
| 5 | 配电箱深度审查（3c/3c-2/3c-4） | panel-deep-audit、calculation-engine |
| 6 | 跨图纸/跨专业关联（3g、X01~X12、E01~E08） | drawing-coordination、panel-deep-audit |
| 7 | 双通道校验与冲突清单（G12 新口径） | evidence-engine |
| 8 | 台账对账与覆盖五数 | evidence-engine、standards-engine |
| 9 | 意见单生成（未核实标记＋人工核查清单） | report-engine |
| 10 | 质量闸门（G0~G14，`project_audit.py --full`） | evidence-engine、tests |

## 三、现有文件归属（阶段 1 盘点；文件仍在原处）

### references/

| 文件 | 归属模块 |
|---|---|
| `00-导航.md` | 根入口（资料索引） |
| `项目类型映射.md`、`强条索引.md`、`强条清单接入.md`、`规范库.md`、`规范体系对照表.md`、`旧规范禁用清单.md`、`地方审查资料接入.md`、`校审提纲接入.md`、`规范组答疑与广东电缆防火规程.md`、`本地规范库接入.md`、`条文回链.md`、`审查防漏与流程优化.md` | standards-engine |
| `审查要点.md`、`审查要点-细化.md`（131 项）、`常见问题审查清单.md`（143 项）、`专业分类与强条审查.md` | electrical-specialty |
| `平面图审查.md`（双通道口径由 evidence-engine 定义）、`跨专业接口审查.md`、`视觉审查清单.md` | drawing-coordination |
| `配电系统图逐电箱逐回路核查.md`、`配电箱深度审查/00~04` | panel-deep-audit |
| `载流量核查.md` | calculation-engine（规则）＋ panel-deep-audit（调用） |
| `审查执行台账.md`、`意见归类.md`（状态枚举与归类）、`全范围视觉审查与全面性覆盖.md`、`图元级核查接口说明.md` | evidence-engine |
| `意见单规范.md`、`意见措辞.md` | report-engine |
| `data/规范主库.csv`、`data/强条条文库.csv`、`data/强条条文库-原文增补.csv`、`data/强条索引26项-证据类型.csv`、`data/证据类型分布.json`、`data/强条清单.csv`、`data/网盘原文/`、答疑文本、校审提纲/地方资料 CSV | standards-engine |
| `data/开关导线匹配表-示例.csv`、`data/载流量修正-示例.csv` | calculation-engine（演示数据） |
| `data/README.md`、`data/图集登记表.csv`、`data/版本差异确认清单.csv` | standards-engine |

### scripts/

| 脚本 | 归属模块 |
|---|---|
| `build_scope.py`、`build_funnel.py`、`build_spec_matrix.py`、`check_spec_coverage.py`、`tag_evidence_type.py`、`build_fulltext_augment.py`、`sync_spec_stats.py`、`search_local_spec.py` | standards-engine |
| `plan_sheets.py` | drawing-register（图框部分）＋ drawing-coordination |
| `extract_titleblock.py`、`register_ledger.py` | drawing-register（图签字段抽取、注册表/目录图签核对/四表 xlsx） |
| `normalize_cad.py`、`completeness_report.py` | shared/cad-parser（阶段 3：统一 parsed.json + 解析完整性报告） |
| `render_std.py` | shared/render-engine（阶段 3：整图/分图框/区域重叠 15% 渲染 + tiles_index） |
| `evidence_split.py` | shared/evidence-engine（阶段 3：证据三分离 + 证据编号贯穿校验） |
| `lookup_19dx101.py`、`validate_19dx101_tables.py`、`recalc_circuits_19dx101.py` | shared/calculation-engine（阶段 4：19DX101-1 查表/默认口径/表校验/真实回路复核） |
| `lookup_conduit.py` | shared/calculation-engine（阶段 4：使用者整理版《穿管.pdf》保护管选择表最小管径校核，放大一级不判错） |
| `panel_topology.py` | panel-deep-audit（阶段 4：上下级拓扑、断链/双上级/重复编号/环） |
| `plan_legend.py`、`plan_mapping.py`、`plan_devices.py`、`plan_counts.py`、`plan_template_match.py` | drawing-coordination |
| `extract_panel_circuits.py`、`check_panel_circuits.py`、`extract_panel_registry.py`、`check_panel_registry.py`、`panel_deep_audit.py` | panel-deep-audit |
| `render_vector_pdf.py` | render-engine |
| `project_audit.py`、`build_coverage_summary.py`、`visual_coverage_audit.py`、`text_vision_diff.py` | evidence-engine |
| `build_opinion_xlsx.py`、`build_checklist_sheets.py`、`build_review_checklist.py`、`ingest_opinions.py` | report-engine |
| `verify_install.py`、`consistency_check.py`、`benchmark_eval.py`、`baseline_probe.py` | tests |

### assets/

| 文件 | 归属模块 |
|---|---|
| `审查执行台账-模板.csv`、`全范围视觉审查台账-模板.csv`、`视觉疑似清单-模板.csv`、`适用检查项清单-模板.csv` | evidence-engine |
| `配电系统图-电箱回路清单-模板.csv`、`配电箱深度审查-*-模板.csv`（4 张） | panel-deep-audit |
| `意见单模板-A.md`、`意见单模板-B.md`、`电气专业审查意见单-空白模板.md` | report-engine |
| `图纸注册表-模板.csv`、`目录核对表-模板.csv`、`图签核对表-模板.csv`、`图纸异常清单-模板.csv` | drawing-register |

## 四、约束

- 新增文件先在对应模块 README「现有文件归属」登记；未登记的文件不得被根 SKILL 直接调度。
- 跨模块调用走落盘数据或脚本命令行，不 import 对方内部模块；同一规则只在一处维护，其他位置只引用。
- 模块 README 的「完成判定」是验收口径；模块未达完成判定时，根 SKILL 须把对应步骤标 `BLOCKED/NOT_RUN`，不得假设已完成。
