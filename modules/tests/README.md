# modules/tests · 自检、回归与评测

## 职责
仓库级自检与回归：安装完整性、规则库自身一致性、项目级质量闸门自测、规范覆盖、基准评测、真实 DWG 回归夹具。**静态检查 PASS 不算完成**：最终验收须真图实测＋使用者核数。

## 输入
仓库（SKILL/references/scripts/assets）、`examples/` 夹具、真实 DWG/PDF（沧江幸福里、盛世莲花等，脱敏后）、答案集（待阶段 7 建金标）

## 输出
- `verify_install.py` 退出码（18 项静态+冒烟）
- `consistency_check.py` 退出码（A~Q 组一致性，含 `--self-test` 负例注入）
- `project_audit.py --self-test`（G0~G14 正负例）
- `benchmark_eval.py`（整体/分项指标，真实金标前不得对外报召回率/误报率）
- CI 结果（`.github/workflows/ci.yml`）

## 依赖
全部模块（只通过 CLI 与落盘产物检查，不 import 私有内部逻辑，`check_sources` 例外导入 build_scope 解析函数）

## 调用条件
- 每次提交/CI 必跑：compileall、verify_install、consistency_check、sync_spec_stats、project_audit --self-test、check_spec_coverage、build_scope/funnel/coverage 冒烟、build_review_checklist/build_opinion_xlsx 冒烟、benchmark、spec_matrix 重建、原文增补重建 diff
- 修改规则/SKILL/参考文档后必须重跑 consistency_check

## 禁止事项
- 不得为通过检查而删断言/造 PASS；闸门 ERROR 如实保留
- 不得在真实金标建立前对外发布召回率/误报率
- 不得把静态 PASS 当作真实图纸审图完成
- 不在测试里写死真实项目敏感信息（脱敏后使用）

## 完成判定
- 全量回归退出码 0，且 GitHub Actions 对应 HEAD 为绿
- 一致性检查覆盖 SKILL/参考文档关键规则（含 1.0.39 模块索引、131 项、双通道新口径断言）
- 负例自测确认检查器能报错（不是永远 PASS）

## 现有文件归属
- `scripts/verify_install.py`、`consistency_check.py`、`benchmark_eval.py`、`baseline_probe.py`
- `examples/`（合成示例与模拟案例）
- `.github/workflows/ci.yml`
- 阶段 7 新增：真实 DWG benchmark（缺陷注入＋人工金标）与回归脚本
