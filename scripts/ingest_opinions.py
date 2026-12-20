# -*- coding: utf-8 -*-
"""把自备的审查意见单 .doc 批量抽成结构化 Markdown（只读源文件）。

自备 .doc 常见三种格式：
  - Word 导出的 HTML（gb2312 或 utf-8），扩展名伪装成 .doc
  - 真正的 Word 97-2003 OLE2 复合文档
  - 纯文本
脚本按 magic bytes 分派；产物写到 --dst 指定的目录，**绝不改动源文件**。

用法：
    python ingest_opinions.py --src <意见单目录> --dst <输出目录>

依赖：beautifulsoup4、lxml、olefile（见 requirements.txt）
注意：原始意见单常含真实人名、单位、电话、工程编号，产物入库前必须脱敏。
"""
from __future__ import annotations

import argparse
import re
import struct
import sys
from datetime import date
from pathlib import Path

try:
    from bs4 import BeautifulSoup, Comment
except ImportError:
    raise SystemExit("缺少 beautifulsoup4，请执行：pip install -r requirements.txt")

LINESEP = "\n"


def u16(b: bytes, o: int) -> int:
    return struct.unpack_from("<H", b, o)[0]


def u32(b: bytes, o: int) -> int:
    return struct.unpack_from("<I", b, o)[0]


def sniff(raw: bytes) -> str:
    if raw.startswith(b"\xd0\xcf\x11\xe0"):
        return "ole2"
    head = raw[:512].lstrip().lower()
    if head.startswith(b"<html") or b"<html" in head or b"<!doctype html" in head:
        return "html"
    return "text"


def decode_text(raw: bytes) -> tuple[str, str]:
    m = re.search(rb"charset\s*=\s*[\"']?\s*([\w-]+)", raw[:2048], re.I)
    encs: list[str] = []
    if m:
        encs.append(m.group(1).decode("ascii", "ignore"))
    encs += ["utf-8-sig", "gb18030", "utf-8"]
    for enc in encs:
        try:
            return raw.decode(enc), enc
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("gb18030", errors="replace"), "gb18030(replace)"


def clean_cell(s: str) -> str:
    s = s.replace("\xa0", " ").replace("\u3000", " ").replace("\u200b", "")
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def parse_html(raw: bytes) -> tuple[str, list[list[str]], str]:
    text, enc = decode_text(raw)
    try:
        soup = BeautifulSoup(text, "lxml")
    except Exception:
        soup = BeautifulSoup(text, "html.parser")
    for t in soup(["script", "style", "xml", "head", "meta", "link", "title"]):
        t.decompose()
    for c in soup.find_all(string=lambda x: isinstance(x, Comment)):
        c.extract()
    body = soup.body or soup
    plain = body.get_text("\n", strip=True)

    rows: list[list[str]] = []
    tables = [t for t in body.find_all("table") if not t.find_parent("table")]
    for tbl in tables:
        for tr in tbl.find_all("tr"):
            cells = [clean_cell(td.get_text(" ", strip=True))
                     for td in tr.find_all(["td", "th"], recursive=False)]
            if not cells:
                cells = [clean_cell(td.get_text(" ", strip=True))
                         for td in tr.find_all(["td", "th"])]
            if any(cells):
                rows.append(cells)
    if not rows:
        rows = [[clean_cell(x)] for x in plain.split("\n") if clean_cell(x)]
    return enc, rows, plain


def parse_ole2(path: Path) -> tuple[str, list[list[str]], str]:
    """读 Word97 piece table 还原正文；失败时抛错由主流程降级。"""
    try:
        import olefile
    except ImportError as exc:
        raise RuntimeError("缺少 olefile，请执行 pip install -r requirements.txt") from exc

    with olefile.OleFileIO(str(path)) as ole:
        streams = ["/".join(s) for s in ole.listdir()]
        wd = ole.openstream("WordDocument").read()
        flags = u16(wd, 0x0A)
        tname = "1Table" if (flags & 0x0200) else "0Table"
        if tname not in streams:
            tname = "0Table" if "0Table" in streams else "1Table"
        tbl = ole.openstream(tname).read()

        # FIB -> FibRgFcLcb97 -> fcClx(第33项) / lcbClx
        p = 0x20
        csw = u16(wd, p)
        p += 2 + csw * 2
        cslw = u16(wd, p)
        p += 2 + cslw * 4
        cb_rg = u16(wd, p)
        p += 2
        if cb_rg < 34:
            raise ValueError("FibRgFcLcb 太短，无法定位 CLX")
        fc_clx, lcb_clx = struct.unpack_from("<II", wd, p + 33 * 8)
        clx = tbl[fc_clx:fc_clx + lcb_clx]

        i = 0
        while i < len(clx) and clx[i] == 0x01:  # 跳过 Prc
            i += 3 + u16(clx, i + 1)
        if i >= len(clx) or clx[i] != 0x02:
            raise ValueError("未找到 Pcdt")
        lcb = u32(clx, i + 1)
        plc = clx[i + 5:i + 5 + lcb]
        n = (lcb - 4) // 12
        cps = [u32(plc, 4 * j) for j in range(n + 1)]

        chunks: list[str] = []
        for j in range(n):
            pcd = plc[4 * (n + 1) + 8 * j: 4 * (n + 1) + 8 * j + 8]
            fc = u32(pcd, 2)
            compressed = bool(fc & 0x40000000)
            fc &= 0x3FFFFFFF
            cch = cps[j + 1] - cps[j]
            if compressed:
                fc //= 2
                data = wd[fc:fc + cch]
                chunks.append(data.decode("cp1252", errors="replace"))
            else:
                data = wd[fc:fc + cch * 2]
                chunks.append(data.decode("utf-16-le", errors="replace"))
        plain = "".join(chunks)

    plain = (plain.replace("\r", "\n").replace("\x07", "\n")
                  .replace("\x0b", "\n").replace("\x0c", "\n"))
    plain = re.sub(r"[\x00-\x08\x0e-\x1f]", "", plain)
    lines = [clean_cell(x) for x in plain.split("\n")]
    rows = [[x] for x in lines if x]
    return "ole2/Word97", rows, "\n".join(lines)


def parse_plain(raw: bytes) -> tuple[str, list[list[str]], str]:
    text, enc = decode_text(raw)
    lines = [clean_cell(x) for x in text.splitlines()]
    return enc, [[x] for x in lines if x], text


def md_table(rows: list[list[str]]) -> str:
    width = max((len(r) for r in rows), default=1)
    width = min(max(width, 2), 8)
    out = ["| " + " | ".join(f"列{i+1}" for i in range(width)) + " |",
           "| " + " | ".join("---" for _ in range(width)) + " |"]
    for r in rows:
        cells = [c.replace("|", "\\|") for c in r[:width]]
        cells += [""] * (width - len(cells))
        out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out)


def extract_meta(plain: str) -> dict[str, str]:
    meta: dict[str, str] = {}
    for key in ["工程名称", "工程编号", "设计单位", "建设单位", "审查人", "专业"]:
        m = re.search(key + r"\s*[:：]?\s*([^\n]{2,60})", plain)
        if m:
            meta[key] = clean_cell(m.group(1))
    return meta


# 自动脱敏：产物默认不保留真实人名/单位/电话/工程编号（第三方审查要求）。
# 规则化替换 + 从 meta 提取的专有值替换；--no-redact 可关闭（仅限本地受控环境）。
_REDACT_PATTERNS = [
    (re.compile(r"1[3-9]\d{9}"), "[手机号]"),                       # 手机号
    (re.compile(r"\b\d{17}[\dXx]\b"), "[身份证号]"),                 # 身份证
    (re.compile(r"\b0\d{2,3}-?\d{7,8}\b"), "[电话]"),                # 座机
    (re.compile(r"[\w.\-]+@[\w.\-]+\.\w+"), "[邮箱]"),                # 邮箱
    (re.compile(r"\b\d{6,}\b"), "[编号]"),                            # 长数字编号
]

def redact(text: str, meta: dict[str, str] | None = None) -> str:
    for pat, repl in _REDACT_PATTERNS:
        text = pat.sub(repl, text)
    if meta:
        # 先替换长值再替换短值，避免部分覆盖
        for key in ["工程名称", "建设单位", "设计单位", "工程编号", "审查人"]:
            val = (meta.get(key, "") or "").strip()
            if len(val) >= 2 and val not in ("[手机号]", "[编号]"):
                text = text.replace(val, f"[{key}]")
    return text


def main() -> int:
    ap = argparse.ArgumentParser(description="自备 .doc 意见单批量结构化（只读源文件）")
    ap.add_argument("--src", required=True, type=Path, help="存放 .doc 意见单的目录")
    ap.add_argument("--dst", required=True, type=Path, help="产物输出目录")
    ap.add_argument("--no-redact", action="store_true",
                    help="关闭自动脱敏（默认开启；仅限本地受控环境，产物不得直接入库）")
    args = ap.parse_args()
    do_redact = not args.no_redact

    src: Path = args.src.expanduser().resolve()
    dst: Path = args.dst.expanduser().resolve()
    if not src.is_dir():
        raise SystemExit(f"源目录不存在：{src}")
    out_dir = dst / "结构化"
    out_dir.mkdir(parents=True, exist_ok=True)

    files = sorted(p for p in src.glob("*.doc") if p.is_file())
    if not files:
        print("没有找到 .doc 文件", file=sys.stderr)
        return 1

    summary: list[dict] = []
    for idx, p in enumerate(files, 1):
        raw = p.read_bytes()
        kind = sniff(raw)
        status = "ok"
        try:
            if kind == "html":
                enc, rows, plain = parse_html(raw)
            elif kind == "ole2":
                enc, rows, plain = parse_ole2(p)
            else:
                enc, rows, plain = parse_plain(raw)
        except Exception as e:  # noqa: BLE001
            status = f"降级: {type(e).__name__}: {e}"
            enc, rows = "unknown", []
            text, enc = decode_text(raw)
            plain = "".join(ch if ch.isprintable() or ch in "\r\n" else " " for ch in text)
            rows = [[clean_cell(x)] for x in plain.split("\n") if clean_cell(x)]

        meta = extract_meta(plain)
        std_nums = re.findall(r"GB\s?/?T?\s?\d{4,5}(?:[-—]\d{4})?", plain, re.I)
        drawings = re.findall(r"\b[A-Z]{2,3}-[A-Z]{0,3}\d*[A-Za-z0-9#-]*", plain)

        # 脱敏：文件名/标题/表格正文统一处理；--no-redact 时保留原文
        display_stem = redact(p.stem, meta) if do_redact else p.stem
        display_name = redact(p.name, meta) if do_redact else p.name
        safe_stem = re.sub(r'[\\/:*?"<>|\[\]]', '_', display_stem)[:40]
        out_rows = [[redact(c, meta) for c in r] for r in rows] if do_redact else rows
        redact_note = ("- 脱敏状态：**已自动脱敏**（手机号/身份证/电话/邮箱/工程名/单位/审查人）"
                       if do_redact else "- 脱敏状态：**未脱敏**（--no-redact），禁止直接入库")
        out_name = f"{idx:02d}_{safe_stem}.md"
        body = [
            f"# 电气专业审查意见单 · {display_stem}",
            "",
            f"- 源文件名：`{display_name}`（原始路径未写入产物）",
            f"- 真实格式：{kind} / {enc}",
            f"- 提取状态：{status}",
            f"- 提取日期：{date.today().isoformat()}",
            f"- 原始大小：{len(raw):,} 字节；抽取行数：{len(rows)}",
            redact_note,
            "> ⚠️ 自动脱敏为规则匹配，可能遗漏；入库或引用前仍须人工复核。",
            "",
            f"## 结构化内容（{len(rows)} 行）",
            "",
            md_table(out_rows),
            "",
            "## 引用规范（自动抽取，需人工校对）",
            "",
            ", ".join(sorted(set(x.strip() for x in std_nums))) or "（未检出）",
            "",
        ]
        (out_dir / out_name).write_text("\n".join(body), encoding="utf-8")

        summary.append({
            "idx": idx, "name": display_name, "kind": kind, "enc": enc,  # 索引统一用脱敏名，禁止原文名进产物
            "rows": len(rows), "status": status, "out": out_name,
            "stds": std_nums, "drawings": drawings, "meta": meta,
        })
        print(f"[{idx:02d}] {p.name[:42]:<44} {kind:<5} 行={len(rows):<4} {status}")

    all_stds: dict[str, int] = {}
    all_draw: dict[str, int] = {}
    for s in summary:
        for x in s["stds"]:
            k = re.sub(r"\s+", "", x).upper()
            all_stds[k] = all_stds.get(k, 0) + 1
        for x in s["drawings"]:
            k = re.match(r"([A-Z]{2,3}-[A-Z]{0,3})", x)
            if k:
                pre = k.group(1).rstrip("-")
                all_draw[pre] = all_draw.get(pre, 0) + 1

    lines = [
        "# 审查意见案例 · 索引与分析",
        "",
        f"提取日期：{date.today().isoformat()}　共 {len(summary)} 份",
        "",
        "> 本文件由 `scripts/ingest_opinions.py` 自动生成，供电气审图技能归纳要点使用。",
        "> 意见单里出现的人名、单位、工程编号属原始资料，**建库前必须脱敏**。",
        f"> 脱敏模式：{'已自动脱敏' if do_redact else '未脱敏（--no-redact），禁止直接入库'}。",
        "> 脱敏为正则匹配，不保证识别所有中文姓名/单位名称；入库前须人工复核（脱敏≠匿名化保证）。",
        "",
        "## 一、文件清单",
        "",
        "| # | 文件 | 真实格式 | 行数 | 提取状态 | 结构化产物 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for s in summary:
        lines.append(f"| {s['idx']:02d} | {s['name']} | {s['kind']}/{s['enc']} | "
                     f"{s['rows']} | {s['status']} | `结构化/{s['out']}` |")

    lines += ["", "## 二、高频引用规范", "", "| 规范号 | 出现次数 |", "| --- | --- |"]
    for k, v in sorted(all_stds.items(), key=lambda x: -x[1]):
        lines.append(f"| {k} | {v} |")

    lines += ["", "## 三、图号前缀分布", "", "| 前缀 | 次数 |", "| --- | --- |"]
    for k, v in sorted(all_draw.items(), key=lambda x: -x[1]):
        lines.append(f"| {k} | {v} |")

    lines += [
        "",
        "## 四、意见单的固定骨架（从样本归纳）",
        "",
        "四列：序号 / 审查意见(审查人填写) / 回复意见(设计人填写) / 修改落实情况(审查人填写)",
        "",
        "四类分区，每类独立编号：",
        "",
        "1. 违反建设工程强制性条文",
        "2. 违反法律法规",
        "3. 设计深度不足",
        "4. 其他方面",
        "",
        "单条意见的常见写法：`图号：XX-YY-NN` + 一句问题描述，",
        "涉及规范时附 `GB xxxxx-20xx x.x.x 条`；结论与整改动作各一。",
        "设计人回复多为「按意见修改 / 按意见增设 / 按意见改为…」。",
        "",
        "> 归类一律按 `references/意见归类.md` 四段按性质归位，",
        "> 不得照搬既有样表的填写习惯，须按 `references/意见归类.md` 按性质四段归位。",
        "",
    ]
    (dst / "00-索引.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"\n索引已写入：{dst / '00-索引.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
