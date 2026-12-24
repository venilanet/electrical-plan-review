# electrical-plan-review · 建筑电气施工图审查 Skill

一个面向 WorkBuddy 的建筑电气施工图审查技能包：把真实审查意见单沉淀的判定口径、检查清单、强条索引、措辞格式和出单脚本打包在一起，用来辅助审查建筑电气专业施工图并生成可填写的《电气专业审查意见单》。

> 本仓库是**技能本体**：仓库根目录就是技能目录（`SKILL.md` 在根），下载后整个文件夹放进技能目录即可，不需要编译、不需要数据库、不联网读取任何私有资料。
>
> **依赖如实说明（非完全开箱即用）**：DWG 解析需另装 `maiyulao-cad` 技能/CLI 并加入 PATH；部分脚本依赖 `numpy`、`Pillow`、`openpyxl`（`verify_install.py` 会提示缺失项）；条文原书核查走使用者本地规范库，不随仓库分发。见 `references/新手入口-从DWG到出单.md`。

---

## 它能做什么

| 能力 | 说明 |
| --- | --- |
| 项目类型判定 | 先从图纸自动判住宅/公建/车库/厂房/医疗…并叠加标签，再按 L0～L4 分层加载本次该审的规范子集 |
| 强条优先核查 | 按 GB 55xxx 全文强制性通用规范 26 个审查项逐条过，附 29 项「原强条已废止」防误判清单 |
| 双清单补漏 | **正推** 12 组 131 项细化检查表 + **反查** 12 组 143 项常见问题，并行跑、命中合并去重 |
| 回路与安全 | 核 `Ib≤In≤Iz`、开关/导线/电表匹配、敷设方式与修正系数、上下级选择性、RCD、消防线路耐火、切非 |
| 逐电箱逐回路 | 收到配电系统图按电箱建 26 列回路清单（每箱进线 1 行＋每条出线 1 行），`check_panel_circuits.py` 跑 R01～R11 确定性校核（缺 Iz 判 BLOCKED）；候选取图须逐行核，G9 闸门校验 |
| 电箱名称三源对照 | 系统图↔平面图↔竖向干线逐箱对照：名称写法冲突/干线漏列→FAIL，单侧未见→BLOCKED（疑似漏箱/漏注）；`extract_panel_registry.py` + `check_panel_registry.py`，G10 闸门 |
| **配电箱系统深度审查** | 3c-2 之上的计算与关联层（1.0.35）：九步流程逐箱逐回路独立复算负荷/电流/载流量/电压损失/N-PE/短路分断，检查接地保护与箱体安装条件，跨 7 类图纸核五要素一致性；缺参不假设、依据不编造条号；输出 12 字段 A～D 级问题记录与计算明细，回路覆盖率 100%，G13 闸门；`panel_deep_audit.py` |
| **全范围视觉审查与全面性覆盖** | 3c-5（1.0.36）：收到任何电气图纸即按视觉十二条 V01～V12 全范围目视（逐张图签/目录、转曲图 ≥3.2× 放大复核、系统图拓扑、箱系统图逐回路、平面布点、图例标注、线路敷设、接地保护、箱体安装、跨图纸五要素、疑似闭环、证据入意见）并逐张登记 14 列视觉台账；全面性八条 M01～M08 要求已收图目视覆盖 100%、9 专业全过、逐回路 100%、跨图纸全对照；双通道按 1.0.39 新口径（程序与视觉互相校验、一致成结论、冲突交人工裁决，视觉粗数不进台账）；`visual_coverage_audit.py` 输出覆盖度汇总与报告，G14 闸门 |
| **文字漏检差集** | 3c-5 补充校验（1.0.37）：图元文字全量（`query --text "." --regex --limit 0`）× 目视记录的图面可见文字，规范化差集输出「图元有_图面未见 / 疑似缺字 / 部分匹配 / 图面有_图元无」线索清单；只提示放大复核，不得直接判 PASS/FAIL；`text_vision_diff.py`，纯标准库 |
| **图纸注册与三源核对**（阶段 2，1.0.40）：逐图框登记唯一注册表（drawing_id/专业/图号/图名/文件名/来源文件/图框序号/坐标范围/版本日期/比例/设计阶段/图签字段/状态），核对「文件名↔图纸目录↔图签」；异常三态（确定异常/疑似异常/待人工，不新增六态枚举，疑似与待人工不得自动判 FAIL，不进正式意见单）；产出独立 Excel 四表（图纸注册表/目录核对表/图签核对表/异常清单）；`extract_titleblock.py` + `register_ledger.py`（`--self-test`、`bench`） |
| **解析渲染标准化与证据三分离**（阶段 3，1.0.41）：`normalize_cad.py` 只封装 `maiyulao-cad` 输出统一 `parsed.json`（实体/文字/块实例属性/图层/图框/坐标单位/未知实体/OLE/失败清单，源文件 sha256 只读校验），`completeness_report.py` 出解析完整性报告（顶层实体 vs entity_rows、顶层文字实体 vs 展开文字片段、块实例顶层 vs 展开、未知实体记录层 vs 顶层分列不得混数；天正/XREF/字体/单位/失败逐项）；`render_std.py` 整图/分图框/区域重叠 15% 渲染，参数固化（color、max-px 2200）并输出 `render_meta.json` + `tiles_index`（render_id/图号/bbox/像素/源哈希可回溯）；`evidence_split.py` 证据三分离（程序事实 EV-P / 视觉事实 EV-V / 规范判断 EV-J 分表 + 证据索引），证据编号贯穿台账与意见单/依据明细 |
| **九专业规则包补齐**（阶段 5，1.0.47）：文档层不重组目录，`references/专业规则包-00-总表与规则归属映射.md` + `专业规则包-01~09`（每专业 7 节，131 正推 Z + 143 反查 C + 26 强条索引唯一标识全保留，不涉及专业标 N/A 写理由不判通过），`scripts/build_profession_rulepacks.py --check` |
| **ATSE 壳架—额定电流匹配（1.0.57 / 1.0.58）**：`references/data/ATSE-壳架额定电流对照.csv`（使用者 2026-12-25 核定 7 档壳架与可选 Ie，产品选型参数口径非强条）+ `scripts/atse_selection_check.py` AT06：明确标壳架时 Ie 不在该壳架清单 → FAIL 进问题记录，仅壳架无 Ie → BLOCKED；**图未标壳架时型号单数字默认为额定电流 Ie**（使用者同日补充「图没标壳架，就默认为是整定电流」），Ie 在全表任一档内 → PASS 留痕对应壳架候选、不在全表 → FAIL；型号解析按「成对写法 → 显式 Ie/壳架 → b 后缀 → 单数字兜底」，`--params` 可补 `壳架_A`，记录与清单加 `ATSE壳架_A`；AT01~AT06 每箱 6 行，注入断言 19 组基线误报 0 |
| **MUSE 审查整改与新手入口（1.0.56）**：`references/新手入口-从DWG到出单.md`（依赖如实说明、最小命令序、产物对照、状态枚举映射）；修 ATSE 单相 Ic 键错误（不默认三相假 PASS）、AT02 Icm 峰值口径与 AT03 级别未知 BLOCKED、注入扩至 13 组；查表 `Ib` 未验算顶层 `status=PARTIAL`、4+1 芯 CLI、温度小数不静默截断、材质矛盾与管敷设枚举严格化；G5 零审查与 N/A≤50%、G11 留空绕行、G15/G16 空人工核查清单、G20 无主自签、G8「第X条」写法与已核依据白名单 `references/data/库外已核依据-白名单.csv`；所有 `--self-test` 只读；全套图签日期不一致降疑似并输出分布 |
| **ATSE 选型检查（1.0.55，1.0.56/1.0.57 修订见上）**：`references/配电箱深度审查/06-ATSE选型检查.md` + `scripts/atse_selection_check.py`（AT01~AT06；双电源箱先行筛查、PC 级 1.25×Ic 与短路耐受、CB 级消防/应急照明保护与配合、三处图纸一致性、识别与覆盖、壳架—额定电流匹配；GB 51348-2019 7.5.4 第 3/4/5 款与 7.6.1 第 2 款按本地规范库核实、1.25 系数经使用者核定；缺参 BLOCKED 写明缺什么，不估算、不以整定 In 或壳架号代替 Ie、不默认 PC/CB；19 组注入 + 基线误报 0） |
| **人工核定口径与金标评测**（1.0.53）：金标 case-02 14 行标 `需人工复核`、`benchmark_eval.py` 随结果输出「金标含需人工复核行」口径（GS01/GS03 依据按现有写法保留）；目录与图签不一致以图签为准、意见指向目录修正不判图签错；「需人工复核」仅留内部表格不进正式意见单，人工已确认实测数字可作判定依据 |
| **图签字段补全（阶段 2 注册表扩展，1.0.52）**：`extract_titleblock.py --instances` 从图签块属性/带标签/无标签模板抽完整字段并逐字段标来源（建设单位/工程名称/子项名称/图名/设计号 PR No/子项号 SU No/图号 DR No/版次 REV/设计阶段 DR ST/日期 DATE、六栏签字状态、注册执业章、版本记录表），人名只存本地注册表、核对表与对外回报脱敏；`register_ledger.py` 新增全套一致性、版次与版本记录表/目录比对、签字栏缺签待人工、日期合理性、阶段与内容匹配五项三态核对与 `版本记录表.csv`，不进正式意见单自动判 FAIL；3#电气.dwg 真图抽取率 9/10、四例注入异常全检出且基线误报 0（`titleblock_injection_test.py`） |
| **真实项目试运行适配（1.0.51）**：拼版/非标准图签层的 6 个通用适配脚本（`plan_sheets_text` 文字锚点重建图框、`catalog_titleblock_check` 目录双列核对、`extract_panel_circuits_grid` 列对齐系统图回路提取、`audit_circuits_grid` 19DX101-1 查表与管径校核、`plan_sheet_inventory` 未映射前平面清点、`init_ledger_from_scope` 范围受限台账），并修 `extract_titleblock` 图号锚定与 `register_ledger` `frames_csv`/`rec` 笔误；范围受限时 G5/闸门如实拦住、不出单，不报 benchmark 指标 |
| **阶段 7 成果三件与质量闸门**（1.0.50）：`references/成果三件与质量闸门.md` + `scripts/deliverable_gate.py`（`--emit-01` 从真实图框清单生成目录/图签核对表，目录页与图签字段标明确人工项；`--emit-model` 生成统一问题模型 6 字段索引；`--check` 执行 G15~G20：三件齐备、四段四列无专业标签、问题模型与台账一致、存疑/BLOCKED 不得转 PASS、覆盖五数同源、人工项清单；任一 ERROR 禁止出单，不掩盖 G0~G14 既有 G5 范围受限 ERROR）。金标 case-02 14 行逐行核清单 `benchmark/case-02-配电箱金标/14行逐行核清单.csv`（`benchmark_eval.py --emit-checklist`），按 1.0.53 核定口径标注「需人工复核」并随评测结果输出，不再以未锁定为由拒报 |
| **阶段 6 批次 3~5 平面固化与空规则包边界**（1.0.49）：供配电/消防配电 `专业平面固化-供配电与消防配电.md` + `plan_power_solidify.py`（295 顶层实例=76 确定+185 待确认+34 未识别，190 箱绑定 29/190，3 条强条 BLOCKED，火报双通道复核 25 条）；防雷接地 `专业平面固化-防雷接地.md` + `plan_grounding_solidify.py`（368 顶层实例含引下线 292，逐点复算 NN 仅筛查，3 条强条 BLOCKED）；弱电 `专业平面固化-弱电与未覆盖专业边界.md` + `plan_weak_solidify.py`（183 实例=163 待确认+20 未识别、77 组标注/108 次，3 条强条 BLOCKED）；人防/节能绿建/机电抗震规则包 Z=0 且无独立电气平面图 → 明确维持未覆盖 NOT_RUN，写明补规则前置条件 |
| **阶段 6 平面固化与跨专业对撞**（1.0.48）：122 待确认 + 40 未识别逐类处置清单 `plan_disposition.py`（核前全部计未覆盖）；批次 2 照明/应急/疏散指示固化 `专业平面固化-照明与应急疏散.md` + `plan_lighting_solidify.py`（1089 顶层实例=545 确定+439 待确认+105 未识别；7 类错漏检查清单；程序通道 G507 PASS 待双通道复核，G508/G509 BLOCKED，待使用者核数）；跨专业对撞 CD-01~CD-16 `跨专业关联与对撞表.md` + `cross_discipline_collision.py`（承接 X01~X12，不直接归责，缺资料 BLOCKED）；未固化专业仍标未覆盖，人防/节能/抗震正推 0 保持未覆盖 |
| **19DX101-1 查表与配电箱错漏/拓扑**（阶段 4 补表，1.0.46）：`references/data/19DX101-1/` 9 表 11 份 CSV 1110 行逐格转录（BV 6.1 / YJV·4·5·4+1 芯按三芯表 6-9 / **WDZ-BYJ 90℃ 穿管 表9.3-16（B1）** / 降低系数 6.27 / 需要系数 6.2 / 电机 7.2·7.3 / 外径 6-39·6.56 / 穿管 6.43·6.44）+ `meta.json`（表注/边界/粉色行/待确认项）；`lookup_19dx101.py` 查表与默认口径（35℃ / YJY 按 YJV / 多回路 0.72，标注管敷设或单回路出线按 1.0；4·5·4+1 芯按三芯表、矿物绝缘按 YJV 表查、WDZ-BYJ 3/4/5 芯→每管二/三/四线均留痕；`Ib≤In≤Iz` 逐步留痕；单芯/2 芯/3+1、表外、缺表一律 BLOCKED）；`validate_19dx101_tables.py` 完整性+单调性校验（11 组，原表 3 格非单调已回看截图单列）；`recalc_circuits_19dx101.py` 真实回路逐条复核（项目A 117 条能查表 90 条=76.9%，新判 PASS 59+人工复核通过 2=61 / 新判 FAIL 0；矿物绝缘按 YJV 表查）；`panel_topology.py` 上下级拓扑（断链/双上级/重复编号/环）；`lookup_conduit.py` + `references/data/保护管选择-使用者整理版.csv`（78 行，使用者整理版最小管径校核，放大一级不判错）；金标 `benchmark/case-02-配电箱金标/`（14 行按 1.0.53 核定口径标「需人工复核」并随结果输出口径，不自动拒报；样本仅 14 行单项目，对外报数字须带口径与样本量）；人工复核留痕 `references/data/19DX101-1/人工复核记录.csv` |
| 平面图审查 | 强条证据类型（文字/平面图元/计算/混合）逐条标注 641+26；DWG 先做图纸数字化 5 步（图框逐框拆→图例说明→几何指纹映射→设备清单→计数口径对账）；设备身份=图例符号+标注字母双重匹配（属性A不作身份依据），识别等级四级拆分计数；**双通道校验（1.0.39 新口径）**——程序与视觉互相校验，一致可成结论（`来源通道`=双通道一致），冲突一律交人工裁决（`冲突待裁决`，裁决前不得 PASS/FAIL），每条结论标来源通道（G12 拦截），视觉疑似清单→比对→回填台账；平面类结论必须挂图号+坐标（G11），平面类五数单列、未覆盖>0 写「平面范围受限」；第三通道模板匹配 `plan_template_match.py`（实测判定失败，仅辅助）；火报平面已固化并按双通道口径复核；照明/应急/疏散指示、供配电/消防配电、防雷接地、弱电平面已固化程序通道与判定规则（识别率与 BLOCKED 如实单列，待使用者核数与视觉双通道复核）；人防/节能绿建/机电抗震规则包正推 0 且无独立电气平面图 → 明确维持未覆盖 NOT_RUN |
| 图内自洽性 | 同一参数在设计说明、系统图、平面、图例、计算书之间是否打架；计算书明细与合计是否自洽 |
| 转曲 PDF 读图 | CAD 出图常把文字转成曲线（无文字层），内置诊断 + 低倍整页 / 高倍局部渲染脚本 |
| 意见与出单 | ≤90 字一句话意见，按性质四段归类，四列表意见单一键转 A3 横向可填写 `.xlsx` |
| 版本纪律 | 236 条规范主库 + 旧规范禁用清单，防止拿已废止规范或旧强条出意见 |

**图纸输入以 DWG/DXF 为主**：本机已装 `maiyulao-cad`（纯 Rust）时，经 `inspect/query/measure/render/audit/diff/annotate` 原生解析；PDF 作兜底（转曲无文字层走渲染）。配置与流程见 `references/图元级核查接口说明.md`。

**它不能做什么**：不凭空判断图上有没有某设备；不内置 OCR；不含整本规范正文（仅自带强制性工程建设规范条文级摘录索引），也不会凭印象编造条文号；不替代法定施工图审查机构和注册执业人员签字。所有结论必须由有资格的审查人员复核后使用。

---

## 安装（三种方式，任选一种）

### 方式 A · 下载 ZIP（最简单，推荐给不熟悉命令行的使用者）

1. 在本仓库页面点绿色 **Code** → **Download ZIP**。
2. 解压，得到 `electrical-plan-review-main` 文件夹，把它**改名**为 `electrical-plan-review`。
3. 打开本机的技能目录：
   - Windows：`C:\Users\你的用户名\.workbuddy\skills\`
   - macOS / Linux：`~/.workbuddy/skills/`
   
   把整个 `electrical-plan-review` 文件夹**复制**进去，最终路径应是
   `.../skills/electrical-plan-review/SKILL.md`。
4. 重启 WorkBuddy（或在技能面板刷新），对话里直接说「帮我审这份电气图」即可触发。

> 想装到 D 盘、C 盘只留一个快捷方式？Windows 可用「以管理员身份打开终端」执行一次：
> `mklink /J "C:\Users\你的用户名\.workbuddy\skills\electrical-plan-review" "D:\你的目录\electrical-plan-review"`
> 实体放 D 盘，WorkBuddy 仍从 C 盘技能目录读到它。

### 方式 B · git clone

```bash
git clone https://github.com/venilanet/electrical-plan-review.git ~/.workbuddy/skills/electrical-plan-review
```

Windows 把 `~/.workbuddy/skills/...` 换成 `C:\Users\你的用户名\.workbuddy\skills\electrical-plan-review`。

### 方式 C · 只看资料，不装技能

直接浏览 `references/` 里的 Markdown，或把 `scripts/` 里的脚本单独拿去用。

---

## Python 依赖（用到脚本时才需要）

只装依赖，不改任何系统设置：

```bash
pip install -r requirements.txt
```

包含 `PyMuPDF`（转曲 PDF 渲染）、`openpyxl`（出 Excel）、`beautifulsoup4` / `lxml` / `olefile`（读取自备 `.doc` 意见单）。装完自检：

```bash
python scripts/verify_install.py
```

自检会检查目录结构、脚本语法、依赖可用性，并扫描包内是否残留本机绝对路径或敏感信息。

规则一致性自检（**纯标准库，无需装依赖**）：

```bash
python scripts/consistency_check.py              # 全量：归类口径 / 规范双状态 / 证据定位 / 未覆盖规则 / 适用时点闸门
python scripts/consistency_check.py --dates      # 只看 3 个出图时点的适用性判定
python scripts/consistency_check.py --self-test  # 负例自测：注入缺陷验证检查器确实会报错
```

维护或改动 `references/`、意见单模板、示例后建议跑一次；有错误时退出码为 1，并给出文件位置与修复建议。

---

## 快速上手

装好后，在 WorkBuddy 里这样说：

- 「帮我审这份电气图：`D:\图纸\某项目\强电`」
- 「按强条逐条核查这套图纸，出逐条核查表」
- 「先明确这个项目该审哪些规范，再给覆盖矩阵」
- 「核一下开关和电缆电线匹不匹配，敷设方式有没有问题」
- 「按常见问题反查一遍，注意别引旧规范」
- 「意见太啰嗦了，压到一句话」
- 「把这份意见单导成 Excel」

技能会先判项目类型、铺开审查范围，再出意见；意见单默认落在工作目录，Excel 由脚本生成。

### 审查执行台账与质量闸门（1.0.13 起）

为防止「报告看着完整、实际没逐项检查」，每次审查须建立 `审查执行台账.csv`（模板见 `assets/`）：
每条检查项有唯一 ID、六态状态（PASS/FAIL/BLOCKED/UNREADABLE/N/A/NOT_RUN）和四项图纸证据；
**NOT_RUN 不得自动变成 PASS**，专业覆盖表由台账自动生成、不得手写。

```bash
# 检查某个真实项目的台账/证据/覆盖/意见是否可靠（含 T5 疑似截断条文禁引闸门）
python scripts/project_audit.py --project ./某工程成果目录 --emit-coverage
# 检查规则库自身是否一致（数据数量、枚举、示例证据）
python scripts/consistency_check.py
```

`project_audit.py` 扫的是**真实项目成果**；`consistency_check.py` 只查**仓库规则库自身**，二者不可互相替代。

### 手动用脚本出 Excel

```bash
python scripts/build_opinion_xlsx.py examples/示例-审查意见单.md 我的意见单.xlsx --force
```

### 手动渲染无文字层图纸

```bash
python scripts/render_vector_pdf.py 图纸.pdf --diagnose
python scripts/render_vector_pdf.py 图纸.pdf --all --scale 0.8 --gray
python scripts/render_vector_pdf.py 图纸.pdf --page 1 --clip 0.03,0.03,0.31,0.34 --scale 4.0
```

`examples/` 里有一套**完全虚构**的示例（意见单 + 依据明细），可以用来试跑出单链路，不含任何真实工程信息。

---

## 默认输出长什么样

四段四列表，标题在表格外，回复列与落实列留空：

```
电气专业审查意见单

| 序号 | 审查意见 (审查人填写) | 回复意见 (设计人填写) | 修改落实情况 (审查人填写) |
| --- | --- | --- | --- |
| 一 | 违反建设工程强制性条文 | | |
| 1 | 无 | | |
| 二 | 违反法律法规 | | |
| 1 | 图号：DQ-XT-02　…不满足 GB 50054-2011 x.x.x，请调整 | | |
| 三 | 设计深度不足 | | |
| 1 | 图号：DS-01　未见防雷计算书，请补充 | | |
| 四 | 其他方面 | | |
| 1 | 无 | | |
```

四段各自从 1 编号；**违反强条进一、违反一般性规范进二、设计深度不足进三、其余进四**，不再默认全堆第四段。详见 `references/意见归类.md`。

---

## 目录结构

```
electrical-plan-review/
├── SKILL.md                      技能总控入口（项目初始化/类型识别/模块调度/统一工作流/闸门/成果要求）
├── README.md                     本文件
├── modules/                      模块索引（逻辑分离，文件仍在原位）
│   ├── README.md                 14 份模块说明索引与现有文件归属
│   ├── drawing-register/ electrical-specialty/ panel-deep-audit/ drawing-coordination/
│   ├── shared/                   cad-parser / drawing-registry / project-data / render-engine /
│   │                             calculation-engine / standards-engine / evidence-engine / report-engine
│   └── tests/
├── LICENSE                       MIT
├── CHANGELOG.md
├── requirements.txt
├── assets/                       意见单模板（默认四列四段 + 可选三段式 + 空白表）
├── references/                   审查方法与索引（全部自带，无需外部资料）
│   ├── 00-导航.md                按任务加载顺序
│   ├── 规范库.md / 强条索引.md / 项目类型映射.md
│   ├── 审查要点-细化.md（131 项）/ 常见问题审查清单.md（143 项）
│   ├── 意见归类.md / 意见措辞.md / 意见单规范.md
│   ├── 旧规范禁用清单.md / 条文回链.md / 载流量核查.md / 强条清单接入.md
│   └── data/                     规范主库 CSV + 641 条分级条文库 + 示例数据表 + 自备清单模板
├── scripts/                      render_vector_pdf / build_opinion_xlsx / ingest_opinions / verify_install / consistency_check / search_local_spec(本地库检索) / build_scope / build_funnel / build_coverage_summary / build_checklist_sheets / build_review_checklist / project_audit / benchmark_eval / visual_coverage_audit / text_vision_diff(文字漏检差集) / extract_titleblock / register_ledger(图纸注册与三源核对) / normalize_cad / completeness_report(解析标准化与完整性) / render_std(渲染标准化) / evidence_split(证据三分离) / lookup_19dx101 / validate_19dx101_tables(19DX101-1 查表与表校验) / recalc_circuits_19dx101(真实回路复核) / panel_topology(上下级拓扑)
├── examples/                     合成示例（虚构项目）
└── docs/                         架构重构任务书（唯一执行依据）+ 架构改造实施方案（现状盘点/阶段0回报/分阶段计划）
```

### 架构改造路线图（长期）

本仓库正从「规范 + 清单 + 提示词」的 Skill，按双漏斗＋三引擎＋四层审查＋一本账＋一个评测体系逐步升级为电气智能审图系统。当前处于**阶段 7 成果闸门与金标口径落地、ATSE 选型检查完成待验收**状态（阶段 1～4 已验收；阶段 5 九专业规则包、阶段 6 五专业平面固化与跨专业对撞、阶段 7 成果三件与 G15~G20 闸门已落地；阶段 2 图签字段补全与 ATSE 选型检查见 1.0.52/1.0.55）；

- 任务书与实施方案见 `docs/`；阶段 0 的止血闸门与评测基线已落地（详见 CHANGELOG 1.0.17~1.0.21）。
- 三处硬缺口待后续阶段：本地 165 本规范库原文检索接口（阶段 2，全文留用户本地、不进仓库）、DWG 原生解析（阶段 1/5，解析库选型须用户确认）、确定性规则引擎结构化（阶段 4）。
- **能力边界如实声明**：现阶段不宣称「不漏项 / 全面审查完成」；出单说明须报覆盖率与 BLOCKED/NOT_RUN 数，NOT_RUN>0 时结论写「范围受限」。

---

## 可选增强（不装也能用）

| 你想加的东西 | 放哪里 | 技能会怎样 |
| --- | --- | --- |
| 自己的强条汇编 CSV | `references/data/强条清单.csv` | 强条优先审查时一并逐条核查；见 `references/强条清单接入.md` |
| 载流量 / 开关导线原表 | `references/data/` 覆盖示例表 | 回路试算改用原表，结论仍须标「须核原表」 |
| 本地规范正文阅读器（165 本） | 自备，路径配 `--index` 或 `EPR_SPEC_INDEX` | `python scripts/search_local_spec.py --index <库>/reader/search-index.js --code GB50054-2011 --clause 6.3.3` 精确取条文；详见 `references/本地规范库接入.md`。全文不进仓库，文本有 OCR 失真须人工核原书 |
| DWG/DXF 原生解析 | 本机 `maiyulao-cad`（纯 Rust，已安装） | `maiyulao-cad doctor --json` 自检；7 verb 覆盖 inspect/query/measure/render/audit/diff/annotate；详见 `references/图元级核查接口说明.md` |
| 历史 `.doc` 意见单 | 自备目录 | 用 `scripts/ingest_opinions.py --src ... --dst ...` 批量结构化，**原文件只读** |

---

## 免责声明（重要）

1. 本技能是**辅助工具**，输出为 AI 辅助生成内容，不构成施工图审查结论，不能替代具备相应资格的审查机构与注册执业人员的判断、校审和签章。正式发出前必须逐条人工复核，并按所在地规定添加 AI 生成内容标识（出单脚本默认写入标识，可用 `--no-aigc` 关闭）。
2. 包内**不含整本国家标准、行业标准正文**；`references/data/强条条文库.csv` 只收公开标准条文的条文级摘录，属检索索引、非精校原文。641 条按来源分级（A 通规／B 配套国标／C 全国行业标准／D 属地强制性标准／E 出处待回填／F 已废止），分级**只标来源层级，不预判某条是否强条**；所有条文号、数值、表格须以现行有效版本的原书或住建部公告核对；`references/data/规范主库.csv` 中标注「待核原书」的条目既不表示现行、也不表示作废。
3. 示例数据表、检查清单、意见句式均为方法性归纳或演示数据，不得直接作为设计或审查依据。
4. 适用规范版本按项目**出图 / 取得规划许可时点**确定，不得用后实施的新规回改历史成果。
5. 使用者应自行确认项目所在地的地方规定；仓库不对任何依据本工具作出的工程决策承担责任。
6. **引用口径（使用者授权）**：库内 T1/T2/T4/T5 及待核原书/条文号待核/规范状态「待核实」均按已核可引用，由使用者对每条意见逐条人工核查兜底；数据字段保留原始事实状态不篡改。仅 T6/F 已废止条文、编造条号、库外规范号、无条文号仍由闸门拦截。本技能不宣称任何条文"已核原书"，正式发出前须逐条核对现行有效版本。

---

## 许可证与反馈

代码与文档采用 [MIT](LICENSE)。国家标准编号、规范名称属事实性引用，仓库只收强制性工程建设规范的条文级摘录（住建部公告已公开内容），不收录整本规范正文或推荐性标准文本；条文以官方全文为准。

发现问题、缺规范、想补项目类型专项清单，欢迎提 Issue 或 PR。提交前请确认不含真实工程名称、人名、联系方式与任何私有资料。
