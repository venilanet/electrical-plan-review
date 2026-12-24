#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""上下级拓扑（配电箱—回路—下级箱/负载）：断链、孤儿箱、双上级、重复/缺失回路编号（阶段4）

输入：逐电箱逐回路核查结果.csv（26 列，check_panel_circuits 产物）
输出：拓扑边表.csv、拓扑异常清单.csv、拓扑汇总.json
口径：
  - 边只来自回路清单「回路用途/去向」列中出现的电箱编号；不猜图面连线。
  - 去向指向未定义电箱 → 断链（疑似，待人工核）；仅列清单，不直接判 FAIL。
  - 同一箱有多个上级 → 双上级（须核 ATSE/联络/同型引用），待人工核。
  - 同箱回路编号重复、回路编号缺失 → 确定性图面矛盾（W1 重号等，与 D04 口径一致）。
  - 「进线」行不产生出线边；备用/预留行不产生边。
用法：
  python panel_topology.py --circuits <回路清单.csv> --out <输出目录>
  python panel_topology.py --self-test
"""
from __future__ import annotations
import argparse, csv, json, re, sys
from collections import Counter, defaultdict
from pathlib import Path

TOKEN_RE = re.compile(r"(?<![A-Za-z0-9\-])(?:\d?A(?:PE|P|T|W)[A-Za-z0-9\-]*|AL[A-Za-z0-9]*(?:-[A-Za-z0-9]+)?|AT-[A-Za-z0-9]+)")
EDGE_COLS = ["上级电箱", "回路编号", "回路用途原文", "下级电箱", "下级是否已定义", "是否消防回路", "原判定"]
ABN_COLS = ["异常编号", "异常类型", "电箱", "回路编号", "对象", "说明", "证据", "待人工核", "严重性"]


def _rows(path):
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def build(rows):
    panels = {r.get("电箱编号", "").strip() for r in rows if r.get("电箱编号", "").strip()}
    edges, anomalies = [], []
    children = defaultdict(set)
    parents = defaultdict(set)
    for r in rows:
        p = r.get("电箱编号", "").strip()
        no = r.get("回路编号", "").strip()
        use = r.get("回路用途", "").strip()
        if not p:
            continue
        low = use.replace(" ", "")
        if use in ("进线",) or low.startswith("备用") or low.startswith("预留") or not use:
            continue
        refs = []
        for m in TOKEN_RE.finditer(use):
            t = m.group(0)
            if t != p and t not in refs:
                refs.append(t)
        for t in refs:
            known = t in panels
            edges.append({"上级电箱": p, "回路编号": no, "回路用途原文": use, "下级电箱": t,
                          "下级是否已定义": "是" if known else "否",
                          "是否消防回路": r.get("是否消防回路", ""), "原判定": r.get("判定", "")})
            if known:
                children[p].add(t)
                parents[t].add(p)
            else:
                anomalies.append(("断链去向", p, no, t, f"回路去向「{use}」指向未定义电箱 {t}（清单中无此箱系统图）", f"{r.get('图号','')} {p} {no}", "是", "疑似"))
    roots = sorted(p for p in panels if not parents.get(p))
    for t, ps in parents.items():
        if len(ps) > 1:
            detail = "、".join(sorted(str(x) for x in ps))
            anomalies.append(("双上级", t, "", t, f"同一箱有 {len(ps)} 个上级电箱：{detail}（须核 ATSE/联络/同型引用）", detail, "是", "疑似"))
    # 同箱重复回路编号
    bypn = defaultdict(list)
    for i, r in enumerate(rows, 2):
        p = r.get("电箱编号", "").strip(); no = r.get("回路编号", "").strip()
        if p and no:
            bypn[(p, no)].append(i)
    for (p, no), lines in sorted(bypn.items()):
        if len(lines) > 1:
            anomalies.append(("重复回路编号", p, no, f"{p}-{no}", f"同箱回路编号 {no} 出现 {len(lines)} 次（第 {','.join(map(str, lines))} 行）", f"{p} {no}", "否", "确定"))
    for i, r in enumerate(rows, 2):
        p = r.get("电箱编号", "").strip(); no = r.get("回路编号", "").strip()
        if p and not no:
            anomalies.append(("缺失回路编号", p, "", p, "回路编号为空", f"第 {i} 行", "是", "疑似"))
    # 环检测：DFS from each panel
    cycles = set()
    def dfs(start, node, stack):
        for ch in children.get(node, ()):
            if ch == start:
                cycles.add(tuple(stack + [ch]))
            elif ch not in stack and len(stack) < 20:
                dfs(start, ch, stack + [ch])
    for p in panels:
        dfs(p, p, [p])
    seen = set()
    for cyc in sorted(cycles):
        key = frozenset(cyc)
        if key in seen:
            continue
        seen.add(key)
        anomalies.append(("供电环", cyc[0], "", "→".join(cyc), "上下级去向构成环路", "→".join(cyc), "是", "疑似"))
    for i, a in enumerate(anomalies, 1):
        a = list(a)
        pass
    out_abn = []
    for i, a in enumerate(sorted(anomalies, key=lambda x: (x[0], x[1], x[2])), 1):
        t, p, no, obj, desc, ev, manual, sev = a
        out_abn.append({"异常编号": f"TOP-{i:03d}", "异常类型": t, "电箱": p, "回路编号": no, "对象": obj,
                        "说明": desc, "证据": ev, "待人工核": manual, "严重性": sev})
    summary = {
        "panels": len(panels), "edges": len(edges),
        "edges_defined": sum(1 for e in edges if e["下级是否已定义"] == "是"),
        "edges_dangling": sum(1 for e in edges if e["下级是否已定义"] == "否"),
        "roots": roots,
        "orphan_panels": sorted(p for p in panels if p not in parents and p not in {e["上级电箱"] for e in edges}),
        "dual_parent": sorted({a["电箱"] for a in out_abn if a["异常类型"] == "双上级"}),
        "duplicate_circuit_no": sorted({f'{a["电箱"]}-{a["回路编号"]}' for a in out_abn if a["异常类型"] == "重复回路编号"}),
        "missing_circuit_no": sum(1 for a in out_abn if a["异常类型"] == "缺失回路编号"),
        "cycles": sorted({a["对象"] for a in out_abn if a["异常类型"] == "供电环"}),
        "anomaly_counts": dict(Counter(a["异常类型"] for a in out_abn)),
    }
    return edges, out_abn, summary


def self_test():
    ok = True
    def chk(n, c, extra=""):
        nonlocal ok
        print(("[PASS] " if c else "[FAIL] ") + n + (" " + str(extra) if extra else ""))
        ok = ok and c
    rows = [
        {"电箱编号": "AL9", "回路编号": "W1", "回路用途": "至AL1", "判定": "BLOCKED", "是否消防回路": "否", "图号": "D1"},
        {"电箱编号": "AL9", "回路编号": "W2", "回路用途": "AL1", "判定": "BLOCKED", "是否消防回路": "否", "图号": "D1"},
        {"电箱编号": "AL9", "回路编号": "W2", "回路用途": "照明", "判定": "BLOCKED", "是否消防回路": "否", "图号": "D1"},
        {"电箱编号": "AL1", "回路编号": "进线", "回路用途": "进线", "判定": "BLOCKED", "是否消防回路": "否", "图号": "D1"},
        {"电箱编号": "AL1", "回路编号": "W1", "回路用途": "至AL2", "判定": "BLOCKED", "是否消防回路": "是", "图号": "D1"},
        {"电箱编号": "AL1", "回路编号": "W2", "回路用途": "至AT-X9", "判定": "BLOCKED", "是否消防回路": "否", "图号": "D1"},
        {"电箱编号": "AL2", "回路编号": "W1", "回路用途": "至AL1", "判定": "BLOCKED", "是否消防回路": "否", "图号": "D1"},
        {"电箱编号": "AL3", "回路编号": "W1", "回路用途": "至AL2", "判定": "BLOCKED", "是否消防回路": "否", "图号": "D1"},
    ]
    edges, abn, s = build(rows)
    chk("边数=6（AL9→AL1×2、AL1→AL2、AL1→AT-X9、AL2→AL1、AL3→AL2）", len(edges) == 6, len(edges))
    chk("断链去向命中 AT-X9", any(a["异常类型"] == "断链去向" and a["对象"] == "AT-X9" for a in abn))
    chk("双上级命中 AL1（AL9、AL2）", "AL1" in s["dual_parent"], s["dual_parent"])
    chk("双上级命中 AL2（AL1、AL3）", "AL2" in s["dual_parent"], s["dual_parent"])
    chk("重复回路编号命中 AL9-W2", "AL9-W2" in s["duplicate_circuit_no"], s["duplicate_circuit_no"])
    chk("供电环命中 AL1→AL2→AL1", len(s["cycles"]) >= 1, s["cycles"])
    chk("根箱 AL3、AL9", set(["AL3", "AL9"]).issubset(set(s["roots"])), s["roots"])
    rows3 = [{"电箱编号": "AL8", "回路编号": f"W{i}", "回路用途": "AL7", "判定": "", "是否消防回路": "否", "图号": "D1"} for i in range(1, 4)]
    rows3.append({"电箱编号": "AL7", "回路编号": "W1", "回路用途": "照明", "判定": "", "是否消防回路": "否", "图号": "D1"})
    _, abn3, s3 = build(rows3)
    chk("同一上级箱多回路→不判双上级", s3["dual_parent"] == [], s3["dual_parent"])
    rows2 = [{"电箱编号": "AL1", "回路编号": "W1", "回路用途": "至AL2", "判定": "", "是否消防回路": "否", "图号": "D1"},
             {"电箱编号": "AL2", "回路编号": "W1", "回路用途": "照明", "判定": "", "是否消防回路": "否", "图号": "D1"}]
    _, abn2, s2 = build(rows2)
    chk("正常链无异常", len(abn2) == 0, abn2)
    print("self-test:", "ALL PASS" if ok else "FAILED")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--circuits")
    ap.add_argument("--out")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        sys.exit(self_test())
    if not a.circuits or not a.out:
        ap.error("--circuits 与 --out 必填（或 --self-test）")
    edges, abn, s = build(_rows(a.circuits))
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    with (out / "拓扑边表.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=EDGE_COLS); w.writeheader(); w.writerows(edges)
    with (out / "拓扑异常清单.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=ABN_COLS); w.writeheader(); w.writerows(abn)
    (out / "拓扑汇总.json").write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: s[k] for k in ("panels", "edges", "edges_defined", "edges_dangling", "roots", "dual_parent", "duplicate_circuit_no", "cycles", "anomaly_counts")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
