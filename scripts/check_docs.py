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
- ADR 索引状态列与各 ADR 属性表状态一致
- accepted ADR 的 `## 9. 决策` 五要素齐备（选择/理由/被否决方案/决策人/日期）
- SRS §17.2 与根 README 的 ADR 状态表述与索引一致（不再声称全部 proposed）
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
    start = re.search(start_pat, text, re.M)
    if not start:
        return ""
    rest = text[start.end():]
    stop = re.search(stop_pat, rest, re.M)
    return rest[: stop.start()] if stop else rest


NFR_IDS = ["NFR-%03d" % i for i in range(1, 13)]
AC_IDS = ["AC-%02d" % i for i in range(1, 11)]
MILESTONES = ["M%d" % i for i in range(1, 9)]

# ---- todo/ 任务文档体系（SRS §7.9 十三项字段，Issue #4）----

TASK_FIELDS = [
    "任务目标",
    "需求来源",
    "架构依据",
    "工作范围",
    "责任归属",
    "输入",
    "输出",
    "接口契约",
    "依赖关系",
    "技术约束",
    "开发环境",
    "验收标准",
    "待决事项",
]

TODO_FILE_PAT = re.compile(r"^(\d{2})-task(\d+)-([a-z0-9][a-z0-9-]*)\.md$")

PLACEHOLDERS = ["TBD", "TODO", "FIXME", "待补充", "待填写", "待定", "占位", "placeholder", "略"]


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


def parse_adr_index_status(index_text):
    """从 docs/adr/README.md 索引表解析 {ADR 编号: 状态}（取每行末列）。"""
    status = {}
    for line in index_text.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 5:
            continue
        m = re.match(r"\[ADR-(\d{4})\]", cells[0])
        if m:
            status[m.group(1)] = cells[-1]
    return status


def parse_adr_status(adr_text):
    """从 ADR 属性表解析 `| 状态 | X |` 的值。"""
    m = re.search(r"^\|\s*状态\s*\|\s*([^|]+?)\s*\|", adr_text, re.M)
    return m.group(1).strip() if m else ""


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


def parse_adr_refs(text):
    nums = set()
    if not text or text.strip() in ("—", "-"):
        return nums
    m = re.search(r"ADR-(\d{4})\s*~\s*(?:ADR-)?(\d{4})", text)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if a <= b:
            nums.update(range(a, b + 1))
    for x in re.findall(r"ADR-(\d{4})", text):
        nums.add(int(x))
    return nums


def parse_ms_adr_windows(ms_text):
    win = {}
    block = section(ms_text, r"# 4\. 里程碑与 ADR 决策窗口对照", r"\n# 5\.")
    for line in block.splitlines():
        stripped = line.strip()
        m = re.match(r"\|\s*(M\d)\s*\|\s*([^|]+?)\s*\|", stripped)
        if m and "ADR-" in m.group(2):
            win[m.group(1)] = parse_adr_refs(m.group(2))
    return win


def task_field_bodies(text):
    parts = re.split(r"^## ", text, flags=re.M)
    bodies = {}
    for part in parts[1:]:
        chunks = part.split("\n", 1)
        name = chunks[0].strip()
        body = chunks[1] if len(chunks) > 1 else ""
        bodies.setdefault(name, body)
    return bodies


def github_slug(text):
    """GitHub 标题锚点口径：小写 → 去非字母数字/空格/连字符 → 空格转连字符。"""
    slug = text.strip().lower()
    slug = re.sub(r"[^\w\- ]", "", slug, flags=re.UNICODE)
    return slug.replace(" ", "-")


def md_anchors(path, cache):
    """返回 Markdown 文件的标题锚点集合（按 GitHub slug 口径）。"""
    if path not in cache:
        anchors = set()
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            text = ""
        for m in re.finditer(r"^#{1,6}\s+(.+?)\s*$", text, re.M):
            anchors.add(github_slug(m.group(1)))
        cache[path] = anchors
    return cache[path]


def parse_task_head_acs(header_line):
    """解析任务头部 AC 自述：返回 (首次达成 AC 集合, {复验 AC: 复验里程碑})。"""
    first, reval = set(), {}
    if not header_line:
        return first, reval

    def expand(token):
        for tok in token.split("/"):
            tok = tok.strip()
            if not tok:
                continue
            yield tok if tok.startswith("AC-") else "AC-%02d" % int(tok)

    for part in re.split(r"；| · ", header_line):
        part = part.strip()
        if "复验段" in part:
            ms = re.search(r"M\d", part)
            for m in re.finditer(r"AC-([\d/]+)", part):
                for ac in expand(m.group(1)):
                    if ms:
                        reval[ac] = ms.group(0)
        elif "首次达成 AC" in part:
            seg = part.split("首次达成 AC：", 1)[1]
            seg = re.sub(r"（[^）]*）|\([^)]*\)", "", seg)
            for m in re.finditer(r"AC-([\d/]+)", seg):
                first.update(expand(m.group(1)))
    return first, reval


def parse_todo_readme_tables(readme_text):
    seq = {}
    seq_block = section(readme_text, r"## 2\. 任务顺序总表", r"\n## 3\.")
    for line in seq_block.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 6 or not re.fullmatch(r"\d{2}", cells[0]):
            continue
        fname_m = re.search(r"\d{2}-task\d+-[a-z0-9-]+\.md", cells[1])
        if not fname_m:
            continue
        mid_m = re.search(r"M\d", cells[2])
        seq[cells[0]] = {
            "file": fname_m.group(0),
            "milestone": mid_m.group(0) if mid_m else "",
            "deps": [int(d) for d in re.findall(r"(?<!\d)(\d{2})(?!\d)", cells[4])],
            "adrs": parse_adr_refs(cells[5]),
        }
    acs = {}
    ac_block = section(readme_text, r"## 4\. AC-01~AC-10 覆盖映射", r"\n## 5\.")
    for line in ac_block.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 5 or not re.fullmatch(r"AC-\d{2}", cells[0]):
            continue
        acs[cells[0]] = {
            "first": re.findall(r"(\d{2})-task\d+", cells[2]),
            "reval": re.findall(r"(\d{2})-task\d+", cells[3]),
        }
    return seq, acs


def check_todo(ms_text):
    todo_dir = os.path.join(ROOT, "todo")
    check("todo: 目录存在", os.path.isdir(todo_dir))
    if not os.path.isdir(todo_dir):
        return

    all_md = [f for f in os.listdir(todo_dir) if f.endswith(".md")]
    readme_exists = "README.md" in all_md
    check("todo: README.md 索引存在", readme_exists)
    task_files = sorted(f for f in all_md if f != "README.md")
    check("todo: 任务文档非空", bool(task_files), "实际 %d 份" % len(task_files))
    if not task_files:
        return

    parsed = {}
    bad_shape, mismatch = [], []
    for f in task_files:
        m = TODO_FILE_PAT.match(f)
        if not m:
            bad_shape.append(f)
            continue
        if int(m.group(1)) != int(m.group(2)):
            mismatch.append(f)
        parsed[int(m.group(1))] = f
    check(
        "todo: 文件名形态合法（NN-taskNN-<slug>.md）",
        not bad_shape,
        "异常 %s" % bad_shape[:3],
    )
    check("todo: 文件名 NN 与 taskNN 数字一致", not mismatch, "不一致 %s" % mismatch[:3])

    nums = sorted(parsed)
    check(
        "todo: 编号自 00 起连续无跳号",
        nums == list(range(len(nums))),
        "应有 %s，实际 %s" % (list(range(len(nums)))[:3], nums[:3]),
    )
    check(
        "todo: 00 号任务为 00-task0-adr-p0-decision.md",
        0 in parsed and parsed[0] == "00-task0-adr-p0-decision.md",
        parsed.get(0, ""),
    )
    check(
        "todo: 任务份数在 25~40 之间",
        25 <= len(task_files) <= 40,
        "实际 %d 份" % len(task_files),
    )

    task_meta = {}
    fields_ok = True
    body_bad = []
    dep_refs_bad, dep_order_bad = [], []
    link_dead = []
    anchor_cache = {}

    def scan_links(rel_name, text, base_dir=None):
        base_dir = base_dir or todo_dir
        for target in re.findall(r"\]\(([^)]+)\)", text):
            target = target.strip()
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            path, _, frag = target.partition("#")
            path = path.strip()
            if not path:
                continue
            full = os.path.normpath(os.path.join(base_dir, path))
            if not os.path.exists(full):
                link_dead.append("todo/%s -> %s" % (rel_name, target))
                continue
            if frag and path.endswith(".md"):
                if frag not in md_anchors(full, anchor_cache):
                    link_dead.append(
                        "todo/%s -> %s（锚点不存在，GitHub 实际锚点口径）"
                        % (rel_name, target)
                    )

    for nn in nums:
        fname = parsed[nn]
        text = read("todo/" + fname)
        titles = [t.strip() for t in re.findall(r"^## (.+?)\s*$", text, re.M)]
        if titles != TASK_FIELDS:
            fields_ok = False
            print("  [字段异常] %s: 实际标题 %s" % (fname, titles[:3]))
        bodies = task_field_bodies(text)
        for field in TASK_FIELDS:
            body = bodies.get(field, "")
            if len(body.strip()) < 4:
                body_bad.append("%s:%s" % (fname, field))
                continue
            compact = re.sub(r"[\s\W_]+", "", body)
            for ph in PLACEHOLDERS:
                if compact and compact.upper() == ph.upper():
                    body_bad.append("%s:%s（整体占位）" % (fname, field))
        dep_body = bodies.get("依赖关系", "")
        deps = [int(d) for d in re.findall(r"(\d{2})-task\d+", dep_body)]
        for d in deps:
            if d not in parsed:
                dep_refs_bad.append("%s -> %02d" % (fname, d))
            if d >= nn:
                dep_order_bad.append("%s -> %02d" % (fname, d))
        head_m = re.search(r"里程碑：\s*(M\d)", text)
        head_line = re.search(r"^> 里程碑：.*$", text, re.M)
        head_first_acs, head_reval_acs = parse_task_head_acs(
            head_line.group(0) if head_line else ""
        )
        task_meta["%02d" % nn] = {
            "file": fname,
            "deps": deps,
            "head_ms": head_m.group(1) if head_m else "",
            "first_acs": head_first_acs,
            "reval_acs": head_reval_acs,
        }
        scan_links(fname, text)

    check(
        "todo: 每份任务含 §7.9 十三个字段标题（名称与顺序逐字一致）",
        fields_ok,
    )
    check(
        "todo: 十三字段正文非空且无整体占位",
        not body_bad,
        "问题 %s" % body_bad[:5],
    )
    check(
        "todo: 依赖引用均指向存在的任务编号",
        not dep_refs_bad,
        "无效引用 %s" % dep_refs_bad[:5],
    )
    check(
        "todo: 依赖编号均小于自身编号（DAG 无环）",
        not dep_order_bad,
        "反向依赖 %s" % dep_order_bad[:5],
    )

    if readme_exists:
        readme_text = read("todo/README.md")
        scan_links("README.md", readme_text)
        seq, acs = parse_todo_readme_tables(readme_text)
    else:
        readme_text, seq, acs = "", {}, {}

    seq_files = {row["file"] for row in seq.values()}
    missing = sorted(set(task_files) - seq_files)
    extra = sorted(seq_files - set(task_files))
    check(
        "todo: README 顺序表覆盖全部任务文件",
        not missing and not extra,
        "缺 %s / 多 %s" % (missing[:3], extra[:3]),
    )

    dep_consistent = True
    head_ms_consistent = True
    for key, row in seq.items():
        meta = task_meta.get(key)
        if not meta:
            dep_consistent = False
            print("  [顺序表编号无对应文件] %s" % key)
            continue
        if sorted(meta["deps"]) != sorted(row["deps"]):
            dep_consistent = False
            print(
                "  [依赖不一致] %s: 文档 %s vs README %s"
                % (row["file"], sorted(meta["deps"]), sorted(row["deps"]))
            )
        if meta["head_ms"] and meta["head_ms"] != row["milestone"]:
            head_ms_consistent = False
            print(
                "  [里程碑不一致] %s: 头部 %s vs README %s"
                % (row["file"], meta["head_ms"], row["milestone"])
            )
    check("todo: README 依赖列与任务文档依赖关系一致", dep_consistent)
    check("todo: 任务文档头里程碑标注与 README 一致", head_ms_consistent)

    ms_of = {}
    for key, row in seq.items():
        ms_of.setdefault(row["milestone"], []).append(key)
    blank = [m for m in MILESTONES if m not in ms_of]
    check(
        "todo: README 里程碑归属 M1~M8 无空白",
        not blank,
        "缺 %s" % blank,
    )

    m1_others = sorted(int(k) for k, row in seq.items() if row["milestone"] == "M1" and k != "00")
    all_pre = bool(m1_others) and all(0 in task_meta["%02d" % k]["deps"] for k in m1_others)
    check(
        "todo: 00 号为全部 M1 任务（01~06）的前置",
        all_pre,
        "M1 其余任务 %s" % m1_others,
    )

    windows = parse_ms_adr_windows(ms_text)
    adr_win_ok = True
    for mid in sorted(windows):
        want = windows[mid]
        members = sorted(int(k) for k, row in seq.items() if row["milestone"] == mid)
        if not members:
            adr_win_ok = False
            print("  [窗口缺任务] %s 无归属任务" % mid)
            continue
        first_key = "%02d" % min(members)
        row = seq[first_key]
        if row["adrs"] != want:
            adr_win_ok = False
            print(
                "  [ADR 前置不符] %s 首任务 %s 前置 %s，§4 要求 %s"
                % (mid, row["file"], sorted(row["adrs"]), sorted(want))
            )
        text = read("todo/" + row["file"])
        for a in sorted(want):
            if "ADR-%04d" % a not in text:
                adr_win_ok = False
                print("  [ADR 未引用] %s 未含 ADR-%04d" % (row["file"], a))
    check(
        "todo: ADR 决策窗口前置与 milestones §4 一致（各里程碑首个任务）",
        adr_win_ok,
    )

    for ac in AC_IDS:
        check("todo: README AC 覆盖表含 %s" % ac, ac in acs)

    matrix = parse_matrix(ms_text)
    first_ok = True
    reval_ok = True
    for ac in AC_IDS:
        row = acs.get(ac)
        if not row:
            continue
        first_ms = set()
        for t in row["first"]:
            m = seq.get(t, {}).get("milestone")
            if m:
                first_ms.add(m)
            else:
                first_ok = False
                print("  [首次任务不存在] %s -> %s" % (ac, t))
        expect_first = set(matrix.get(ac, {}).get("first", []))
        if first_ms != expect_first:
            first_ok = False
            print(
                "  [首次里程碑不一致] %s: README %s vs §3 %s"
                % (ac, sorted(first_ms), sorted(expect_first))
            )
        reval_ms = set()
        for t in row["reval"]:
            m = seq.get(t, {}).get("milestone")
            if m:
                reval_ms.add(m)
            else:
                reval_ok = False
                print("  [复验任务不存在] %s -> %s" % (ac, t))
        need_reval = set(matrix.get(ac, {}).get("reval", []))
        if need_reval != reval_ms:
            reval_ok = False
            print(
                "  [复验里程碑不一致] %s: §3 %s，复验任务覆盖 %s"
                % (ac, sorted(need_reval), sorted(reval_ms))
            )
    check("todo: AC 首次达成任务所属里程碑与 milestones §3 一致", first_ok)
    check("todo: AC 复验任务覆盖 §3 复验里程碑（集合等值，含超额声明拦截）", reval_ok)

    head_ok = True
    for ac in AC_IDS:
        row = acs.get(ac)
        if not row:
            continue
        head_first = {k for k, meta in task_meta.items() if ac in meta["first_acs"]}
        if head_first != set(row["first"]):
            head_ok = False
            print(
                "  [头部首次声明不一致] %s: 任务头部 %s vs README §4 %s"
                % (ac, sorted(head_first), sorted(row["first"]))
            )
        head_reval = {
            (k, meta["reval_acs"][ac])
            for k, meta in task_meta.items()
            if ac in meta["reval_acs"]
        }
        readme_reval = {(t, seq.get(t, {}).get("milestone", "")) for t in row["reval"]}
        if head_reval != readme_reval:
            head_ok = False
            print(
                "  [头部复验声明不一致] %s: 任务头部 %s vs README §4（任务, 里程碑）%s"
                % (ac, sorted(head_reval), sorted(readme_reval))
            )
    check(
        "todo: 任务头部 AC 声明与 README §4 / milestones §3 一致（首次与复验）",
        head_ok,
    )

    check(
        "todo: todo 文档相对链接与标题锚点无死链",
        not link_dead,
        "死链 %s" % link_dead[:5],
    )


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

    # ---- ADR 索引状态列与各 ADR 属性表状态一致 ----
    index_status = parse_adr_index_status(adr_index)
    adr_status = {}
    for f in adr_files:
        m = re.search(r"ADR-(\d{4})", f)
        if m:
            adr_status[m.group(1)] = parse_adr_status(read("docs/adr/" + f))
    status_mismatch = []
    for num in sorted(adr_status):
        idx = index_status.get(num, "")
        if adr_status[num] != idx:
            status_mismatch.append(
                "ADR-%s: 索引 %r vs 属性表 %r" % (num, idx, adr_status[num])
            )
    index_missing = sorted(set(index_status) - set(adr_status))
    check(
        "ADR 索引状态列与各 ADR 属性表状态一致（16 份逐一对齐）",
        not status_mismatch and not index_missing and len(adr_status) == 16,
        "不一致 %s；索引缺档 %s" % (status_mismatch[:5], index_missing[:5]),
    )

    # ---- accepted ADR 的 §9 决策五要素齐备 ----
    sec9_labels = ["**选择**", "**理由**", "**被否决方案**", "**决策人**", "**日期**"]
    sec9_bad = []
    for f in adr_files:
        num = re.search(r"ADR-(\d{4})", f).group(1)
        if adr_status.get(num) != "accepted":
            continue
        sec9 = section(read("docs/adr/" + f), r"^## 9\. 决策", r"\n## ")
        missing = [lab for lab in sec9_labels if lab not in sec9]
        if not sec9.strip() or missing:
            sec9_bad.append("%s 缺 %s" % (f, missing))
    check(
        "accepted ADR 的 §9 决策五要素齐备（选择/理由/被否决方案/决策人/日期）",
        not sec9_bad,
        "问题 %s" % sec9_bad[:5],
    )

    # ---- SRS §17.2 与根 README 的 ADR 状态表述与索引一致 ----
    all_proposed_claims = [
        "状态一律 `proposed`",
        "（状态 `proposed`）",
        "ADR 全部为 `proposed`",
        "全部 proposed",
    ]
    srs_172_status_ok = (
        "accepted" in srs_172
        and "proposed" in srs_172
        and not any(c in srs_172 for c in all_proposed_claims)
    )
    readme_status_ok = (
        "accepted" in readme
        and "proposed" in readme
        and not any(c in readme for c in all_proposed_claims)
    )
    check(
        "SRS §17.2 ADR 状态表述与索引一致（不再声称全部 proposed）",
        srs_172_status_ok,
    )
    check(
        "根 README ADR 状态表述与索引一致（不再声称全部 proposed）",
        readme_status_ok,
    )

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

    # ---- todo/ 任务文档体系校验（Issue #4，只增不改）----
    check_todo(ms)

    # ---- 汇总 ----
    total = len(checks)
    failed = [c for c in checks if not c[1]]
    for name, ok, detail in checks:
        print(("[PASS] " if ok else "[FAIL] ") + name + (("  -> " + detail) if detail and not ok else ""))
    print("\n合计 %d 项：通过 %d，失败 %d" % (total, total - len(failed), len(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())