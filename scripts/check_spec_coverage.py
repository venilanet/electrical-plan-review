# -*- coding: utf-8 -*-
"""规范清单覆盖率自检（防遗漏，fail-closed）
用法：
  python scripts/check_spec_coverage.py
核对「使用者提供基准清单」是否全部纳入规范主库；
版本差异须在「版本差异确认清单.csv」逐本写明确认理由才放行；
被标「非电气/不适用」的条目列出提示，要求审查时显式写排除理由。
退出码：0=清单100%覆盖且版本差异均有确认；1=任何缺失/坏行/未确认版本差异/缺文件。
"""
import csv, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = os.path.join(ROOT, "references", "data")
LIST = os.path.join(BASE, "规范清单-用户提供基准.txt")
MAIN = os.path.join(BASE, "规范主库.csv")
CONFIRM = os.path.join(BASE, "版本差异确认清单.csv")

def norm(s):
    s = (s or "").strip().upper().replace("—", "-").replace("–", "-").replace("～", "~")
    return re.sub(r"\s+", "", s)

def base_no(s):
    return re.sub(r"-\d{4}.*$", "", norm(s))

def name_norm(s):
    """名称一致性：去书名号/空格/标点，保留主干汉字"""
    return re.sub(r"[\s（）()《》、,，。:：\-]", "", s or "")

def main():
    # fail-closed：缺文件一律非0
    for label, path in [("基准清单", LIST), ("规范主库", MAIN)]:
        if not os.path.isfile(path):
            print(f"[ERROR] 缺{label}：{path}")
            return 1

    user = []
    bad_lines = []
    for ln in open(LIST, encoding="utf-8"):
        p = ln.rstrip("\n").split("|")
        if len(p) == 3 and all(x.strip() for x in p):
            user.append({"cat": p[0], "code": p[1], "name": p[2]})
        elif ln.strip():
            bad_lines.append(ln.strip())
    if bad_lines:
        print(f"[ERROR] 基准清单坏行 {len(bad_lines)}：{bad_lines[:3]}")
        return 1

    rows = list(csv.DictReader(open(MAIN, encoding="utf-8-sig")))
    exact = {}
    basemap = {}
    for r in rows:
        exact.setdefault(norm(r["标准号"]), r)
        basemap.setdefault(base_no(r["标准号"]), r)

    # 版本差异确认清单（fail-closed）：未逐本确认的差异一律 FAIL
    confirmed = set()
    if os.path.isfile(CONFIRM):
        for r in csv.DictReader(open(CONFIRM, encoding="utf-8-sig")):
            if (r.get("已确认", "") or "").strip() == "是" and (r.get("确认理由", "") or "").strip():
                confirmed.add((norm(r.get("清单标准号", "")), norm(r.get("主库标准号", ""))))

    miss, verdiff, excluded, name_mismatch = [], [], [], []
    for u in user:
        n, b = norm(u["code"]), base_no(u["code"])
        if n in exact:
            lib = exact[n]
            rel = lib.get("专业相关度", "")
            if "非电气" in rel or "不适用" in rel:
                excluded.append((u, lib))
            # 名称一致性：清单名与主库名主干须互相包含（避免只核编号错配名称）
            nn, ln = name_norm(u["name"]), name_norm(lib.get("规范名称", ""))
            if nn and ln and nn not in ln and ln not in nn:
                name_mismatch.append((u, lib))
        elif b in basemap:
            verdiff.append((u, basemap[b]))
        else:
            miss.append(u)

    from collections import Counter
    status_dist = Counter(r.get("规范现行状态", "") for r in rows)
    print("规范清单覆盖自检（fail-closed）：")
    print("  基准清单 %d 本 | 主库 %d 条" % (len(user), len(rows)))
    hit = len(user) - len(verdiff) - len(miss)
    print("  精确命中 %d | 版本差异 %d | 完全缺失 %d | 标为非电气/不适用 %d"
          % (hit, len(verdiff), len(miss), len(excluded)))
    print("  主库现行状态分布：%s" % dict(status_dist))

    fail = False
    if miss:
        fail = True
        print("\n[ERROR] 清单中有规范未入库（审查必漏）：")
        for u in miss:
            print("  -", u["code"], u["name"])
    if name_mismatch:
        fail = True
        print("\n[ERROR] 编号命中但名称不一致（疑似错配）：")
        for u, r in name_mismatch:
            print("  - %s 清单《%s》 vs 主库《%s》" % (u["code"], u["name"], r.get("规范名称", "")))
    unconfirmed = []
    if verdiff:
        print("\n[版本差异] 须逐本确认（未确认即 FAIL）：")
        for u, r in verdiff:
            key = (norm(u["code"]), norm(r["标准号"]))
            ok = key in confirmed
            flag = "已确认" if ok else "未确认"
            print("  - [%s] 清单 %s -> 主库 %s %s" % (flag, u["code"], r["标准号"], r["规范名称"]))
            if not ok:
                unconfirmed.append(u["code"])
        if unconfirmed:
            fail = True
            print("  [ERROR] %d 本版本差异未确认，须在 %s 逐本写明确认理由" % (len(unconfirmed), os.path.basename(CONFIRM)))
    if excluded:
        print("\n[INFO] 清单内但主库标为非电气/不适用（命中项目类型时须写排除理由）：")
        for u, r in excluded:
            print("  - %s %s [%s]" % (u["code"], u["name"], r["专业相关度"]))
    if not fail:
        print("\n[PASS] 基准清单全部纳入主库，版本差异均已确认，无缺漏。")
    return 1 if fail else 0

if __name__ == "__main__":
    sys.exit(main())
