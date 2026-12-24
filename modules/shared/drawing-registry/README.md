# shared/drawing-registry · 图纸注册表数据模型

## 职责
定义并读写**跨模块唯一的图纸清单**（drawing_id、专业、图号、图名、文件名、来源文件、图框序号、坐标范围、版本日期、比例、阶段、图签字段、状态）。其他模块只读注册表，不各自维护图纸清单。

## 输入
drawing-register 模块产出的注册表记录

## 输出
- 图纸注册表 JSON / CSV（schema 固定版本）
- 供 other modules 查询的只读视图

## 依赖
project-data（项目目录与标签、问题模型共用口径）

## 调用条件
- 第 1 步图纸注册完成后写入；后续所有模块以它为图纸身份唯一来源
- 注册表缺失时下游模块不得自行从文件名猜图号

## 禁止事项
- 不得在别的模块私建另一份图纸清单
- 不得覆盖历史版本记录；版本变更追加并标注有效版本
- 不得把疑似套图/重复归档直接标为正式图纸（只作异常线索）

## 完成判定
- 注册表 schema 校验通过，drawing_id 唯一
- 下游模块引用的图号均可在注册表中找到；未找到报 BLOCKED
- （阶段 2 已落地）`scripts/register_ledger.py` 写 `图纸注册表.csv/.json`，四表 xlsx 回读校验一致

## 现有文件归属
- 阶段 1 新建（无现成脚本；schema 与读写库在阶段 2 由 drawing-register 调用落地）
- 字段口径见 `modules/drawing-register/README.md`、`modules/README.md`
