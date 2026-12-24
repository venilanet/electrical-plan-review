# shared/standards-engine · 规范与强条引擎

## 职责
管理规范主库、641 条强条条文库、原文增补表、26 项强条索引、证据类型与引用资格；生成**适用检查项清单**（641+26 全量逐一提审，另含 131 正推、143 反查、补充资料等来源）；维护规范体系对照、旧规范禁用、学时点闸门与人工核查依据。

## 输入
- `references/data/`：规范主库（236 条）、强条条文库（641）、强条条文库-原文增补（T2/T4/T5/T6）、强条索引26项-证据类型、网盘原文 7 份、答疑/校审/地方资料 CSV
- 项目标签（`build_scope.py --tags`）

## 输出
- `适用检查项清单.csv`（含 `证据类型` 列；来源行数断言 fail-closed）
- `规范漏斗对账.md`、`检查项-规范映射.csv`（build_funnel / build_spec_matrix）
- 引用资格判定（T1/T2/T4/T5 引用、T6 与编造/无条号/库外拦截）
- 证据类型分布（`证据类型分布.json`，脚本生成不手写）

## 依赖
无（纯标准库与 CSV/MD 数据）；被 electrical-specialty / panel-deep-audit / report-engine 调用

## 调用条件
- 第 2 步必做：按项目类型三问→L0~L4 分层→生成适用清单
- 修改任何数据表后须运行 `tag_evidence_type --check`、`check_spec_coverage`、`build_fulltext_augment`（重建无漂移）

## 禁止事项
- 不得按分级整组剔增强条；不得删除来源行（fail-closed）
- 不得手写计数/分布；不得把「规范现行」当「条文已核」
- 不得编造条文号、条文原文、表格数值；不得把旧规范号作为判定依据
- 不得改动已核实原文为 0 条的事实（本包不含整本规范正文）

## 完成判定
- 适用清单来源行数断言通过（强条索引 26 / 条文库 641 / 反查 143 / 正推 131）
- 641+26 证据类型全量标注且分布与库一致；T 级统计互斥对上（T2=447/T5=50/T4=131/T6=13）
- `check_spec_coverage` 通过；规范体系对照表可重建

## 现有文件归属
- `scripts/build_scope.py`、`build_funnel.py`、`build_spec_matrix.py`、`check_spec_coverage.py`、`tag_evidence_type.py`、`build_fulltext_augment.py`、`sync_spec_stats.py`、`search_local_spec.py`
- `references/强条索引.md`、`强条清单接入.md`、`规范库.md`、`规范体系对照表.md`、`旧规范禁用清单.md`、`地方审查资料接入.md`、`校审提纲接入.md`、`规范组答疑与广东电缆防火规程.md`、`本地规范库接入.md`、`条文回链.md`、`审查防漏与流程优化.md`、`项目类型映射.md`
- `references/data/*`（规范/强条/原文/答疑/校审/地方资料及 README）
