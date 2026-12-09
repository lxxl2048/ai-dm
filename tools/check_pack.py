"""检查一个世界包：YAML 能解析、id 不重复、必填字段齐、relations / glossary.ref / 地图路线不悬空。
可选再检查冒险包：节点出口 / 线索 / 锚点指向存在的节点，地点和 npc ref 在世界包（或冒险自带的 places）里，
天数、xp、按天走的计数器写对了，三线索法则。

用法：
    python tools/check_pack.py worlds/demo
    python tools/check_pack.py worlds/demo adventures/demo/sunken-bell.yaml
    python tools/check_pack.py --selftest
有错误时退出码 1。
"""
import sys
import tempfile
from pathlib import Path

import yaml

REQUIRED = ("id", "name", "summary", "sources")


def check_pack(pack_dir):
    """返回 (errors, warnings, stats)。"""
    pack_dir = Path(pack_dir)
    errors, warnings = [], []
    entries = []          # (file, entry)
    terms = []            # (file, term)
    routes = []           # (file, route)
    start = None

    for f in sorted(pack_dir.glob("*.yaml")):
        try:
            data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as e:
            errors.append(f"{f.name}: YAML 解析失败: {e}")
            continue
        for e in data.get("entries", []) or []:
            entries.append((f.name, e))
        for t in data.get("terms", []) or []:
            terms.append((f.name, t))
        for r in data.get("routes", []) or []:
            routes.append((f.name, r))
        start = data.get("start") or start

    ids = {}
    for fname, e in entries:
        missing = [k for k in REQUIRED if not e.get(k)]
        if missing:
            errors.append(f"{fname}: {e.get('id', '?')} 缺字段 {missing}")
        eid = e.get("id")
        if not eid:
            continue
        if eid in ids:
            errors.append(f"{fname}: id 重复 {eid}（另一处在 {ids[eid]}）")
        ids[eid] = fname

    for fname, e in entries:
        for r in e.get("relations", []) or []:
            if not isinstance(r, dict) or "to" not in r:
                errors.append(f"{fname}: {e.get('id')} 的 relation 格式不对: {r}")
            elif r["to"] not in ids:
                errors.append(f"{fname}: {e.get('id')} -> {r['to']} 目标不存在")

    seen_en = set()
    for fname, t in terms:
        en = t.get("en")
        if not en or not t.get("zh"):
            errors.append(f"{fname}: 词条缺 en/zh: {t}")
        if en and en.lower() in seen_en:
            warnings.append(f"{fname}: 词条重复 {en}")
        seen_en.add((en or "").lower())
        if t.get("ref") and t["ref"] not in ids:
            errors.append(f"{fname}: 词条 {en} ref -> {t['ref']} 不存在")

    for fname, r in routes:
        errors += [f"{fname}: 路线 {r}: {m}" for m in _route_problems(r, ids)]
    if start and start not in ids:
        errors.append(f"地图起点 start -> {start} 不存在")

    stats = {"entries": len(entries), "terms": len(terms), "ids": set(ids), "routes": len(routes),
             "low_confidence": sum(1 for _, e in entries if e.get("confidence") == "low")}
    return errors, warnings, stats


def _route_problems(r, known):
    out = []
    if not isinstance(r, dict):
        return ["格式不对"]
    for end in ("from", "to"):
        if r.get(end) not in known:
            out.append(f"{end} -> {r.get(end)} 不存在")
    if not isinstance(r.get("days", 0), int) or r.get("days", 0) < 0:
        out.append("days 要是 ≥ 0 的整数")
    return out


def check_adventure(path, world_ids):
    """返回 (errors, warnings, region_counts)。"""
    errors, warnings = [], []
    try:
        adv = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        return [f"{Path(path).name}: YAML 解析失败: {e}"], [], {}
    nodes = adv.get("nodes", []) or []
    node_ids = [n.get("id") for n in nodes]
    nset = set(node_ids)
    for k in ("id", "world", "start"):
        if not adv.get(k):
            errors.append(f"缺顶层字段 {k}")
    if len(nset) != len(node_ids):
        errors.append(f"节点 id 重复: {node_ids}")
    if adv.get("start") and adv["start"] not in nset:
        errors.append(f"start -> {adv['start']} 不是节点")

    local_npcs = {x["id"] for n in nodes for x in (n.get("npcs") or []) if x.get("id")}
    adv_places = {p.get("id") for p in adv.get("places") or []}
    for p in adv.get("places") or []:
        if not p.get("id") or not p.get("name"):
            errors.append(f"places 缺 id/name: {p}")
        elif p["id"] in world_ids:
            errors.append(f"places {p['id']} 跟世界包 id 重名")
    places = set(world_ids) | adv_places
    for r in adv.get("routes") or []:
        errors += [f"路线 {r}: {m}" for m in _route_problems(r, places)]
    incoming = {i: 0 for i in nset}
    regions = {}
    for n in nodes:
        nid = n.get("id")
        regions[n.get("region", "?")] = regions.get(n.get("region", "?"), 0) + 1
        if not n.get("location"):
            errors.append(f"{nid}: 缺 location（节点要挂在地图的某个地点上）")
        elif n["location"] not in places:
            errors.append(f"{nid}: location -> {n['location']} 不在世界包，也不在冒险的 places")
        for x in n.get("npcs") or []:
            ref = x.get("ref")
            if ref and ref not in world_ids and ref not in local_npcs:
                errors.append(f"{nid}: npc ref -> {ref} 不存在")
        for e in n.get("exits") or []:
            if e.get("to") not in nset:
                errors.append(f"{nid}: exit -> {e.get('to')} 不是节点")
            d = e.get("days", 0)
            if not isinstance(d, int) or d < 0:
                errors.append(f"{nid}: exit -> {e.get('to')} 的 days 要是 ≥ 0 的整数")
        for c in n.get("clues") or []:
            t = c.get("points_to")
            if t is None:
                continue
            if t not in nset:
                errors.append(f"{nid}: clue {c.get('id')} -> {t} 不是节点")
            elif t != nid:
                incoming[t] += 1
    clock_ids = {k.get("id") for k in adv.get("clocks") or []}
    anchor_ids = {a.get("id") for a in adv.get("anchors") or []}
    for a in adv.get("anchors") or []:
        if a.get("at") not in nset:
            errors.append(f"anchor {a.get('id')} at -> {a.get('at')} 不是节点")
        trig = a.get("trigger") or {}
        if "at_node" in trig and trig["at_node"] not in nset:
            errors.append(f"anchor {a.get('id')} trigger.at_node -> {trig['at_node']} 不是节点")
        if "clock" in trig and trig["clock"] not in clock_ids:
            errors.append(f"anchor {a.get('id')} trigger.clock -> {trig['clock']} 不是计数器")
        if "after" in trig and trig["after"] not in anchor_ids:
            errors.append(f"anchor {a.get('id')} trigger.after -> {trig['after']} 不是锚点")
    for k in adv.get("clocks") or []:
        t = k.get("tick") or {}
        if t.get("after") and t["after"] not in anchor_ids:
            errors.append(f"clock {k.get('id')} tick.after -> {t['after']} 不是锚点")
        if t and not isinstance(t.get("per_day"), int):
            errors.append(f"clock {k.get('id')} tick.per_day 要是整数")
    for e in adv.get("endings") or []:
        xp = e.get("xp", 0)
        if not isinstance(xp, int) or xp < 0:
            errors.append(f"ending {e.get('id')} 的 xp 要是 ≥ 0 的整数")
    for nid, cnt in incoming.items():
        if nid != adv.get("start") and cnt < 3:
            warnings.append(f"三线索法则：{nid} 只有 {cnt} 条线索指向它")
    return errors, warnings, regions


def selftest():
    with tempfile.TemporaryDirectory() as d:
        p = Path(d)
        (p / "a.yaml").write_text(
            "entries:\n"
            "  - {id: x, name: X, summary: s, sources: [u], relations: [{to: y, kind: k}, {to: nope, kind: k}]}\n"
            "  - {id: y, name: Y, summary: s, sources: [u]}\n"
            "  - {id: y, name: Y2, summary: s}\n", encoding="utf-8")
        (p / "glossary.yaml").write_text(
            "terms:\n  - {en: X, zh: 叉, ref: x}\n  - {en: Z, zh: 字, ref: ghost}\n", encoding="utf-8")
        (p / "map.yaml").write_text(
            "start: x\nroutes:\n  - {from: x, to: y, days: 1}\n  - {from: x, to: ghost2, days: -1}\n",
            encoding="utf-8")
        errs, _, stats = check_pack(p)
        joined = "\n".join(errs)
        assert "x -> nope" in joined, joined
        assert "id 重复 y" in joined, joined
        assert "缺字段 ['sources']" in joined, joined
        assert "ref -> ghost" in joined, joined
        assert "x -> y" not in joined, joined
        assert "to -> ghost2 不存在" in joined and "days 要是" in joined, joined
        assert len(errs) == 6 and stats["entries"] == 3 and stats["routes"] == 2, (errs, stats)
        adv_lines = [
            "id: t", "world: w", "start: a",
            "places: [{id: camp, name: 营地}, {id: x, name: 重名}]",
            "routes: [{from: camp, to: x, days: 1}, {from: camp, to: zz9}]",
            "clocks: [{id: c1, max: 3, tick: {per_day: 1, after: ghost}}]",
            "endings: [{id: e1, xp: -5}]",
            "nodes:",
            "  - id: a", "    region: sigil", "    location: x",
            "    npcs: [{ref: y}, {ref: nobody}, {id: loc1}]",
            "    clues: [{id: k1, points_to: b}, {id: k2, points_to: b}, {id: k3, points_to: zz}, {id: k4}]",
            "    exits: [{to: b, days: -1}, {to: missing}]",
            "  - id: b", "    region: outlands", "    location: notworld",
            "    npcs: [{ref: loc1}]",
            "    clues: [{id: k5, points_to: b}]",
            "anchors: [{id: an, at: a}, {id: bad, at: q}, {id: tr, at: a, trigger: {clock: nope, after: ghost}}]",
        ]
        (p / "adv.yaml").write_text("\n".join(adv_lines) + "\n", encoding="utf-8")
        aerrs, awarns, regions = check_adventure(p / "adv.yaml", stats["ids"])
        j = "\n".join(aerrs)
        for frag in ("npc ref -> nobody", "clue k3 -> zz", "exit -> missing",
                     "location -> notworld", "anchor bad", "trigger.clock -> nope",
                     "trigger.after -> ghost", "places x 跟世界包 id 重名", "to -> zz9",
                     "exit -> b 的 days", "tick.after -> ghost", "ending e1 的 xp"):
            assert frag in j, (frag, aerrs)
        assert len(aerrs) == 12, aerrs
        # b 只有 2 条外来线索（自指不算）
        assert awarns == ["三线索法则：b 只有 2 条线索指向它"], awarns
        assert regions == {"sigil": 1, "outlands": 1}, regions
    print("selftest ok")


def main():
    # Windows 控制台默认 cp1252/gbk，中文会炸
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["--selftest"]:
        selftest()
        return 0
    if len(sys.argv) not in (2, 3):
        print(__doc__)
        return 2
    errors, warnings, stats = check_pack(sys.argv[1])
    if len(sys.argv) == 3:
        aerrs, awarns, regions = check_adventure(sys.argv[2], stats["ids"])
        errors += ["[冒险] " + e for e in aerrs]
        warnings += ["[冒险] " + w for w in awarns]
        total = sum(regions.values()) or 1
        print("冒险节点分布：" + "，".join(f"{k} {v}（{v * 100 // total}%）" for k, v in regions.items()))
    for w in warnings:
        print("WARN ", w)
    for e in errors:
        print("ERROR", e)
    print(f"{stats['entries']} 条目 / {stats['terms']} 词条 / {stats['low_confidence']} 条低置信 / "
          f"{len(errors)} 错误 / {len(warnings)} 警告")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
