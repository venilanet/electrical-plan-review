# 新手入口：从一张 DWG 到出单（一页纸）

> 面向第一次用本技能的审图人员。按 1.0.56 实跑命令整理；**规则层很硬，但入口必须一步步领进去**。
> 所有命令在技能根目录执行；`<工程目录>` 为本次项目成果目录，不存在时先建。

## 0. 环境与依赖（如实说明，不是零依赖）

```bash
python scripts/verify_install.py                  # 仓库完整性 + 依赖 + 脚本可运行自检（应全 PASS）
maiyulao-cad doctor --json                        # DWG 原生解析器自检；缺则按 maiyulao-cad 技能安装并加入 PATH
python -m pip install numpy Pillow openpyxl       # 仅部分脚本需要；缺时对应脚本会提示
```

- `maiyulao-cad` 不在本仓库内：DWG/DXF 原生解析依赖它；未安装时只能走 PDF/视觉兜底，**必须在出单说明声明「范围受限」**。
- 条文原书核查走使用者本地规范库，不随仓库分发；本仓库只带规则、表库与脚本。
- 复核仓库自洽（只证规则库本身，不证审图质量）：`python scripts/consistency_check.py`。

## 1. 最小命令序（按阶段跑，缺件不往下跳）

```bash
# ① 建工程范围：按项目标签生成 适用检查项清单.csv（641 强条 + 26 强条索引全量进清单）
python scripts/build_scope.py --tags "住宅,消防" --out <工程目录>

# ② DWG 解析标准化 → parsed.json + 完整性报告
python scripts/normalize_cad.py build --file <图纸.dwg> --out <工程目录>/parsed
python scripts/completeness_report.py --dir <工程目录>/parsed --out <工程目录>/parsed

# ③ 图纸注册与图签字段（--frames 用真实图框清单，不编造目录/图签一致）
python scripts/extract_titleblock.py --help
python scripts/register_ledger.py --help
python scripts/deliverable_gate.py --emit-01 --frames <图框清单.csv> --project <工程目录>

# ④ 台账初始化（范围受限项目）→ 逐条实审、逐行填 状态/证据类型/来源通道/识别等级/坐标
python scripts/init_ledger_from_scope.py --scope <工程目录>/适用检查项清单.csv --out <工程目录>/审查执行台账.csv

# ⑤ 系统图回路与配电箱深度审查（有系统图时）
python scripts/extract_panel_circuits_grid.py --help
python scripts/check_panel_circuits.py --help
python scripts/panel_deep_audit.py --help
python scripts/atse_selection_check.py --self-test   # ATSE 选型检查（双电源箱）

# ⑥ 查表与管径（有回路参数时）
python scripts/lookup_19dx101.py --self-test
python scripts/lookup_conduit.py --self-test

# ⑦ 出单前闸门：任一退出码非 0 禁止交付
python scripts/project_audit.py --project <工程目录> --full --emit-coverage
python scripts/deliverable_gate.py --emit-model --project <工程目录>
python scripts/deliverable_gate.py --check --project <工程目录>
```

> 每个脚本的精确参数用 `python scripts/<脚本名>.py --help` 查；`--self-test` 均为只读校验，不改写仓库文件。

## 2. 产物对照（三套命名别混）

| 口径 | 文件 | 用途 / 闸门 |
| --- | --- | --- |
| 范围与台账 | `适用检查项清单.csv`、`审查执行台账.csv`、`依据明细.md`、`人工核查清单.json`、`出单覆盖汇总.json` | G5（逐条提审闭环、零审查不得出单、N/A≤50%）、G8（依据资格） |
| 成果三件 | 01 `目录核对表.csv` + `图签核对表.csv`；02 `审查意见单.md` + `.xlsx` + `人工核查清单.json`；03 台账 + `出单覆盖汇总.json` + `双通道冲突清单.csv` | G15~G20；统一问题模型 6 字段索引 `统一问题模型-索引.csv`（G17） |
| 九件与追件 | 九件见 `SKILL.md` 第五节；系统图/平面图/冲突/视觉各自的追件见 G9~G14 | 有该类图纸才追，缺件静默不算通过 |

## 3. 状态与来源通道（双套枚举映射）

- **六态**：`PASS` / `FAIL` / `BLOCKED` / `UNREADABLE` / `N/A` / `NOT_RUN`。`BLOCKED`、`UNREADABLE` 写明「缺什么」；`N/A` 写明「不适用理由」；`PASS/FAIL` 不得带「存疑/待核」。
- **来源通道**：`程序` / `视觉` / `双通道一致` / `冲突待裁决` / `人工裁决`。`视觉`、`冲突待裁决` 不得判 PASS/FAIL；冲突一律 `BLOCKED` 待人工裁决，裁决后改 `人工裁决`。
- **平面图元**：PASS/FAIL 必须带 `图号` + `坐标` + 非空 `证据类型` + 非空 `识别等级`（指纹确定/模板确定才可确定性结论；待确认须在判定说明写「待确认」）。留空不得绕 G11。
- **异常三态**（图签核对专用，不映射成自动 FAIL）：`确定异常` / `疑似异常` / `待人工`；全套日期不同按「疑似异常」并输出分布，不进正式意见单。

## 4. 常见坑

1. `consistency_check` 全绿只证明仓库规则自洽，**不证明审图质量**；要看真实项目 `project_audit.py` 与 `deliverable_gate.py`。
2. 全表 `N/A` 或 `BLOCKED` 会触发 G5「零审查不得出单」；覆盖五数由脚本同源重算，别手填。
3. 载流量缺 `Ib` 时 `status=PARTIAL`（仅 `In≤Iz`，`Ib≤In` 未验算），不得当完整通过；`PARTIAL` 原因码单列。
4. 平面识别确定率有限（照明确定 545/1089、供配电 76/295、弱电确定 0/183），BLOCKED 量大属预期，须提前说明。
