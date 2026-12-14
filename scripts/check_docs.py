#!/usr/bin/env python3
"""EvilSWE 文档结构与一致性校验（零依赖，Python 3.8+）。

运行：在仓库根目录执行 `python3 scripts/check_docs.py`。
任一项失败返回非零退出码。

校验范围：
- 四类文档落盘、ADR 数量与命名
- 12 项 NFR 字段完整（目标值 / 测量口径 / 告警线）
- §17.1 七项需求决策、§17.2 十六项 ADR 登记、P0 六项
- AC-01~AC-10 覆盖矩阵完整性
- 里程碑×AC 网格与覆盖矩阵逐格一致（●/○ 与首次/复验集合完全对应）
- 里程碑「适用指标」覆盖其首次达成 AC 的适用指标
- ADR §4 评估维度中的 NFR 标签与 NFR 基线属性一致，且声明交付约束
- SRS 版本说明与 §16/§7.3 的一致性
- 全部 Markdown 相对链接无死链
"""

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

checks = []


def check(name, ok, detail=""):
    checks.append((name, bool(ok), detail))


def read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def section(text, start_pat, stop_pat):
    start = re.search(start_pat, text)
    if not start:
        return ""
    rest = text[start.end():]
    stop = re.search(stop_pat, rest)
    return rest[: stop.start()] if stop else rest


NFR_IDS = ["NFR-%03d" % i for i in range(1, 13)]
AC_IDS = ["AC-%02d" % i for i in range(1, 11)]
MILESTONES = ["M%d" % i for i in range(1, 9)]


def parse_nfr_attributes(nfr_text):
    attrs = {}
    for line in nfr_text.splitlines():
        m = re.match(r"\|\s*(NFR-\d{3})\s*\|\s*([^|]+?)\s*\|", line)
        if m:
            attrs[m.group(1)] = m.group(2).strip()
    return attrs


def parse_matrix(ms_text):
    block = section(ms_text, r"# 3\. AC-01~AC-10 覆盖矩阵", r"\n# 4\.")
    rows = {}
    for line in block.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 6 and re.fullmatch(r"AC-\d{2}", cells[0]):
            first = re.findall(r"M\d", cells[2])
            reval = re.findall(r"M\d", cells[3])
            metrics = re.findall(r"NFR-\d{3}", cells[5])
            if "全量" in cells[5]:
                metrics = list(NFR_IDS)
            rows[cells[0]] = {
                "first": first,
                "reval": reval,
                "metrics": metrics,
                "raw": cells,
            }
    return rows


def parse_grid(ms_text):
    block = section(ms_text, r"## 3\.1 里程碑 × AC 网格", r"\n# 4\.")
    grid = {}
    header_ac = None
    for line in block.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells and cells[0] == "里程碑":
            header_ac = cells[1:]
            continue
        m = re.match(r"(M\d)", cells[0]) if cells else None
        if m and header_ac and len(cells) - 1 == len(header_ac):
            grid[m.group(1)] = dict(zip(header_ac, cells[1:]))
    return grid


def parse_milestone_metrics(ms_text):
    out = {}
    for m in re.finditer(r"^## (M\d)[^\n]*\n(.*?)(?=^## |^# |\Z)", ms_text, re.S | re.M):
        mid, body = m.group(1), m.group(2)
        row = re.search(r"\|\s*适用指标\s*\|([^\n]*)\|", body)
        if not row:
            out[mid] = set()
            continue
        raw = row.group(1)
        found = set(re.findall(r"NFR-\d{3}", raw))
        if "全量" in raw:
            found = set(NFR_IDS)
        out[mid] = found
    return out


def parse_adr_dimensions(adr_text):
    block = section(adr_text, r"## 4\. 评估", r"\n## 5\.")
    dims = []
    for line in block.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not cells or cells[0] in ("维度", "---"):
            continue
        if set(cells[0]) <= set("-: "):
            continue
        dims.append(cells[0])
    return dims


def main():
    # ---- 文件存在性 ----
    required = {
        "docs/srs-v1.0.md": "SRS v1.0",
        "docs/nfr-baseline.md": "NFR 量化基线",
        "docs/milestones.md": "里程碑与覆盖矩阵",
        "docs/adr/README.md": "ADR 索引",
        "README.md": "仓库索引",
        "scripts/check_docs.py": "本校验脚本",
    }
    for rel, name in required.items():
        exists = os.path.isfile(os.path.join(ROOT, rel))
        check("文件存在: %s (%s)" % (rel, name), exists)

    adr_files = sorted(
        f for f in os.listdir(os.path.join(ROOT, "docs/adr")) if re.fullmatch(r"ADR-\d{4}.*\.md", f)
    )
    check("ADR 数量 ≥ 16", len(adr_files) >= 16, "实际 %d 份" % len(adr_files))
    for i in range(1, 17):
        prefix = "ADR-%04d" % i
        check("ADR 编号齐全: %s" % prefix, any(f.startswith(prefix) for f in adr_files))

    srs = read("docs/srs-v1.0.md")
    nfr = read("docs/nfr-baseline.md")
    ms = read("docs/milestones.md")
    adr_index = read("docs/adr/README.md")
    readme = read("README.md")

    # ---- NFR 12 项字段完整 ----
    attr = parse_nfr_attributes(nfr)
    for nid in NFR_IDS:
        check("NFR 行存在: %s" % nid, nid in attr)
    check("NFR 属性唯一映射 12 项", len(attr) == 12, "解析到 %d 项" % len(attr))
    for nid in NFR_IDS:
        row = re.search(
            r"\|\s*%s\s*\|\s*([^|]+)\|\s*([^|]+)\|\s*([^|]+)\|" % re.escape(nid), nfr
        )
        ok = bool(row) and all(c.strip() for c in row.groups())
        check("NFR 字段完整(目标值/测量口径/告警线): %s" % nid, ok)

    # ---- §17.1 七项 / §17.2 十六项 ----
    srs_171 = section(srs, r"### 17\.1\.1", r"## 17\.2")
    decisions = re.findall(r"^### 17\.1\.(\d+)", srs, re.M)
    check("§17.1 需求决策恰为 7 项", decisions == [str(i) for i in range(1, 8)], str(decisions))
    check("§17.1 每项含默认基线", srs_171.count("| 默认基线 |") == 7, str(srs_171.count("| 默认基线 |")))
    check("§17.1 每项含升级条件", srs_171.count("| 升级至用户的条件 |") == 7)
    check("§17.1 每项含决策依据", srs_171.count("| 决策依据 |") == 7)

    srs_172 = section(srs, r"## 17\.2", r"\n# 18\.")
    adr_rows = re.findall(r"\|\s*(\d+)\s*\|[^|]*\|[^|]*\|[^|]*\|\s*\[ADR-\d{4}\]", srs_172)
    check("§17.2 ADR 登记恰为 16 项", sorted(map(int, adr_rows)) == list(range(1, 17)), str(adr_rows))
    p0 = len(re.findall(r"\|\s*\*\*P0\*\*\s*\|", srs_172))
    check("§17.2 P0 六项", p0 == 6, "实际 %d" % p0)
    index_rows = len(re.findall(r"\|\s*\[ADR-\d{4}\]", adr_index))
    check("ADR 索引 16 行", index_rows == 16, "实际 %d" % index_rows)

    # ---- AC 覆盖矩阵 ----
    matrix = parse_matrix(ms)
    for ac in AC_IDS:
        check("覆盖矩阵含 %s" % ac, ac in matrix)
    for ac in AC_IDS:
        if ac in matrix:
            check(
                "覆盖矩阵 %s 首次覆盖在 M1~M8" % ac,
                bool(matrix[ac]["first"]) and all(m in MILESTONES for m in matrix[ac]["first"]),
                str(matrix[ac]["first"]),
            )
    check("覆盖矩阵 10/10 条均有适用指标", all(matrix.get(ac, {}).get("metrics") for ac in AC_IDS))

    # ---- 网格 × 矩阵逐格一致 ----
    grid = parse_grid(ms)
    check("网格含 M1~M8 全部行", all(m in grid for m in MILESTONES), str(sorted(grid)))
    consistent = True
    for m in MILESTONES:
        for ac in AC_IDS:
            cell = grid.get(m, {}).get(ac, "")
            if "●" in cell:
                actual = "first"
            elif "○" in cell:
                actual = "reval"
            elif cell.strip() == "":
                actual = "none"
            else:
                actual = "unknown"
            if m in matrix.get(ac, {}).get("first", []):
                expect = "first"
            elif m in matrix.get(ac, {}).get("reval", []):
                expect = "reval"
            else:
                expect = "none"
            if actual != expect:
                consistent = False
                print(
                    "  [不一致] 网格 %s × %s = %r（实际 %s，矩阵期望 %s）"
                    % (m, ac, cell, actual, expect)
                )
    check("矩阵×网格逐格一致（含 M1 AC-04、M7 AC-03）", consistent)

    # ---- 里程碑适用指标覆盖首次达成 AC 的指标 ----
    ms_metrics = parse_milestone_metrics(ms)
    metrics_ok = True
    for ac in AC_IDS:
        for m in matrix.get(ac, {}).get("first", []):
            need = set(matrix[ac]["metrics"])
            have = set(ms_metrics.get(m, set()))
            missing = need - have
            if missing:
                metrics_ok = False
                print("  [缺指标] %s 首次达成 %s，缺 %s" % (m, ac, sorted(missing)))
    check("里程碑适用指标覆盖首次达成 AC 的指标（M4/M5/M6 等）", metrics_ok)

    # ---- ADR §4 维度与 NFR 属性一致 ----
    aliases = {
        "NFR-001": ["可靠性", "恢复", "恢复能力"],
        "NFR-002": ["可追溯性"],
        "NFR-003": ["可解释性"],
        "NFR-004": ["可扩展性"],
        "NFR-005": ["可维护性"],
        "NFR-006": ["一致性"],
        "NFR-007": ["经济性", "成本", "效率", "资源效率"],
        "NFR-008": ["隔离性"],
        "NFR-009": ["可观测性"],
        "NFR-010": ["可恢复性", "恢复", "恢复能力"],
        "NFR-011": ["可测试性"],
        "NFR-012": ["适应性"],
    }
    dim_ok = True
    decl_ok = True
    for f in adr_files:
        text = read("docs/adr/" + f)
        if "交付约束（实现成本）" not in text:
            decl_ok = False
            print("  [声明缺失] %s 未声明「实现成本」为交付约束" % f)
        for dim in parse_adr_dimensions(text):
            for nid in re.findall(r"NFR-\d{3}", dim):
                if nid not in aliases:
                    continue
                if not any(a in dim for a in aliases[nid]):
                    dim_ok = False
                    print("  [维度不符] %s: %r 引用的 %s 属性为 %s" % (f, dim, nid, attr.get(nid)))
    check("ADR 评估维度中的 NFR 标签与 NFR 属性一致（NFR-010=可恢复性）", dim_ok)
    check("ADR 声明「实现成本」为交付约束（16 份）", decl_ok)

    # ---- SRS 版本说明与 §16/§7.3 一致性 ----
    version_line = re.search(r"\*\*版本说明\*\*[^\n]*", srs)
    vtext = version_line.group(0) if version_line else ""
    check("版本说明不再笼统声称 §14~16 全部沿用 v0.1", "14~16" not in vtext)
    check("版本说明承认 §16 有新增/改写", "§16" in vtext and "沿用 v0.1 的里程碑表" in vtext)
    check("§7.3 含 NFR-010 可恢复性映射", "可恢复性（NFR-010）" in srs)
    check("§7.3 声明实现成本为交付约束", "交付约束" in srs and "实现成本" in srs)

    # ---- 相对链接无死链 ----
    md_files = ["README.md", "docs/srs-v1.0.md", "docs/nfr-baseline.md", "docs/milestones.md"]
    md_files += ["docs/adr/" + f for f in adr_files] + ["docs/adr/README.md"]
    link_total = 0
    dead = []
    for rel in md_files:
        text = read(rel)
        base = os.path.dirname(os.path.join(ROOT, rel))
        for target in re.findall(r"\]\(([^)]+)\)", text):
            target = target.strip()
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            path = target.split("#", 1)[0]
            if not path:
                continue
            link_total += 1
            if not os.path.exists(os.path.join(base, path)):
                dead.append("%s -> %s" % (rel, target))
    check("Markdown 相对链接无死链", not dead, "共 %d 条；死链 %s" % (link_total, dead[:5]))

    # ---- 术语一致 ----
    for term in ["微核", "Worker", "SOUL", "守卫", "门禁", "黑板"]:
        check("README 术语表含 %s" % term, term in readme)

    # ---- 汇总 ----
    total = len(checks)
    failed = [c for c in checks if not c[1]]
    for name, ok, detail in checks:
        print(("[PASS] " if ok else "[FAIL] ") + name + (("  -> " + detail) if detail and not ok else ""))
    print("\n合计 %d 项：通过 %d，失败 %d" % (total, total - len(failed), len(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())