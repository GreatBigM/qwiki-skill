#!/usr/bin/env python3
"""qwiki 检索 —— 只读 INDEX + `rg` 扫正文，按面过滤、按字段加权排序。

用法:
  python3 qwiki-search.py [知识库根] <关键词...>          # 默认 ~/qwiki，取前 10 条
  python3 qwiki-search.py <库根> <关键词...> --limit 5
  python3 qwiki-search.py <库根> --project <项目>          # 只按面过滤（可不给关键词）
  python3 qwiki-search.py <库根> --module <模块> --type <类型>
  python3 qwiki-search.py <库根> --from <卡>              # 从卡出发：聚合卡/同组/直链/账/跨线
  python3 qwiki-search.py <库根> <关键词...> --json        # 机器可读（给 agent 用）
  python3 qwiki-search.py <库根> --maps                    # 列出全库聚合卡（按段分组，附子卡数）
  python3 qwiki-search.py <库根> --stats                   # 规模与依赖现状

数据来源只有两样，都在库里、都可删可重建：
  1. **INDEX.md**（四列：标题 / 总结 / 文件 / 分类）—— 面过滤与标题/结论匹配；
  2. **`rg` 扫正文** —— 关键词不在标题/结论里时的召回。

不需要数据库：当初要它，是为了「全库 df 统计」与「正文倒排」；现在前者由**关键词分级**
（关键词1 宽 / 关键词2 窄，作者已写死）替代，后者由 rg 承担（万卡库几十毫秒）。

排序口径：标题命中 > 结论命中 > 正文命中；同字段内按词频微调。
**检索只做定位**（返回路径 + 一行结论），读卡才是取知识。
"""
import json
import math
import os
import re
import shutil
import subprocess
import sys
from collections import Counter

INDEX_NAME = "INDEX.md"
CJK_RUN = re.compile(r"[\u4e00-\u9fff]+|[a-z0-9_]+")
FIELD_WEIGHT = {"title": 6.0, "summary": 5.0, "body": 2.0}


def tokens(text):
    """中文二元组 + 单字；ASCII 词小写。与写卡时的口径一致。"""
    out = []
    for run in CJK_RUN.findall((text or "").lower()):
        if re.match(r"[\u4e00-\u9fff]", run):
            if len(run) == 1:
                out.append(run)
            else:
                out.extend(run[i:i + 2] for i in range(len(run) - 1))
        else:
            out.append(run)
    return out


def load_index(root):
    """解析 INDEX 四列；分类列形如 `<项目>/<模块>/<类型>`（缺失位写作 `-`）。"""
    path = os.path.join(root, INDEX_NAME)
    rows, section = [], None
    for ln, line in enumerate(open(path, encoding="utf-8"), 1):
        m = re.match(r"^##\s+(\S.*?)\s*$", line)
        if m:
            section = m.group(1)
            continue
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 3 or cells[0] in ("标题", "") or set(cells[0]) <= set("-: "):
            continue
        m2 = re.search(r"[^\s|`]+\.md", cells[2])
        if not m2:
            continue
        key = m2.group(0)
        path = key if key.startswith(("personal/", "projects/")) else ("projects/" + key)
        rows.append({"line": ln, "section": section, "title": cells[0], "summary": cells[1],
                     "key": key, "path": path, "facets": cells[3] if len(cells) > 3 else ""})
    return rows


def keyword_facet_hint(facets):
    """关键词没有进 INDEX（那是卡片里的信息），按面筛不到——直接说清楚，别给空结果。"""
    kw = [f for f in facets if f.split("/", 1)[0].startswith("关键词")]
    return kw


def match_facets(row, facets):
    """facets 形如 ['项目/<x>', '模块/<y>']；与分类列逐位比对。"""
    if not facets:
        return True
    parts = (row["facets"] or "-/-/-").split("/")
    parts += ["-"] * (3 - len(parts))
    slot = {"项目": parts[0], "模块": parts[1], "类型": parts[2]}
    for f in facets:
        prefix, _, value = f.partition("/")
        if prefix in slot:
            if slot[prefix] != value:
                return False
        elif value and value not in row["facets"]:
            return False
    return True


def body_hits(root, query):
    """正文召回：rg 优先；没有 rg 就退回 Python 扫（慢但正确）。返回相对路径集合。"""
    terms = [t for t in query.split() if t]
    if not terms:
        return set()
    if shutil.which("rg"):
        cmd = ["rg", "-l", "-i", "-F", "--no-messages", "--glob", "*.md", root]
        for t in terms:
            cmd += ["-e", t]
        out = subprocess.run(cmd, capture_output=True, text=True).stdout
        return {os.path.relpath(p, root) for p in out.splitlines() if p.strip()}
    hits = set()
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in ("resource", "scripts", ".git")]
        for f in fn:
            if not f.endswith(".md"):
                continue
            p = os.path.join(dp, f)
            text = open(p, encoding="utf-8", errors="ignore").read().lower()
            if any(t.lower() in text for t in terms):
                hits.add(os.path.relpath(p, root))
    return hits


def score_row(row, q_tokens, phrase, in_body):
    score = 0.0
    for field in ("title", "summary"):
        text = (row[field] or "").lower()
        counter = Counter(tokens(text))
        for tok in q_tokens:
            n = counter.get(tok)
            if n:
                score += FIELD_WEIGHT[field] * (1 + math.log(n))
        if phrase and phrase in text:
            score += FIELD_WEIGHT[field] * 2
    if in_body:
        score += FIELD_WEIGHT["body"]
    return score


def _checker():
    """复用 qwiki-check.py 的解析口径（呈现判定只有一处实现）。"""
    import importlib.util
    here = os.path.dirname(os.path.abspath(__file__))
    spec = importlib.util.spec_from_file_location("qwiki_check", os.path.join(here, "qwiki-check.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def maps_of(root):
    """{卡 slug: [聚合卡 slug...]} —— 反向导航：这张卡挂在哪几张聚合卡上。

    组成**单向**（聚合卡 → 卡），所以反向由这里反推，卡里不写回链。
    """
    try:
        qc = _checker()
    except Exception:
        return {}
    out = {}
    for rel in qc.card_files(root):
        try:
            text = open(os.path.join(root, rel), encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        _, body = qc.split(text)
        if not qc.is_aggregate(body):
            continue
        head = re.split(r"(?m)^##\s*相关\s*$", qc.strip_code(body), maxsplit=1)[0]
        slug = os.path.splitext(os.path.basename(rel))[0]
        for m in qc.LINK_RE.finditer(head):
            t = m.group(1).strip().split("/")[-1]
            bucket = out.setdefault(t, [])
            if slug not in bucket:
                bucket.append(slug)
    return out


def find_card(root, slug):
    """slug → (相对路径, 相近候选)。"""
    try:
        qc = _checker()
    except Exception:
        return None, []
    cards = qc.card_files(root)
    exact = [c for c in cards if os.path.splitext(os.path.basename(c))[0] == slug]
    if exact:
        return exact[0], []
    near = [os.path.splitext(os.path.basename(c))[0] for c in cards if slug in c]
    return None, near


def expand_from(root, slug):
    """从一张卡出发扩大边界：L1 直链 / L2 聚合卡与同组 / L3 演化账 / L4 跨线。

    组织面只做**单向**（聚合卡列卡），所以这里的归属是反查出来的，不是卡里写的；
    卡里那行回链只是给人读的导航提示。
    """
    qc = _checker()
    rel, near = find_card(root, slug)
    if rel is None:
        return {"error": f"找不到卡：{slug}", "near": near}
    cards = qc.card_files(root)
    by_slug = {os.path.splitext(os.path.basename(c))[0]: c for c in cards}
    text = open(os.path.join(root, rel), encoding="utf-8", errors="replace").read()
    fm, body = qc.split(text)

    maps = maps_of(root).get(slug, [])
    parts = re.split(r"(?m)^##\s*相关\s*$", qc.strip_code(body), maxsplit=1)
    links = [x.strip().split("/")[-1] for x in qc.LINK_RE.findall(parts[1])] if len(parts) > 1 else []
    direct = [x for x in links if x != slug and x not in maps]

    groups, cross, ledger = [], [], []
    for mp in maps:
        mrel = by_slug.get(mp)
        if not mrel:
            continue
        mbody = qc.split(open(os.path.join(root, mrel), encoding="utf-8", errors="replace").read())[1]
        mparts = re.split(r"(?m)^##\s*相关\s*$", qc.strip_code(mbody), maxsplit=1)
        head = ""
        for line in mparts[0].split("\n"):
            if line.startswith("## "):
                head = line[3:].strip()
            if f"[[{slug}]]" not in line:
                continue
            sibs = [x.strip().split("/")[-1] for x in qc.LINK_RE.findall(line)]
            label = head
            if line.startswith("|"):
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                if cells:
                    label = f"{head} / {cells[0]}" if head else cells[0]
            sibs = [x for x in sibs if x != slug]
            if not sibs:          # 只在正文里被提一句（不是成员），不算同组
                continue
            groups.append({"map": mp,
                           "group": re.sub(r"[*`]", "", label) or "（无小标题）",
                           "siblings": sibs})
        if len(mparts) > 1:
            for x in qc.LINK_RE.findall(mparts[1]):
                t = x.strip().split("/")[-1]
                trel = by_slug.get(t)
                if not trel or t in maps or t == slug or t in cross or t in direct:
                    continue
                tbody = qc.split(open(os.path.join(root, trel), encoding="utf-8",
                                      errors="replace").read())[1]
                if qc.is_aggregate(tbody):
                    cross.append(t)
    for other in cards:
        obody = qc.split(open(os.path.join(root, other), encoding="utf-8",
                              errors="replace").read())[1]
        _, led = qc.split_ledger(obody)
        if not led:
            continue
        owner = os.path.splitext(os.path.basename(other))[0]
        for cells in qc.parse_ledger_rows(led):
            if len(cells) != 5:
                continue
            hit = slug in cells[2] or slug in cells[4]
            if not hit and owner == slug and "本卡" in cells[4]:
                hit = True          # 「并入本卡」＝接收方就是账主
            if hit:
                ledger.append({"map": owner, "date": cells[0], "event": cells[1],
                               "card": cells[2].strip("`"), "reason": cells[3],
                               "dest": cells[4]})

    status = ""
    m = re.search(r"(?m)^>.*?状态.*$", qc.strip_fences(body))
    if m:
        status = re.sub(r"^>\s*", "", m.group(0)).strip()
    return {"path": rel, "title": (qc.fm_field(fm, "title") or "").strip(),
            "summary": qc.summary_line(body) or "", "status": status,
            "aggregates": maps, "direct": direct,
            "groups": groups, "ledger": ledger, "cross": cross}


def list_aggregates(root):
    """全库聚合卡清单（按 INDEX 段分组，附子卡数）——「这个项目有哪些入口」的入口。"""
    try:
        qc = _checker()
    except Exception:
        return {}
    meta = {}
    for rel in qc.card_files(root):
        try:
            text = open(os.path.join(root, rel), encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        fm, body = qc.split(text)
        if not qc.is_aggregate(body):
            continue
        head = re.split(r"(?m)^##\s*相关\s*$", qc.strip_code(body), maxsplit=1)[0]
        kids = {m.group(1).strip().split("/")[-1] for m in qc.LINK_RE.finditer(head)}
        meta[os.path.splitext(os.path.basename(rel))[0]] = {
            "path": rel,
            "title": (qc.fm_field(fm, "title") or "").strip(),
            "children": len(kids - {os.path.splitext(os.path.basename(rel))[0]}),
        }
    grouped = {}
    for row in load_index(root):
        slug = os.path.splitext(os.path.basename(row["key"]))[0]
        if slug in meta:
            grouped.setdefault(row["section"], []).append(slug)
    return {"total_cards": len(qc.card_files(root)), "groups": grouped, "meta": meta}


def main(argv):
    flags, words, root, limit, facets = set(), [], None, 10, []
    from_slug = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--limit" and i + 1 < len(argv):
            limit = int(argv[i + 1]); i += 2; continue
        if a == "--from" and i + 1 < len(argv):
            from_slug = argv[i + 1]; i += 2; continue
        if a.startswith("--from="):
            from_slug = a.split("=", 1)[1]; i += 1; continue
        if a in ("--tag", "--project", "--module", "--type") and i + 1 < len(argv):
            value = argv[i + 1]
            prefix = {"--project": "项目", "--module": "模块", "--type": "类型"}.get(a)
            facets.append(value if prefix is None else f"{prefix}/{value}")
            i += 2; continue
        if a.startswith("-"):
            flags.add(a); i += 1; continue
        if root is None and os.path.isdir(os.path.expanduser(a)):
            root = a; i += 1; continue
        words.append(a); i += 1
    root = os.path.expanduser(root or "~/qwiki")
    if not os.path.isdir(root):
        print(f"x 不是目录：{root}")
        return 1
    index_path = os.path.join(root, INDEX_NAME)
    if not os.path.exists(index_path):
        print(f"x 缺 INDEX.md：{index_path}（先跑 qwiki-sync.py --write）")
        return 1

    rows = load_index(root)
    if "--stats" in flags:
        size = os.path.getsize(index_path)
        print(f"qwiki 检索面：{root}")
        print(f"  INDEX {len(rows)} 行 ｜ {size / 1024:.0f} KB ｜ "
              f"正文召回 {'rg' if shutil.which('rg') else 'Python 扫描（无 rg，慢）'}")
        return 0

    if from_slug:
        data = expand_from(root, from_slug)
        if "error" in data:
            print(f"x {data['error']}")
            if data["near"]:
                print("  相近：" + " · ".join(data["near"][:6]))
            return 1
        if "--json" in flags:
            print(json.dumps(data, ensure_ascii=False, indent=2))
            return 0
        print(f"qwiki 展开：{data['path']}")
        print(f"  卡   {data['title']}")
        if data["summary"]:
            print(f"       {data['summary'][:90]}")
        if data.get("status"):
            txt = re.sub(r"^状态\s*[:：]\s*", "", data["status"])
            print(f"  状态 {txt[:80]}")
        if data["aggregates"]:
            print(f"  聚合卡 {' · '.join(data['aggregates'])}")
        elif data["ledger"]:
            print("  聚合卡 —（已退出当前态区，见下方账）")
        else:
            print("  聚合卡 —（散挂，从未来过任何聚合卡上）")
        for g in data["groups"]:
            print(f"  同组 [{g['map']}] {g['group']}")
            if g["siblings"]:
                print(f"       {' · '.join(g['siblings'])}")
        if data["direct"]:
            print(f"  直链 {' · '.join(data['direct'])}")
        if data["ledger"]:
            for r in data["ledger"]:
                print(f"  账   {r['date']} {r['event']} {r['card']} → {r['dest'].strip('`')}"
                      f"（{r['reason'][:40]}）")
        else:
            print("  账   —（无前身，也未被取代）")
        if data["cross"]:
            print(f"  跨线 {' · '.join(data['cross'])}")
        return 0

    if "--maps" in flags:
        data = list_aggregates(root)
        if "--json" in flags:
            print(json.dumps(data, ensure_ascii=False, indent=2))
            return 0
        meta, groups = data["meta"], data["groups"]
        print(f"qwiki 聚合卡：{root}")
        print(f"  {len(meta)} 张聚合卡 ／ {data['total_cards']} 张卡\n")
        for sec, slugs in groups.items():
            print(f"  {sec}")
            for slug in slugs:
                m = meta[slug]
                print(f"    {slug:<34s} {m['children']:>3d} 子卡   {m['title'][:34]}")
        return 0

    query = " ".join(words).strip()
    if not query and not facets:
        print("用法：qwiki-search.py [库根] <关键词...> [--project x] [--module x] [--type x] "
              "[--tag 标签] [--from <卡>] [--maps] [--limit N] [--json] [--stats]")
        return 1

    kw_only = keyword_facet_hint(facets)
    if kw_only and not words:
        print(f"x {'、'.join(kw_only)} 是关键词，不进 INDEX 的面列 —— "
              "把它当查询词用（标题/结论/正文都会匹配），或改用 --project/--module/--type")
        return 1
    facets = [f for f in facets if f not in kw_only]
    pool = [r for r in rows if match_facets(r, facets)]
    body = body_hits(root, query) if query else set()
    q_tokens = tokens(query)
    phrase = query.lower().strip()
    scored = []
    for r in pool:
        in_body = r["path"] in body or r["key"] in body
        s = score_row(r, q_tokens, phrase, in_body) if query else 0.0
        if query and not s:
            continue
        scored.append((s, r, in_body))
    scored.sort(key=lambda x: -x[0])
    maps = maps_of(root) if scored else {}

    if "--json" in flags:
        print(json.dumps({
            "query": query,
            "facets": facets,
            "results": [{"path": r["path"], "title": r["title"], "summary": r["summary"],
                         "facets": r["facets"], "score": round(s, 1), "body": b,
                         "aggregates": maps.get(os.path.splitext(os.path.basename(r["path"]))[0], [])}
                        for s, r, b in scored[:limit]],
        }, ensure_ascii=False, indent=2))
        return 0

    print(f"qwiki 检索：{query or '（仅按面过滤）'}"
          + (f" ［{' '.join(facets)}］" if facets else "")
          + f"（INDEX {len(rows)} 行 → 候选 {len(pool)}）\n")
    if not scored:
        print("  没有命中。换个说法，或确认这张知识还没入库。")
        return 0
    for n, (s, r, b) in enumerate(scored[:limit], 1):
        print(f"  {n}. {r['path']}   [{s:.1f}]" + ("  ·正文命中" if b else ""))
        print(f"     {r['title']}")
        mp = maps.get(os.path.splitext(os.path.basename(r["path"]))[0])
        if mp:
            print(f"     聚合卡：{' · '.join(mp)}")
        if r["summary"]:
            print(f"     > {r['summary'][:90]}")
        if r["facets"] and r["facets"] != "-/-/-":
            print(f"     面：{r['facets']}")
    print("\n下一步：读命中的那张卡；要沿关系走，看它的 `## 相关`。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
