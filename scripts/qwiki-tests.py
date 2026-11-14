#!/usr/bin/env python3
"""qwiki 核心测试 —— 把 check / sync 的守卫边界钉成断言（守卫一条用例）。

用法:  python3 qwiki-tests.py            # 全部跑一遍
       python3 qwiki-tests.py -v         # 附带每条用例的实际输出
退出码: 0 = 全过；1 = 有失败

为什么不用「文本 golden」：
  check / sync 的输出里带绝对路径与计数，逐字 golden 每换一台机器就红。这里断言的是
  **可判定的口径**——退出码、报错串（用户看到的那句话）、落盘后的文件内容。口径变了
  用例就该红，路径变了不该。

本文件同时是「红线」的守门人：**INDEX 入口错 → 退出码 1；规格项 → 退出码 0**。
谁以后把规格接进入口错误（或反过来），用例立刻红。

覆盖：
  基线全绿 / 缺 `>` 引言行 / 出处首行 / 空段补表头 / `|` 拒绝写表 / 段头错位 / 表体断裂 /
  PyYAML 缺库 / 幂等 / H1≠title / 出处行不覆盖总结 / `--all` / `sync --strict` /
  死链 / 漏登记 / 规格不红（含 --strict）/ 账本三态（入账 → 存量 → 销账）

接进发布闸门：`scripts/hooks/pre-push` 第一步就验它（守卫坏了，后面的"通过"不作数）。
"""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECK = HERE / "qwiki-check.py"
SYNC = HERE / "qwiki-sync.py"
SEARCH = HERE / "qwiki-search.py"
PY = sys.executable

CARD = """---
title: {title}
date: 2026-10-22
tags: {tags}
---

# {h1}

{body}
"""

GOOD_BODY = "> 结论\n\n> 依据：fixture\n\n正文一行（知识身非空）。\n"
FACET_TAGS = "[项目/personal, 模块/wifi, 关键词1/甲, 关键词2/乙]"   # 合规的三面标签

INDEX_HEAD = "| 标题 | 总结 | 文件 | 分类 |\n|------|------|------|------|"


def card(title="卡片标题", h1=None, body=GOOD_BODY, tags="[]"):
    return CARD.format(title=title, h1=h1 or title, body=body, tags=tags)


def index(rows, section="personal"):
    """三列旧格式的 fixture 自动补上第四列（分类），避免每处手写。"""
    def _pad(r):
        if r.count("|") >= 5 or set(r.strip()) <= set("|-: "):
            return r          # 已经是四列，或本就是分隔行
        return r.rstrip().rstrip("|").rstrip() + " | -/-/- |"
    padded = [_pad(r) for r in rows]
    return f"## {section}\n\n{INDEX_HEAD}\n" + "\n".join(padded) + "\n"


def make_kb(tmp, cards, index_text):
    root = Path(tmp)
    for rel, text in cards.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (root / "INDEX.md").write_text(index_text, encoding="utf-8")
    return root


def run(script, root, *args, flags=()):
    proc = subprocess.run([PY, *flags, str(script), str(root), *args],
                          capture_output=True, text=True)
    return proc.returncode, proc.stdout + proc.stderr


def read(root, rel="INDEX.md"):
    return (Path(root) / rel).read_text(encoding="utf-8")


# ── 用例：每个返回 (通过?, 说明) ─────────────────────────────────────

def case_version_anchor(_tmp):
    """版本锚点一致：SKILL 的 version、CHANGELOG 顶部、SCHEMA 的 Last updated 必须同版。

    这条是被咬了两口才加的：`Last updated` 是唯一没有机器校验的版本锚点，
    2.39 补过一次 v2.25→v2.38，2.44 又停在 v2.38。**靠人记的锚点一定会烂。**
    """
    root = HERE.parent
    skill = (root / "SKILL.md").read_text(encoding="utf-8")
    chg = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    sch = (root / "SCHEMA.md").read_text(encoding="utf-8")
    v_skill = re.search(r"(?m)^version:\s*(\S+)", skill)
    v_chg = re.search(r"(?m)^## (\d+\.\d+\.\d+)", chg)
    v_sch = re.search(r"Last updated:[^\n]*?v(\d+\.\d+\.\d+)", sch)
    got = (v_skill.group(1) if v_skill else None,
           v_chg.group(1) if v_chg else None,
           v_sch.group(1) if v_sch else None)
    return len(set(got)) == 1 and got[0] is not None, f"SKILL/CHANGELOG/SCHEMA = {got}"


def case_baseline(tmp):
    """基线：合规卡 + 合规 INDEX 必须可用（没有这条，后面的红都可能是"本来就红"）。"""
    root = make_kb(tmp, {"personal/card.md": card()},
                   index(["| 卡片标题 | 结论 | personal/card.md |"]))
    rc, out = run(CHECK, root)
    # 不断言「无 PyYAML 也可」以外的措辞：机器缺 PyYAML 时只影响「其他」栏
    return rc == 0 and "INDEX 入口   ✓" in out, f"rc={rc}"


def case_missing_quote(tmp):
    """缺 `>` 引言行：只算规格（不红）；sync 不得覆盖已有总结。"""
    root = make_kb(tmp, {"personal/card.md": card(body="只有正文，没有引文块。\n")},
                   index(["| 卡片标题 | 结论 | personal/card.md |"]))
    rc, out = run(CHECK, root)
    spec = rc == 0 and "不是 `>` 引言行" in out and "INDEX 入口   ✓" in out
    _, out2 = run(SYNC, root, "--write")
    kept = "| 卡片标题 | 结论 | personal/card.md |" in read(root) and "没有 `>` 引文块" in out2
    return spec and kept, f"rc={rc} / sync 保留原总结={kept}"


def case_prov_first(tmp):
    """出处首行：识别得出「首行是出处/状态」，但算规格项，不阻断。"""
    root = make_kb(tmp, {"personal/card.md": card(body="> 依据：2026-10-22 实测\n")},
                   index(["| 卡片标题 | 依据：2026-10-22 实测 | personal/card.md |"]))
    rc, out = run(CHECK, root)
    return rc == 0 and "首行是出处/状态" in out, f"rc={rc}"


def case_empty_section(tmp):
    """空段补表头：sync 往没有表的 `## personal` 里补登记，须连表头与分隔行一起补。"""
    root = make_kb(tmp, {"personal/card.md": card()}, "## personal\n")
    _, out = run(SYNC, root, "--write")
    text = read(root)
    ok = (INDEX_HEAD in text and "|------|------|------|" in text
          and "| 卡片标题 | 结论 | personal/card.md |" in text)
    rc, _ = run(CHECK, root)
    return ok and rc == 0, f"补表头={ok} / 事后体检 rc={rc}"


def case_pipe_title(tmp):
    """`|` 标题：撑破表格的行宁可不写（转人工），不许产出 4 列坏行。"""
    root = make_kb(tmp, {"personal/card.md": card(title="含|管道")},
                   index(["| 旧标题 | 结论 | personal/card.md |"]))
    before = read(root)
    _, out = run(SYNC, root, "--write")
    after = read(root)
    no_broken = after == before and len([l for l in after.split("\n")
                                         if l.startswith("|") and l.count("|") > 5]) == 0
    return no_broken and "含 `|`" in out, f"INDEX 未变={after == before}"


def case_section_mismatch(tmp):
    """段头错位（硬）：卡片在 projects/alpha 下却登记在 `## personal` → 退出码 1。"""
    root = make_kb(tmp, {"projects/alpha/card.md": card()},
                   index(["| 卡片标题 | 结论 | alpha/card.md |"], section="personal"))
    rc, out = run(CHECK, root)
    return rc == 1 and "与卡片路径不符" in out, f"rc={rc}"


def case_table_break(tmp):
    """表体断裂（硬）：数据行后再出现分隔行 → 退出码 1。"""
    rows = ["| 卡片标题 | 结论 | personal/card.md |", "|------|------|------|"]
    root = make_kb(tmp, {"personal/card.md": card()}, index(rows))
    rc, out = run(CHECK, root)
    return rc == 1 and "分隔行出现在数据行之后" in out, f"rc={rc}"


def case_yaml_skip(tmp):
    """PyYAML 缺库：标「未验证」而不是冒充通过（-S 屏蔽 site-packages）。"""
    root = make_kb(tmp, {"personal/card.md": card()},
                   index(["| 卡片标题 | 结论 | personal/card.md |"]))
    rc, out = run(CHECK, root, flags=("-S",))
    return rc == 0 and "未验证" in out, f"rc={rc}"


def case_idempotent(tmp):
    """幂等：sync --write 连跑两次，第二次 0 修正且 INDEX 逐字节不变。"""
    root = make_kb(tmp, {"personal/card.md": card()},
                   index(["| 卡片标题 | 结论 | personal/card.md |"]))
    run(SYNC, root, "--write")
    first = read(root)
    _, out2 = run(SYNC, root, "--write")
    second = read(root)
    clean = "标题列修正 0 ｜ 总结列修正 0 ｜ 文件列归一 0" in out2
    return first == second and clean, f"二次 0 修正={clean} / 字节一致={first == second}"


def case_h1_mismatch(tmp):
    """H1 ≠ title：规格项，不阻断（旧卡不该因此变红）。"""
    root = make_kb(tmp, {"personal/card.md": card(h1="另一个标题")},
                   index(["| 卡片标题 | 结论 | personal/card.md |"]))
    rc, out = run(CHECK, root)
    return rc == 0 and "正文 H1 ≠ YAML title" in out, f"rc={rc}"


def case_summary_preserved(tmp):
    """出处/状态行不覆盖总结：sync 只报告，不把 INDEX 里的旧结论换成状态行。"""
    body = "> 状态：已闭环 · 2026-10-22\n\n> 依据：fixture\n"
    root = make_kb(tmp, {"personal/card.md": card(body=body)},
                   index(["| 卡片标题 | 旧结论 | personal/card.md |"]))
    _, out = run(SYNC, root, "--write")
    kept = "| 卡片标题 | 旧结论 | personal/card.md |" in read(root)
    return kept and "首行是出处/状态" in out, f"总结保留={kept}"


def case_all_flag(tmp):
    """`--all`：默认截断并提示「另 N 条」，--all 打全量（否则大库只能另写脚本捞）。"""
    cards = {f"personal/card-{i}.md": card(title=f"卡{i}", h1=f"另一标题{i}", tags=FACET_TAGS)
             for i in range(25)}
    rows = [f"| 卡{i} | 结论 | personal/card-{i}.md | personal/wifi/- |" for i in range(25)]
    root = make_kb(tmp, cards, index(rows))
    rc, out = run(CHECK, root)
    truncated = rc == 0 and "另 5 条" in out
    rc2, out2 = run(CHECK, root, "--all")
    full = rc2 == 0 and "… 另" not in out2 and out2.count("正文 H1 ≠ YAML title") == 25
    return truncated and full, f"默认截断={truncated} / --all 全量={full}"


def case_strict(tmp):
    """`sync --strict`：需人判 > 0 时退出码 2（打印了却 exit 0，CI 等于没报）。"""
    root = make_kb(tmp, {"personal/card.md": card(body="只有正文。\n")},
                   index(["| 卡片标题 | 结论 | personal/card.md |"]))
    rc_plain, _ = run(SYNC, root, "--write")
    rc_strict, out = run(SYNC, root, "--write", "--strict")
    return rc_plain == 0 and rc_strict == 2 and "--strict" in out, \
        f"默认 rc={rc_plain} / --strict rc={rc_strict}"


def case_dead_link(tmp):
    """死链（硬）：INDEX 行指向不存在的文件 → 退出码 1，且点名文件列。"""
    root = make_kb(tmp, {"personal/card.md": card()},
                   index(["| 卡片标题 | 结论 | personal/card.md |",
                          "| 幽灵卡 | 幽灵结论 | personal/ghost.md |"]))
    rc, out = run(CHECK, root)
    return rc == 1 and "死链" in out and "ghost.md" in out, f"rc={rc}"


def case_missing_registration(tmp):
    """漏登记（硬）：卡在库里但 INDEX 没有入口 → 退出码 1（知识在但找不到）。"""
    root = make_kb(tmp, {"personal/card.md": card()}, index([]))
    rc, out = run(CHECK, root)
    return rc == 1 and "无登记行" in out, f"rc={rc}"


def case_spec_never_red(tmp):
    """规格项永不默认报红：命名违规 → rc 0；只有 --strict 才 2。"""
    root = make_kb(tmp, {"personal/Bad_Name.md": card()},
                   index(["| 卡片标题 | 结论 | personal/Bad_Name.md |"]))
    rc, out = run(CHECK, root)
    soft = rc == 0 and "规格" in out and "INDEX 入口   ✓" in out
    rc2, _ = run(CHECK, root, "--strict")
    return soft and rc2 == 2, f"默认 rc={rc} / --strict rc={rc2}"


def case_ledger(tmp):
    """账本三态：--baseline 入账 → 再体检算存量（strict 也不红）→ 修好后销账。"""
    root = make_kb(tmp, {"personal/card.md": card(h1="另一个标题", tags=FACET_TAGS)},
                   index(["| 卡片标题 | 结论 | personal/card.md | personal/wifi/- |"]))
    _, out_new = run(CHECK, root)
    new_seen = "新增 1" in out_new
    run(CHECK, root, "--baseline")
    ledger = os.path.exists(os.path.join(root, ".qwiki-maintenance.json"))
    _, out_old = run(CHECK, root)
    stock = ledger and "存量 1 ／ 新增 0" in out_old
    rc_strict, _ = run(CHECK, root, "--strict")
    (root / "personal/card.md").write_text(card(tags=FACET_TAGS), encoding="utf-8")   # 修好那张卡
    _, out_fix = run(CHECK, root, "--baseline")
    empty = '"baseline": {}' in read(root, ".qwiki-maintenance.json")
    return new_seen and stock and rc_strict == 0 and empty, \
        f"入账={new_seen}/{ledger} 存量={stock} strict rc={rc_strict} 销账={empty}"


def case_search_rank(tmp):
    """检索排序：命中的卡排第一（索引自动构建，无需预先准备）。"""
    cards = {
        "personal/alpha.md": card(title="RX 聚合为何不生效", body="> RX 聚合从未生效\n\n> 依据：fixture\n\n## 证据\n聚合分支是死代码。\n"),
        "personal/beta.md": card(title="串口烧录手册", body="> TFTP 烧录三步\n\n> 依据：fixture\n"),
    }
    rows = ["| RX 聚合为何不生效 | RX 聚合从未生效 | personal/alpha.md |",
            "| 串口烧录手册 | TFTP 烧录三步 | personal/beta.md |"]
    root = make_kb(tmp, cards, index(rows))
    rc, out = run(SEARCH, root, "RX 聚合", "--json")
    import json as _json
    data = _json.loads(out)
    first = data["results"][0]["path"] if data["results"] else None
    return rc == 0 and first == "personal/alpha.md", f"rc={rc} top={first}"


def case_search_cjk(tmp):
    """中文二元组：只出现在一张卡里的词要能命中，且不误召回全库。"""
    cards = {
        "personal/one.md": card(title="零拷贝证伪", body="> 微基准证伪零拷贝\n\n> 依据：fixture\n"),
        "personal/two.md": card(title="内存预算", body="> zram 与 swap 分离\n\n> 依据：fixture\n"),
    }
    rows = ["| 零拷贝证伪 | 微基准证伪零拷贝 | personal/one.md |",
            "| 内存预算 | zram 与 swap 分离 | personal/two.md |"]
    root = make_kb(tmp, cards, index(rows))
    rc, out = run(SEARCH, root, "零拷贝", "--json")
    import json as _json
    data = _json.loads(out)
    paths = [r["path"] for r in data["results"]]
    return rc == 0 and paths[:1] == ["personal/one.md"] and "personal/two.md" not in paths, \
        f"rc={rc} hits={paths}"


def case_search_body_only(tmp):
    """正文独有词：不在标题/结论里，也必须能被召回（靠 rg 扫正文）。"""
    body = "> 结论很短\n\n> 依据：fixture\n\n奇美拉词只在正文出现一次。\n"
    root = make_kb(tmp, {"personal/card.md": card(body=body)},
                   index(["| 卡片标题 | 结论很短 | personal/card.md |"]))
    rc, out = run(SEARCH, root, "奇美拉", "--json")
    import json as _json
    data = _json.loads(out)
    hit = [r for r in data["results"] if r["path"] == "personal/card.md"]
    return rc == 0 and bool(hit) and hit[0]["body"] is True, f"rc={rc} hits={len(data['results'])}"


def case_search_no_hit(tmp):
    """零命中：退出码 0 + 明确提示（空结果不是错误）。"""
    root = make_kb(tmp, {"personal/card.md": card()},
                   index(["| 卡片标题 | 结论 | personal/card.md |"]))
    rc, out = run(SEARCH, root, "完全不存在的词组", "--json")
    import json as _json
    data = _json.loads(out)
    return rc == 0 and data["results"] == [], f"rc={rc} n={len(data['results'])}"


def case_search_tag(tmp):
    """`--tag` 一级过滤：只在该标签的卡里找；无标签可筛时不报错、不误召回。"""
    cards = {
        "personal/a.md": card(title="甲 聚合生效",
                              tags="[项目/personal, 模块/wifi, 关键词1/聚合, 关键词2/生效]",
                              body="> 聚合生效\n\n> 依据：fixture\n"),
        "personal/b.md": card(title="乙 内存回收",
                              tags="[项目/personal, 模块/内存, 关键词1/内存, 关键词2/回收]",
                              body="> 内存回收\n\n> 依据：fixture\n"),
    }
    rows = ["| 甲 聚合生效 | 聚合生效 | personal/a.md | personal/wifi/- |",
            "| 乙 内存回收 | 内存回收 | personal/b.md | personal/内存/- |"]
    root = make_kb(tmp, cards, index(rows))
    import json as _json
    only_tag = _json.loads(run(SEARCH, root, "--module", "内存", "--json")[1])
    tagged_q = _json.loads(run(SEARCH, root, "回收", "--module", "内存", "--json")[1])
    none = _json.loads(run(SEARCH, root, "--module", "不存在", "--json")[1])
    ok = ([r["path"] for r in only_tag["results"]] == ["personal/b.md"]
          and [r["path"] for r in tagged_q["results"]] == ["personal/b.md"]
          and none["results"] == [])
    return ok, f"仅标签={len(only_tag['results'])} 标签+词={len(tagged_q['results'])} 未知标签={len(none['results'])}"


def case_tag_facets(tmp):
    """标签三面（规格）：项目与路径不符 / 缺二级关键词都报出来，但不阻断（rc 0）。"""
    wrong = card(title="标签错卡", tags="[项目/nope, 模块/wifi, 关键词1/甲]")
    root = make_kb(tmp, {"personal/bad.md": wrong},
                   index(["| 标签错卡 | 结论 | personal/bad.md |"]))
    rc, out = run(CHECK, root)
    return (rc == 0 and "与路径不符" in out and "缺关键词2" in out), f"rc={rc}"


def case_facet_projection(tmp):
    """分类列投影：INDEX 的分类列与卡片三面不一致要报（规格项，不阻断）。"""
    root = make_kb(tmp, {"personal/card.md": card(tags="[项目/personal, 模块/内存, 关键词1/甲, 关键词2/乙]")},
                   index(["| 卡片标题 | 结论 | personal/card.md | personal/wifi/- |"]))
    rc, out = run(CHECK, root)
    return (rc == 0 and "分类列 ≠ 卡片三面" in out), f"rc={rc}"


AGG_HEAD = """
## 模块边界
- 只管 fixture

## 演化账

| 日期 | 事件 | 卡 | 原因 | 去向 |
|---|---|---|---|---|
"""


def agg_card(title, rows="", extra=""):
    return card(title, body=f"> {title}结论\n\n> 依据：fixture\n{AGG_HEAD}{rows}{extra}\n")


def case_ledger_zombie(tmp):
    """演化账记了退役、当前态区还挂着它 → 报「既活又死」（规格，不阻断）。"""
    root = make_kb(tmp, {
        "personal/agg.md": card(
            "聚合卡",
            body="> 聚合卡结论\n\n> 依据：fixture\n\n## 模块边界\n- [[old-card]] 是子卡\n"
                 "\n## 演化账\n\n| 日期 | 事件 | 卡 | 原因 | 去向 |\n|---|---|---|---|---|\n"
                 "| 2026-10-12 | 并入 | `old-card` | 已并到本卡 | 本卡 §模块边界 |\n",
        ),
        "personal/old-card.md": card("旧卡"),
    }, index(["| 聚合卡 | 聚合卡结论 | personal/agg.md |",
              "| 旧卡 | 结论 | personal/old-card.md |"]))
    rc, out = run(CHECK, root)
    return (rc == 0 and "同一条知识不能既活又死" in out), f"rc={rc}"


def case_ledger_missing(tmp):
    """管理头标了「已被…取代」但全库无账 → 报缺账（退役不许静默）。"""
    dead = card("旧卡", body="> 旧结论\n\n> 状态：已被 [[live]] 取代（2026-10-12）\n")
    root = make_kb(tmp, {"projects/alpha/dead.md": dead, "projects/alpha/live.md": card("新卡")},
                   index(["| 旧卡 | 旧结论 | alpha/dead.md |",
                          "| 新卡 | 结论 | alpha/live.md |"], section="alpha"))
    rc, out = run(CHECK, root)
    return (rc == 0 and "退役要留账" in out), f"rc={rc}"


def case_ledger_format(tmp):
    """演化账行格式：事件词不在表内 / 原因空 / 去向空 → 各报一条（规格，不阻断）。"""
    root = make_kb(tmp, {
        "personal/agg.md": agg_card("聚合卡", "| 2026-10-12 | 删掉 | `x-card` | | |\n"),
        "personal/x-card.md": card("某卡"),
    }, index(["| 聚合卡 | 聚合卡结论 | personal/agg.md |", "| 某卡 | 结论 | personal/x-card.md |"]))
    rc, out = run(CHECK, root)
    ok = rc == 0 and "不在 并入/取代/退役/改判 内" in out \
        and "「原因」为空" in out and "「去向」为空" in out
    return ok, f"rc={rc}"


def case_fence_not_aggregate(tmp):
    """围栏代码块里的八段模板不算数：只记录模板的卡不得被判成聚合卡。

    可观测量：它是独立卡时，自带 `## 演化账` 会被报「非聚合卡不该有演化账」；
    若被误判成聚合卡，这条就不会出现。
    """
    body = ("> 记录八段模板\n\n> 依据：fixture\n\n```markdown\n## 模块边界\n## 职责描述\n```\n\n"
            "## 演化账\n\n| 日期 | 事件 | 卡 | 原因 | 去向 |\n|---|---|---|---|---|\n")
    root = make_kb(tmp, {"personal/memo.md": card("模板记录", body=body)},
                   index(["| 模板记录 | 记录八段模板 | personal/memo.md |"]))
    rc, out = run(CHECK, root)
    return (rc == 0 and "非聚合卡不该有演化账" in out), f"rc={rc}"


def case_ledger_not_retired(tmp):
    """`已并入 change xxx` 不是卡片退役：卡还活着，不该报缺账（假信号会淹掉真的）。"""
    rec = card("审查卡", body="> 结论\n\n> 状态：已闭环 · 2026-10-12 · 反推结论已并入 change `tx-pool-drain`\n")
    root = make_kb(tmp, {"projects/alpha/report.md": rec},
                   index(["| 审查卡 | 结论 | alpha/report.md |"], section="alpha"))
    rc, out = run(CHECK, root)
    return (rc == 0 and "退役要留账" not in out), f"rc={rc}"


def case_tombstone_generated(tmp):
    """墓碑是账的投影（两两面）：正文 `> 状态：` + YAML `status/retired`，sync 自动写入。"""
    agg = card("聚合卡", body="> 聚合卡结论\n\n> 依据：fixture\n\n## 模块边界\n- 只管 fixture\n"
                              "\n## 演化账\n\n| 日期 | 事件 | 卡 | 原因 | 去向 |\n|---|---|---|---|---|\n"
                              "| 2026-10-12 | 退役 | `dead-card` | 结论被证伪 | 无（已证伪） |\n")
    root = make_kb(tmp, {
        "projects/alpha/agg.md": agg,
        "projects/alpha/dead-card.md": card("旧卡", body="> 旧结论\n\n> 依据：fixture\n"),
    }, index(["| 聚合卡 | 聚合卡结论 | alpha/agg.md |", "| 旧卡 | 旧结论 | alpha/dead-card.md |"],
              section="alpha"))
    _, out1 = run(CHECK, root)
    missing = "生成墓碑" in out1
    run(SYNC, root, "--write")
    body = read(root, "projects/alpha/dead-card.md")
    wrote = "> 状态：已退役（2026-10-12）——结论被证伪" in body
    yaml_ok = "status: retired" in body and "retired: 2026-10-12" in body
    no_fk = "superseded-by" not in body          # 无接替者 ⇒ 不写外键
    _, out2 = run(CHECK, root)
    clean = "生成墓碑" not in out2 and "投影，不手写" not in out2 and "却登记在" not in out2
    return (missing and wrote and yaml_ok and no_fk and clean,
            f"缺碑提示={missing} 正文={wrote} 头={yaml_ok} 无外键={no_fk} 复查={clean}")


def case_from_retired_card(tmp):
    """退役卡：聚合卡列表为空是「已退出当前态区」，不是「从来没有族」——两者要分清。"""
    agg = card("总组织卡", body="> 结论\n\n> 依据：fixture\n\n## 模块边界\n- [[live]]\n"
                              "\n## 演化账\n\n| 日期 | 事件 | 卡 | 原因 | 去向 |\n|---|---|---|---|---|\n"
                              "| 2026-11-14 | 取代 | `old` | 数字更正 | `live` |\n")
    old = card("旧卡", body="> 旧结论\n\n> 依据：fixture\n\n正文。\n")
    root = make_kb(tmp, {"projects/alpha/agg.md": agg,
                         "projects/alpha/live.md": card("新卡", body="> 新结论\n\n> 依据：fixture\n\n正文。\n"
                                                                       "\n## 相关\n- [[agg]] — 本卡所属的总组织\n"),
                         "projects/alpha/old.md": old},
                   index(["| 总组织卡 | 结论 | alpha/agg.md |", "| 新卡 | 新结论 | alpha/live.md |",
                          "| 旧卡 | 旧结论 | alpha/old.md |"], section="alpha"))
    rc, out = run(SEARCH, root, "--from", "old")
    done = "已退出当前态区" in out and "散挂" not in out
    return rc == 0 and done, f"rc={rc} done={done}"


def case_explore_maps(tmp):
    """--maps：列出全库聚合卡（按 INDEX 段分组、附子卡数）——「有哪些入口」的入口。"""
    agg = card("总组织卡", body="> 结论\n\n> 依据：fixture\n\n## 模块边界\n- [[alpha]]\n")
    root = make_kb(tmp, {"projects/alpha/agg.md": agg,
                         "projects/alpha/alpha.md": card("甲卡", body="> 甲卡结论\n\n> 依据：fixture\n\n正文。\n")},
                   index(["| 总组织卡 | 结论 | alpha/agg.md |", "| 甲卡 | 甲卡结论 | alpha/alpha.md |"],
                         section="alpha"))
    rc, out = run(SEARCH, root, "--maps", "--json")
    import json as _json
    data = _json.loads(out)
    meta = data.get("meta", {})
    return (rc == 0 and meta.get("agg", {}).get("children") == 1
            and data.get("groups", {}).get("alpha") == ["agg"]), f"rc={rc} meta={meta}"


def case_aggregate_substance(tmp):
    """聚合卡退化成目录（只剩链接）→ 报「索引器形态」：体系没了，卡就不承载知识。"""
    agg = card("总组织卡", body="> 结论\n\n> 依据：fixture\n\n## 模块边界\n- [[alpha]]\n- [[beta]]\n")
    root = make_kb(tmp, {
        "projects/alpha/agg.md": agg,
        "projects/alpha/alpha.md": card("甲卡", body="> 甲\n\n> 依据：fixture\n\n正文。\n"),
        "projects/alpha/beta.md": card("乙卡", body="> 乙\n\n> 依据：fixture\n\n正文。\n"),
    }, index(["| 总组织卡 | 结论 | alpha/agg.md |", "| 甲卡 | 甲 | alpha/alpha.md |",
              "| 乙卡 | 乙 | alpha/beta.md |"], section="alpha"))
    rc, out = run(CHECK, root)
    return (rc == 0 and "索引器形态" in out), f"rc={rc}"


def case_upward_link_required(tmp):
    """回链是导航提示：聚合卡列了它、卡里没回链 → 报（成员真相在聚合卡清单，提示在卡里）。"""
    agg = card("总组织卡", body="> 总组织卡结论\n\n> 依据：fixture\n\n## 模块边界\n- [[alpha]]\n")
    root = make_kb(tmp, {
        "personal/agg.md": agg,
        "personal/alpha.md": card("甲卡", body="> 甲卡结论\n\n> 依据：fixture\n\n正文一行。\n"),
    }, index(["| 总组织卡 | 总组织卡结论 | personal/agg.md |", "| 甲卡 | 甲卡结论 | personal/alpha.md |"]))
    rc, out = run(CHECK, root)
    return (rc == 0 and "卡里没有回链" in out), f"rc={rc}"


def case_explore_from(tmp):
    """从卡出发：聚合卡反查 / 同组兄弟 / 账，一次给全（退役卡也能给状态）。"""
    agg = card("总组织卡", body="> 总组织卡结论\n\n> 依据：fixture\n\n## 模块边界\n- 只管 fixture\n"
                              "\n## 架构设计\n| **同日 A/B** | [[alpha]]、[[beta]] |\n")
    root = make_kb(tmp, {
        "personal/agg.md": agg,
        "personal/alpha.md": card("甲卡", body="> 甲卡结论\n\n> 依据：fixture\n\n正文。\n"
                                               "\n## 相关\n- [[agg]] — 本卡所属的总组织\n"),
        "personal/beta.md": card("乙卡", body="> 乙卡结论\n\n> 依据：fixture\n\n正文。\n"),
    }, index(["| 总组织卡 | 总组织卡结论 | personal/agg.md |", "| 甲卡 | 甲卡结论 | personal/alpha.md |",
              "| 乙卡 | 乙卡结论 | personal/beta.md |"]))
    rc, out = run(SEARCH, root, "--from", "alpha", "--json")
    import json as _json
    data = _json.loads(out)
    maps = data.get("aggregates")
    sibs = data["groups"][0]["siblings"] if data.get("groups") else []
    return rc == 0 and maps == ["agg"] and sibs == ["beta"], f"rc={rc} maps={maps} sibs={sibs}"


def case_search_shows_maps(tmp):
    """反向导航由检索给：命中的卡挂在哪些聚合卡上，输出里直接带一行。"""
    agg = card("总组织卡", body="> 总组织卡结论\n\n> 依据：fixture\n\n## 模块边界\n- [[alpha]]\n")
    root = make_kb(tmp, {
        "personal/agg.md": agg,
        "personal/alpha.md": card("甲卡", body="> 甲卡结论\n\n> 依据：fixture\n\nRX 聚合展开。\n"),
    }, index(["| 总组织卡 | 总组织卡结论 | personal/agg.md |", "| 甲卡 | 甲卡结论 | personal/alpha.md |"]))
    rc, out = run(SEARCH, root, "RX 聚合", "--json")
    import json as _json
    data = _json.loads(out)
    got = data["results"][0]["aggregates"] if data["results"] else []
    return rc == 0 and got == ["agg"], f"rc={rc} maps={got}"


def case_new_card_top(tmp):
    """补登记插段首：新卡进 INDEX 时排在段内最前（同分检索时它先被看到）。"""
    root = make_kb(tmp, {"personal/a.md": card("甲卡"), "personal/b.md": card("乙卡")},
                   index(["| 甲卡 | 结论 | personal/a.md |"]))
    run(SYNC, root, "--write")
    rows = [l for l in read(root).split("\n") if l.startswith("| ") and ".md" in l]
    return (len(rows) == 2 and "乙卡" in rows[0]), f"首行={rows[0] if rows else None}"


CASES = [
    case_version_anchor,
    case_baseline,
    case_missing_quote,
    case_prov_first,
    case_empty_section,
    case_pipe_title,
    case_section_mismatch,
    case_table_break,
    case_yaml_skip,
    case_idempotent,
    case_h1_mismatch,
    case_summary_preserved,
    case_all_flag,
    case_strict,
    case_dead_link,
    case_missing_registration,
    case_spec_never_red,
    case_ledger,
    case_ledger_zombie,
    case_ledger_missing,
    case_ledger_format,
    case_ledger_not_retired,
    case_tombstone_generated,
    case_fence_not_aggregate,
    case_new_card_top,
    case_upward_link_required,
    case_aggregate_substance,
    case_search_shows_maps,
    case_explore_from,
    case_from_retired_card,
    case_explore_maps,
    case_search_rank,
    case_search_cjk,
    case_search_body_only,
    case_search_no_hit,
    case_search_tag,
    case_tag_facets,
    case_facet_projection,
]


def main(argv):
    verbose = "-v" in argv or "--verbose" in argv
    print(f"qwiki 核心测试：{len(CASES)} 个 fixture\n")
    failed = 0
    for fn in CASES:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                ok, detail = fn(tmp)
            except Exception as exc:  # 用例自身炸了也算失败，不能静默
                ok, detail = False, f"{type(exc).__name__}: {exc}"
        failed += not ok
        name = fn.__doc__.strip().split("\n")[0]
        print(f"  {'✓' if ok else '✗'} {fn.__name__:<26s} {name}")
        if verbose or not ok:
            print(f"      {detail}")
    print()
    if failed:
        print(f"{failed} 个用例失败 —— 守卫或口径被改了，先查上面标 ✗ 的那条")
        return 1
    print(f"全部通过（{len(CASES)} / {len(CASES)}）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
