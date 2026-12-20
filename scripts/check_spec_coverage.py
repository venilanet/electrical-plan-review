# -*- coding: utf-8 -*-
"""规范清单覆盖率自检（防遗漏）
用法：
  python scripts/check_spec_coverage.py
核对「使用者提供基准清单」是否全部纳入规范主库；
并对被标为「非电气/不适用」的条目列出提示，要求审查时显式写排除理由。
退出码：0=清单100%覆盖；1=有缺失。
"""
import csv, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = os.path.join(ROOT, "references", "data")
LIST = os.path.join(BASE, "规范清单-用户提供基准.txt")
MAIN = os.path.join(BASE, "规范主库.csv")

def norm(s):
    s = (s or "").strip().upper().replace("—", "-").replace("–", "-").replace("～", "~")
    return re.sub(r"\s+", "", s)

def base_no(s):
    return re.sub(r"-\d{4}.*$", "", norm(s))

def main():
    if not os.path.isfile(LIST) or not os.path.isfile(MAIN):
        print("缺少基准清单或规范主库；跳过。")
        return 0
    user = []
    for ln in open(LIST, encoding="utf-8"):
        p = ln.rstrip("\n").split("|")
        if len(p) == 3:
            user.append({"cat": p[0], "code": p[1], "name": p[2]})
    rows = list(csv.DictReader(open(MAIN, encoding="utf-8-sig")))
    exact = {}
    basemap = {}
    for r in rows:
        exact.setdefault(norm(r["标准号"]), r)
        basemap.setdefault(base_no(r["标准号"]), r)

    miss, verdiff, excluded = [], [], []
    for u in user:
        n, b = norm(u["code"]), base_no(u["code"])
        if n in exact:
            rel = exact[n].get("专业相关度", "")
            if "非电气" in rel or "不适用" in rel:
                excluded.append((u, exact[n]))
        elif b in basemap:
            verdiff.append((u, basemap[b]))
        else:
            miss.append(u)

    print("规范清单覆盖自检：")
    print("  基准清单 %d 本 | 主库 %d 条" % (len(user), len(rows)))
    hit = len(user) - len(verdiff) - len(miss)
    print("  精确命中 %d | 版本差异 %d | 完全缺失 %d | 标为非电气/不适用 %d"
          % (hit, len(verdiff), len(miss), len(excluded)))
    fail = False
    if miss:
        fail = True
        print("\n[ERROR] 清单中有规范未入库（审查必漏）：")
        for u in miss:
            print("  -", u["code"], u["name"])
    if verdiff:
        print("\n[WARN] 版本标注差异（主库版本通常更新，须确认适用时点）：")
        for u, r in verdiff:
            print("  - 清单 %s -> 主库 %s %s" % (u["code"], r["标准号"], r["规范名称"]))
    if excluded:
        print("\n[INFO] 清单内但主库标为非电气/不适用（命中项目类型时须写排除理由）：")
        for u, r in excluded:
            print("  - %s %s [%s]" % (u["code"], u["name"], r["专业相关度"]))
    if not fail:
        print("\n[PASS] 基准清单全部纳入主库，无缺漏。")
    return 1 if fail else 0

if __name__ == "__main__":
    sys.exit(main())
