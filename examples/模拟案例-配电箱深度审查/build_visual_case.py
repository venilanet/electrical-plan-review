# -*- coding: utf-8 -*-
"""3c-5 全范围视觉审查与全面性覆盖：虚构工程模拟案例（可复现）。

运行：python examples/模拟案例-配电箱深度审查/build_visual_case.py
先跑 build_case.py 生成 3c-4 案例，再跑本脚本生成逐张视觉台账与视觉疑似清单，
最后调用 visual_coverage_audit.py 与 project_audit.py 验证 G14 闸门。
"""
from __future__ import annotations

import csv
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]

LEDGER_COLS = ["图号", "图名", "专业", "图纸类型", "视觉通道", "目视状态", "渲染方式",
               "放大倍率", "视觉发现数", "已入视觉疑似清单", "视觉证据位置", "复核状态",
               "覆盖判定", "备注"]
SUS_COLS = ["图号", "区块", "位置描述", "疑似类型", "依据图例项", "视觉粗数", "复核方式",
            "复核结果", "误报归因", "复核说明", "关联检查项ID"]


def write_csv(path: Path, cols: list[str], rows: list[list[str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        w = csv.writer(fp)
        w.writerow(cols)
        w.writerows(rows)


def main() -> int:
    # 虚构 3 张已收图纸，全部目视；2 处视觉发现逐条登记疑似清单并复核成立
    ledger = [
        ["DQ-X-01", "低压配电系统图", "供配电", "系统图", "全页+高倍局部", "已目视",
         "render_vector_pdf.py clip", "3.5x", "1", "是",
         "DQ-X-01 图框14 (x=312,y=488) clips/DQ-X-01-14.png", "已复核", "已覆盖",
         "上下级供电关系与进线整定目视核对；整定 400A 放大复核"],
        ["DQ-X-02", "照明配电箱系统图", "照明", "箱系统图", "全页+高倍局部", "已目视",
         "render_vector_pdf.py clip", "3.5x", "1", "是",
         "DQ-X-02 图框21 (x=205,y=640) clips/DQ-X-02-21.png", "已复核", "已覆盖",
         "PE/N 根数与开关极数目视核对，与逐回路清单逐行对照"],
        ["DQ-P-01", "一层动力平面图", "供配电", "平面图", "分幅渲染", "已目视",
         "maiyulao-cad render --bbox color", "2.2x", "0", "不适用",
         "DQ-P-01 区块01-04 clips/DQ-P-01-01.png", "不适用", "已覆盖",
         "图例校准与分幅目视完成；无可疑发现，数量结论以图元数据为准"],
    ]
    suspicious = [
        ["DQ-X-01", "X-01-14", "AP1 进线开关符号与整定标注放大后确认不一致", "标注与符号不一致",
         "图例A01 断路器", "1", "回原图放大+逐回路清单核对", "成立", "",
         "与 3c-4 问题记录 C05 对应，已回填计算明细", "PD-0003"],
        ["DQ-X-02", "X-02-21", "AL1/3 回路 PE 线标注截面偏小", "保护导体配置疑似不足",
         "图例B02 PE 导体", "1", "回原图放大+计算明细复核", "成立", "",
         "与 3c-4 问题记录 C07 对应，已复核", "PD-0004"],
    ]
    write_csv(HERE / "全范围视觉审查台账.csv", LEDGER_COLS, ledger)
    write_csv(HERE / "视觉疑似清单.csv", SUS_COLS, suspicious)

    cmd = [sys.executable, str(ROOT / "scripts/visual_coverage_audit.py"),
           "--ledger", str(HERE / "全范围视觉审查台账.csv"),
           "--suspicious", str(HERE / "视觉疑似清单.csv"),
           "--circuits", str(HERE / "配电系统图-电箱回路清单.csv"),
           "--calcs", str(HERE / "配电箱深度审查-计算明细.csv"),
           "--out-dir", str(HERE)]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    print(r.stdout.strip())
    if r.returncode:
        print(r.stderr.strip())
        return r.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
