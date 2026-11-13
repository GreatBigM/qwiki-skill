#!/usr/bin/env python3
"""qwiki 投影同步 —— 把 INDEX 从「手写副本」变成卡片集的派生物。

用法:  python3 qwiki-sync.py [知识库根目录]           # 预览（只读，什么都不改）
       python3 qwiki-sync.py [知识库根目录] --write  # 落盘
       python3 qwiki-sync.py [知识库根目录] --write --strict  # 需人判 > 0 时退出码 2

为什么有这个脚本（SCHEMA §INDEX 登记规则 + §知识生命周期）：
  投影侧由人维护必然漂移——改一张卡要同步 INDEX 两列、退役一张卡还要同步墓碑和
  YAML 三元组，规模一大漏一处是必然而非意外。本脚本把**投影侧全部变成生成物**：
    ① INDEX 四列（标题 / 总结 / 文件 / 分类）+ 补登记，新卡插段首；
    ② 退役卡的墓碑 `> 状态：`（从聚合卡 `## 演化账` 推）；
    ③ 退役卡的 YAML 三件套 `status: retired` / `retired` / `superseded-by`。
  人只写卡和账，其余由卡片与账推出来。**知识身一个字不动**——工具只碰投影槽位。

投影口径（v2.14.0 起，两处同串而不是三处）：
  - 标题列 ← 卡片 YAML `title`
  - 总结列 ← 正文 `>` 引文块的**首行**（一句话结论，≤80 字符）
  - 文件列 ← canonical key（省略 `projects/` 前缀）
  - YAML `summary`（可多行的长摘要）**不参与投影**：它与 `>` 首行是两种用途，
    不要求逐字相同——此前「三处同串」对按实际习惯写成的二十多张卡全是误报。

不修（要人判，只报告）：
  - `>` 首行超过 80 字符（压句子不能机断）
  - 卡片没有 `>` 引文块，或首行是出处/状态（结论要人写）
  - 标题/总结含 `|`（会撑破表格；改写后再同步）
  - INDEX 行指向不存在的文件（改名残留，删不删由人定）

只读自检仍在 qwiki-check.py；本脚本复用它的解析函数，避免口径两处实现。

`--strict`：把「需人判」升级成非零退出码（2）——CI 与批处理里，打印了却 exit 0 等于没报。
"""
import importlib.util
import os
import re
import sys
from pathlib import Path


def _load_checker():
    """复用 qwiki-check.py 的解析口径。"""
    path = Path(__file__).with_name("qwiki-check.py")
    spec = importlib.util.spec_from_file_location("qwiki_check", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


qc = _load_checker()
MAX_SUMMARY = qc.MAX_SUMMARY


def row_line(title, summary, key, facets=""):
    return f"| {title} | {summary} | {key} | {facets} |"


def facets_of(fm):
    """卡片 tags → INDEX 的分类列（项目/模块/类型）。三面缺一就留空位，不猜。"""
    tags = _tags(fm)
    proj = next((t.split("/", 1)[1] for t in tags if t.startswith("项目/")), "")
    mod = next((t.split("/", 1)[1] for t in tags if t.startswith("模块/")), "")
    typ = next((t.split("/", 1)[1] for t in tags if t.startswith("类型/")), "")
    return "/".join([proj or "-", mod or "-", typ or "-"])


def _tags(fm):
    raw = qc.fm_field(fm, "tags")
    inner = qc.re.search(r"\[(.*?)\]", raw or "")
    return [t.strip() for t in (inner.group(1) if inner else "").split(",") if t.strip()]


def canonical_key(rel):
    return rel[len("projects/"):] if rel.startswith("projects/") else rel





def is_table_row(line):
    return line.startswith("|") and ".md" in line and not set(line.strip()) <= set("|-: ")


IDX_HEAD = "| 标题 | 总结 | 文件 | 分类 |"
IDX_SEP = "|------|------|------|------|"


def ledger_facts(root, cards):
    """全库演化账 → {slug: 最新一条退役事实}。**唯一权威在聚合卡的账里**。"""
    facts = {}
    for rel in cards:
        body = qc.split(open(os.path.join(root, rel), encoding="utf-8").read())[1]
        _, led = qc.split_ledger(body)
        if led is None:
            continue
        hub = os.path.splitext(os.path.basename(rel))[0]
        for cells in qc.parse_ledger_rows(led):
            if len(cells) != 5:
                continue
            date, event, who, why, dest = cells
            if event == "改判" or who == "本卡":
                continue
            for slug in qc.LEDGER_CELL_SLUG_RE.findall(who):
                old = facts.get(slug)
                if old is None or date >= old["date"]:
                    facts[slug] = {"date": date, "event": event, "reason": why,
                                   "dest": dest, "hub": hub}
    return facts


def target_of(fact, slugs):
    """去处的 slug：优先取「去向」里能解析到的，退回归属的聚合卡。"""
    cand = [x for x in qc.LEDGER_CELL_SLUG_RE.findall(fact["dest"]) if x in slugs]
    return cand[0] if cand else fact["hub"]


def set_fm_fields(head, fields):
    """把结构化字段写进 YAML 头（有则改、无则追加），其它键与顺序不动。"""
    m = qc.FM_RE.match(head)
    if not m:
        return head, False
    fm, changed = m.group(1).split("\n"), False
    for k, v in fields.items():
        idx = next((i for i, l in enumerate(fm) if re.match(rf"^{re.escape(k)}\s*:", l)), None)
        line = f"{k}: {v}"
        if idx is None:
            fm.append(line)
            changed = True
        elif fm[idx].strip() != line:
            fm[idx] = line
            changed = True
    return (("---\n" + "\n".join(fm) + "\n---\n"), True) if changed else (head, False)


def tombstone(fact, slugs):
    """一条退役事实 → 管理头状态行（人读的一面）。"""
    d = fact["date"]
    target = target_of(fact, slugs)
    if fact["event"] == "退役":
        head = f"已退役（{d}）"
    elif fact["event"] == "并入":
        head = f"已并入 [[{target}]]（{d}）"
    else:
        head = f"已被 [[{target}]] 取代（{d}）"
    why = fact["reason"].strip()
    return f"> 状态：{head}" + (f"——{why}" if why else "")


def set_status(body, line):
    """把状态行放进 H1 后的 `>` 块：已有则替换，没有则插在结论行之后（结论仍占首行，INDEX 投影不变）。"""
    lines = body.split("\n")
    h1 = next((i for i, l in enumerate(lines) if l.startswith("# ")), None)
    if h1 is None:
        return body, False
    stop = next((i for i, l in enumerate(lines) if i > h1 and l.startswith("## ")), len(lines))
    blk = [i for i in range(h1 + 1, stop) if lines[i].startswith(">")]
    if not blk:
        return body, False
    old = next((i for i in blk if "状态：" in lines[i] or "状态:" in lines[i]), None)
    if old is not None:
        if lines[old].rstrip() == line:
            return body, False
        lines[old] = line
        return "\n".join(lines), True
    lines[blk[0] + 1:blk[0] + 1] = [">", line]
    return "\n".join(lines), True


def plan_tombstones(root, cards):
    """算要把哪些墓碑写进管理头（只算不写，预览模式也能报）。"""
    slugs = {os.path.splitext(os.path.basename(r))[0] for r in cards}
    facts = ledger_facts(root, cards)
    plan = []
    for rel in cards:
        f = facts.get(os.path.splitext(os.path.basename(rel))[0])
        if not f:
            continue
        path = os.path.join(root, rel)
        text = open(path, encoding="utf-8").read()
        m = qc.FM_RE.match(text)
        head, body = (text[:m.end()], text[m.end():]) if m else ("", text)
        line = tombstone(f, slugs)
        new_body, ch1 = set_status(body, line)
        fields = {"status": "retired", "retired": f["date"]}
        if f["event"] != "退役":
            fields["superseded-by"] = target_of(f, slugs)
        new_head, ch2 = set_fm_fields(head, fields)
        if ch1 or ch2:
            plan.append((rel, path, new_head + new_body, line))
    return plan


def main(argv):
    root = os.path.expanduser(next((a for a in argv if not a.startswith("-")), "~/qwiki"))
    write = "--write" in argv
    strict = "--strict" in argv
    if not os.path.isdir(root):
        print(f"x 不是目录: {root}")
        return 1

    cards = qc.card_files(root)
    pd = os.path.join(root, "projects")
    projects = {d for d in os.listdir(pd) if os.path.isdir(os.path.join(pd, d))} if os.path.isdir(pd) else set()

    ident, manual, unsafe = {}, [], set()
    for rel in cards:
        fm, body = qc.split(open(os.path.join(root, rel), encoding="utf-8").read())
        title, summary = qc.fm_field(fm, "title"), qc.summary_line(body)
        if not title:
            manual.append(f"{rel}: YAML 缺 `title`，标题列无法生成")
        if not summary:
            manual.append(f"{rel}: 没有 `>` 引文块，总结列无法生成")
        elif len(summary) > MAX_SUMMARY:
            manual.append(f"{rel}: `>` 首行 {len(summary)} 字符（>{MAX_SUMMARY}），需人压句")
        elif qc.PROV_RE.match(summary):
            manual.append(f"{rel}: `>` 首行是出处/状态（不是结论），先把一句话结论写到首行")
        if "|" in (title or "") or "|" in (summary or ""):
            unsafe.add(rel)
            manual.append(f"{rel}: title/总结含 `|`，会撑破表格；改写后再同步")
        ident[rel] = (title, summary or "", facets_of(fm))

    index_path = os.path.join(root, "INDEX.md")
    if not os.path.exists(index_path):
        print(f"x 缺 INDEX.md: {index_path}")
        return 1
    lines = open(index_path, encoding="utf-8").read().split("\n")
    out, seen, stat = [], set(), {"title": 0, "summary": 0, "path": 0, "facets": 0}
    dropped, dead = [], []

    for line in lines:
        if not is_table_row(line):
            out.append(line)
            continue
        cells = [x.strip() for x in line.strip().strip("|").split("|")]
        if len(cells) < 3:
            out.append(line)
            continue
        title, summary, path = cells[0], cells[1], cells[2]
        m = re.search(r"[^\s|`]+\.md", path)
        rel = qc.resolve(root, m.group(0)) if m else None
        if rel is None or rel not in ident:
            dead.append(f"INDEX 行未匹配到卡片（保留原样）：{path[:60]}")
            out.append(line)
            continue
        if rel in seen:
            dropped.append(f"重复行删除：{canonical_key(rel)}")
            continue
        seen.add(rel)
        if rel in unsafe:
            out.append(line)
            continue
        new_title, new_summary, new_facets = ident[rel]
        new_title = new_title or title
        if not new_summary or qc.PROV_RE.match(new_summary):
            new_summary = summary
        new_key = canonical_key(rel)
        stat["title"] += title != new_title
        stat["summary"] += summary != new_summary
        stat["path"] += (m.group(0) if m else path) != new_key
        old_facets = cells[3] if len(cells) > 3 else ""
        stat["facets"] += old_facets != new_facets
        out.append(row_line(new_title, new_summary, new_key, new_facets))

    added = []
    for rel in cards:
        if rel in seen:
            continue
        section = qc.section_of(rel, projects)
        title, summary, _ = ident[rel]
        if rel in unsafe or (summary and qc.PROV_RE.match(summary)):
            manual.append(f"{rel}: 有卡但 INDEX 无登记行；总结不可用（含 `|` 或首行是出处），未自动补")
            continue
        if not section or not title or not summary:
            manual.append(f"{rel}: 有卡但 INDEX 无登记行，且无法自动补（段头/标题/摘要缺失）")
            continue
        head = f"## {section}"
        start = next((i for i, l in enumerate(out) if l.rstrip() == head), None)
        if start is None:
            manual.append(f"{rel}: 有卡但 INDEX 无 `{head}` 段，无法插入")
            continue
        end = next((i for i in range(start + 1, len(out)) if out[i].startswith("## ")), len(out))
        row = row_line(title, summary, canonical_key(rel), ident[rel][2])
        sep = next((i for i in range(start + 1, end) if out[i].startswith("|---")), None)
        if sep is not None:
            out.insert(sep + 1, row)          # 新卡插段首（SCHEMA §INDEX 登记规则）
        else:
            out[start + 1:start + 1] = ["", IDX_HEAD, IDX_SEP, row]
        added.append(f"补登记：{canonical_key(rel)} → ## {section}")

    # 旧三列表 → 四列（表头 / 分隔行 / 数据行一起补，避免一张表两种形状）
    fixed = []
    for ln in out:
        pipes = ln.count("|")
        if ln.startswith("|") and "标题" in ln and pipes == 4:
            ln = "| 标题 | 总结 | 文件 | 分类 |"
        elif ln.startswith("|") and set(ln.strip()) <= set("|-: ") and pipes == 4:
            ln = "|------|------|------|------|"
        elif ln.startswith("|") and ".md" in ln and pipes == 4:
            ln = ln.rstrip().rstrip("|").rstrip() + " | - |"
        fixed.append(ln)
    out = fixed

    print(f"qwiki 投影同步：{root}")
    print(f"  卡片 {len(cards)} 张 ｜ INDEX {len(qc.index_rows(root))} 行 ｜ "
          f"模式 {'写入' if write else '预览（加 --write 落盘）'}\n")
    print(f"  标题列修正 {stat['title']} ｜ 总结列修正 {stat['summary']} ｜ "
          f"文件列归一 {stat['path']} ｜ 分类列修正 {stat['facets']}")
    tplan = plan_tombstones(root, cards)
    print(f"  补登记 {len(added)} ｜ 墓碑生成 {len(tplan)} ｜ 重复行删除 {len(dropped)} ｜ "
          f"需人判 {len(manual)}")
    for rel, _, _, line in tplan:
        print(f"      · {rel}: {line}")
    for group in (added, dropped, dead, manual):
        for item in group:
            print(f"      · {item}")

    if not write:
        print("\n预览模式，未改任何文件。")
    else:
        for _, path, content, _ in tplan:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(content)
            os.replace(tmp, path)
        tmp = index_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write("\n".join(out))
        os.replace(tmp, index_path)
        print("\n✅ 已写入 INDEX.md")
    if strict and manual:
        print(f"✗ --strict：{len(manual)} 项需人判 → 退出码 2")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
