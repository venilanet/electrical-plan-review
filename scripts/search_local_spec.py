#!/usr/bin/env python3
"""本地规范库检索接口（只读取用户本地库，不复制正文进仓库）。

使用者本地库是网页阅读器结构：reader/search-index.js 一个 JSON 数组，
每条含 s(slug)/n(规范号)/nm(书名)/ch(章)/c(条款号)/x(条文原文)/p(专业分类)。
另有 reader/books/<slug>/data.js 逐本明细（含 ql 质量标记、条文说明 explanation）。

硬约束：
- 165 本全文不进本仓库（版权/体积/双份漂移）；本脚本只读、只回传命中片段。
- 路径不写死：从 --index 参数或环境变量 EPR_SPEC_INDEX 读取，默认给出示例路径提示。
- 检索结果保留条号、规范号、书名与质量标记，供人工逐条核查（不宣称已核原书）。

用法：
  python scripts/search_local_spec.py --index "<本地库>/reader/search-index.js" --code GB50054-2011 --clause 6.3.3
  python scripts/search_local_spec.py --index "<本地库>/reader/search-index.js" --code GB50054 --list
  python scripts/search_local_spec.py --index "<本地库>/reader/search-index.js" --kw "剩余电流" --limit 20
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path


def load_index(path: Path) -> list[dict]:
    if not path.is_file():
        raise SystemExit(f"索引文件不存在：{path}\n用 --index 指定本地库 reader/search-index.js，或设环境变量 EPR_SPEC_INDEX。")
    raw = path.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"window\.SEARCH_INDEX\s*=\s*(\[.*\])\s*;?\s*$", raw, re.S)
    if not m:
        raise SystemExit(f"无法从 {path} 解析 SEARCH_INDEX（格式已变化？）。")
    try:
        data = json.loads(m.group(1))
    except json.JSONDecodeError as e:
        raise SystemExit(f"SEARCH_INDEX JSON 解析失败：{e}")
    if not isinstance(data, list):
        raise SystemExit("SEARCH_INDEX 不是数组。")
    return data


def norm_code(s: str) -> str:
    return re.sub(r"[\s]", "", (s or "")).upper()


def match_code(row_code: str, query: str) -> bool:
    a, b = norm_code(row_code), norm_code(query)
    if not a or not b:
        return False
    # 支持 GB50054 / GB50054-2011 / GB/T 等前缀匹配
    return a == b or a.startswith(b) or b.startswith(a)


def main() -> int:
    ap = argparse.ArgumentParser(description="本地规范库检索（只读，不入库全文）")
    ap.add_argument("--index", default=os.environ.get("EPR_SPEC_INDEX", ""),
                    help="search-index.js 路径；或环境变量 EPR_SPEC_INDEX")
    ap.add_argument("--code", help="规范号，如 GB50054-2011 或 GB50054")
    ap.add_argument("--clause", help="条款号，如 6.3.3（需配合 --code）")
    ap.add_argument("--kw", help="关键词，在条文原文 x 中检索")
    ap.add_argument("--list", action="store_true", help="列出匹配规范号的所有条款号")
    ap.add_argument("--limit", type=int, default=20, help="关键词检索返回上限，默认 20")
    args = ap.parse_args()

    if not args.index:
        ap.error("请用 --index 或 EPR_SPEC_INDEX 指定本地库 search-index.js 路径。")
    if not (args.code or args.kw):
        ap.error("至少给 --code 或 --kw 之一。")

    data = load_index(Path(args.index))
    out: list[dict] = []

    if args.code:
        hits = [d for d in data if match_code(d.get("n", ""), args.code)]
        if args.list:
            pairs = sorted({(d.get("n", ""), d.get("c", "")) for d in hits if d.get("c", "")})
            out = [{"规范号": n, "条款号": c} for n, c in pairs]
        else:
            for d in hits:
                if args.clause and norm_code(d.get("c", "")) != norm_code(args.clause):
                    continue
                out.append({
                    "规范号": d.get("n", ""),
                    "书名": d.get("nm", ""),
                    "章": d.get("ch", ""),
                    "条款号": d.get("c", ""),
                    "原文": d.get("x", ""),
                    "专业": d.get("p", []),
                    "质量标记": "待核" if d.get("x", "").strip() == "" else "库内文本(须人工核原书)",
                })
    elif args.kw:
        pat = re.compile(re.escape(args.kw))
        for d in data:
            if pat.search(d.get("x", "") or ""):
                out.append({
                    "规范号": d.get("n", ""),
                    "书名": d.get("nm", ""),
                    "条款号": d.get("c", ""),
                    "原文": d.get("x", ""),
                })
                if len(out) >= args.limit:
                    break

    print(json.dumps({
        "索引条目数": len(data),
        "返回条数": len(out),
        "声明": "结果来自使用者本地库，仅供检索线索；引用前须人工核对现行有效版本原书。",
        "结果": out,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
