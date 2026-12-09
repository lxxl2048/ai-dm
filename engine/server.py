"""AI DM 引擎：规则执行 + 游戏状态的 MCP server（stdio）。

AI 负责讲故事，引擎负责记账：掷骰、检定、HP、钱、xp/等级、物品、计数器、时间、
所在地点和冒险节点、锚点事件都只能通过这里的工具改，存进 saves/<存档>.db（SQLite）。

存档 = 一个角色的长期战役。角色永远站在世界地图的某个地点上；冒险包是叠在地点上的任务，
结局以后存档不结束，可以自由探索或接下一个冒险。

启动：python engine/server.py
环境变量（都可选）：
  AI_DM_CONTENT  额外的内容目录，多个用系统路径分隔符（Windows 是 ;）隔开。每个目录下可以有
                 worlds/ adventures/ rules/，先找这里，再找本仓库。私有的设定包放别处时用它。
  AI_DM_SAVES    存档目录，默认是本仓库的 saves/
"""
import heapq
import json
import os
import random
import re
import sqlite3
from pathlib import Path

import yaml
from mcp.server.fastmcp import FastMCP

ROOT = Path(__file__).resolve().parent.parent
SAVE_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
TERM = re.compile(r"([+-]?)(?:(\d*)d(\d+)|(\d+))")
AUTO_ROUTE_KINDS = ("city", "ward")   # located_in 指向这两类时自动连 0 天的路（城里走动）


def roll_expr(expr, rng):
    """'2d6+3' / 'd20' / '1d8-1' -> (total, parts)。"""
    s = expr.replace(" ", "").lower()
    pos, total, parts = 0, 0, []
    for m in TERM.finditer(s):
        if m.start() != pos:
            break
        pos = m.end()
        sign = -1 if m.group(1) == "-" else 1
        if m.group(3):
            n, sides = int(m.group(2) or 1), int(m.group(3))
            if not (1 <= n <= 100 and 2 <= sides <= 1000):
                raise ValueError(f"骰子数量或面数超范围: {expr}")
            rolls = [rng.randint(1, sides) for _ in range(n)]
            total += sign * sum(rolls)
            parts.append({"dice": f"{'-' if sign < 0 else ''}{n}d{sides}", "rolls": rolls})
        else:
            total += sign * int(m.group(4))
            parts.append({"const": sign * int(m.group(4))})
    if not parts or pos != len(s):
        raise ValueError(f"看不懂的掷骰表达式: {expr}（例：1d20+3、2d6）")
    return total, parts


def _norm(s):
    return re.sub(r"\s+", "", str(s)).lower()


def _name(n):
    return n.get("zh") or n.get("en") if isinstance(n, dict) else n


def _slim(x):
    """去掉 None 和空列表/空字典（省 token）；0 和 False 保留。"""
    if isinstance(x, dict):
        out = {k: _slim(v) for k, v in x.items()}
        return {k: v for k, v in out.items() if v is not None and v != [] and v != {}}
    if isinstance(x, list):
        return [_slim(v) for v in x]
    return x


def _out(x):
    """工具返回给模型的文本：紧凑 JSON，不缩进、不转义中文。"""
    return json.dumps(_slim(x), ensure_ascii=False, separators=(",", ":"))


def _env_dirs(name):
    return [Path(p) for p in os.environ.get(name, "").split(os.pathsep) if p.strip()]


class Engine:
    def __init__(self, root=ROOT, saves_dir=None, rng=None, content=None):
        self.root = Path(root)
        # 内容目录：先找额外的（私有设定包），再找本仓库
        self.content = [Path(p) for p in content] if content is not None else _env_dirs("AI_DM_CONTENT")
        self.content.append(self.root)
        env_saves = os.environ.get("AI_DM_SAVES")
        self.saves = Path(saves_dir) if saves_dir else Path(env_saves) if env_saves else self.root / "saves"
        self.rng = rng or random.SystemRandom()
        self.db = None
        self.save = None
        self.world = None   # {"entries", "terms", "routes", "start", "rule_pack", "meta"}
        self.rules = {}
        self.adv = None
        self.nodes = {}

    # ---------- 读包 ----------
    def _find(self, *parts):
        for base in self.content:
            p = base.joinpath(*parts)
            if p.exists():
                return p
        return None

    def catalog(self):
        """能玩的世界包和冒险包。"""
        worlds = {}
        for base in self.content:
            for d in sorted((base / "worlds").glob("*/")) if (base / "worlds").is_dir() else []:
                if d.name in worlds or not (d / "world.yaml").is_file():
                    continue
                meta = yaml.safe_load((d / "world.yaml").read_text(encoding="utf-8")) or {}
                worlds[d.name] = {"id": d.name, "name": _name(meta.get("name")), "summary": meta.get("summary"),
                                  "adventures": []}
        for wid, w in worlds.items():
            seen = set()
            for base in self.content:
                for f in sorted((base / "adventures" / wid).glob("*.yaml")):
                    if f.stem in seen:
                        continue
                    seen.add(f.stem)
                    a = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
                    w["adventures"].append({"id": f.stem, "title": _name(a.get("title")),
                                            "level": a.get("level"), "premise": a.get("premise")})
        return list(worlds.values())

    def _load_world(self, wid):
        d = self._find("worlds", wid or "")
        if not wid or not d or not d.is_dir():
            raise ValueError(f"没有世界包 {wid}。有这些：{[w['id'] for w in self.catalog()]}")
        w = {"entries": {}, "terms": [], "routes": [], "start": None, "rule_pack": None, "meta": {}}
        for f in sorted(d.glob("*.yaml")):
            data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            for e in data.get("entries", []) or []:
                w["entries"][e["id"]] = e
            w["terms"] += data.get("terms", []) or []
            w["routes"] += data.get("routes", []) or []
            w["start"] = data.get("start") or w["start"]
            w["rule_pack"] = data.get("default_rule_pack") or w["rule_pack"]
            if f.name == "world.yaml":
                w["meta"] = data
        self.world = w

    def _world_rules(self):
        """世界包自己的规矩（铁律 + 给 DM 的话 + 货币），开局和读档时跟 DM 规则一起给。"""
        m = self.world["meta"]
        return {"dm_rules": DM_RULES, "world": _name(m.get("name")), "currency": _name(m.get("currency")),
                "truths": m.get("truths"), "dm_notes": m.get("dm_notes")}

    def _load_rules(self, rid):
        f = self._find("rules", f"{rid}.yaml") if rid else None
        # 没有规则包文件就不做升级（xp 照记）
        self.rules = yaml.safe_load(f.read_text(encoding="utf-8")) if f else {}

    def _load_adventure(self, wid, aid):
        f = self._find("adventures", wid, f"{aid}.yaml")
        if not f:
            raise ValueError(f"没有冒险包 {wid}/{aid}")
        self.adv = yaml.safe_load(f.read_text(encoding="utf-8"))
        self.nodes = {n["id"]: n for n in self.adv["nodes"]}

    # ---------- 存档 ----------
    def _path(self, save):
        if not SAVE_NAME.match(save or ""):
            raise ValueError("存档名只能用小写字母、数字、- 和 _")
        return self.saves / f"{save}.db"

    def _open(self, path):
        if self.db:
            self.db.close()
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE IF NOT EXISTS clocks(id TEXT PRIMARY KEY, value INT, max INT, descr TEXT);
            CREATE TABLE IF NOT EXISTS anchors_fired(id TEXT PRIMARY KEY, seq INT);
            CREATE TABLE IF NOT EXISTS visits(node TEXT PRIMARY KEY, first_seq INT);
            CREATE TABLE IF NOT EXISTS facts(id INTEGER PRIMARY KEY, text TEXT, tags TEXT);
            CREATE TABLE IF NOT EXISTS log(id INTEGER PRIMARY KEY, kind TEXT, text TEXT);
            CREATE TABLE IF NOT EXISTS places(id TEXT PRIMARY KEY, name TEXT, summary TEXT,
                                              region TEXT, source TEXT);
            CREATE TABLE IF NOT EXISTS routes(a TEXT, b TEXT, days INT, how TEXT, source TEXT,
                                              PRIMARY KEY(a, b));
        """)

    def _get(self, k):
        r = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return json.loads(r[0]) if r else None

    def _set(self, k, v):
        self.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (k, json.dumps(v, ensure_ascii=False)))

    def _log(self, kind, text):
        cur = self.db.execute("INSERT INTO log(kind,text) VALUES(?,?)", (kind, text))
        return cur.lastrowid

    def _need(self):
        if not self.db:
            raise ValueError("还没有进行中的游戏：先 new_game 或 load_game")

    def new_game(self, save, world, adventure, character):
        path = self._path(save)
        if path.exists():
            raise ValueError(f"存档 {save} 已存在，换个名字或用 load_game（不会覆盖旧存档）")
        self._load_world(world)
        if adventure:
            self._load_adventure(world, adventure)   # 先校验，坏了就不建存档
        self.saves.mkdir(parents=True, exist_ok=True)
        self._open(path)
        self.save = save
        c = {"name": "无名氏", "hp": 10, "max_hp": 10, "ac": 10, "money": 10, "level": 1, "xp": 0,
             "mods": {}, "inventory": []}
        c.update(character or {})
        if "jink" in c:   # 老字段名（Planescape 的货币）
            c["money"] = c.pop("jink")
        self._set("world", world)
        self._set("character", c)
        self._set("day", 0)
        self._set("place", self.world["start"])
        self._set("node", None)
        self._set("adventure", None)
        self._set("ended", None)
        self._log("system", f"新存档 {world}，角色 {c['name']}")
        fired = []
        if adventure:
            fired = self._start_adv(adventure, teleport=True)
        else:
            self._load_rules(self.world["rule_pack"])
            self._set("rules", self.world["rule_pack"])
        self.db.commit()
        (self.saves / "_current.txt").write_text(save, encoding="utf-8")
        return {**self._world_rules(), **self.context(), "just_fired": fired}

    def load_game(self, save=None):
        if save is None:
            cur = self.saves / "_current.txt"
            if not cur.exists():
                raise ValueError("没有上次的存档")
            save = cur.read_text(encoding="utf-8").strip()
        path = self._path(save)
        if not path.exists():
            raise ValueError(f"没有存档 {save}")
        self._open(path)
        self.save = save
        self._load_world(self._get("world"))
        self.adv, self.nodes = None, {}
        aid = self._get("adventure")
        if aid:
            self._load_adventure(self._get("world"), aid)
            self._overlay_adv_places(aid)
        self._load_rules(self._get("rules") or (self.adv or {}).get("rule_pack") or self.world["rule_pack"])
        # 老存档（地图之前的版本）补字段
        if self._get("day") is None:
            self._set("day", 0)
        if self._get("place") is None:
            node = self._get("node")
            self._set("place", self.nodes[node].get("location") if node else self.world["start"])
        c = self._get("character")
        if "level" not in c:
            c.setdefault("xp", 0)
            c["level"] = self._level_for(c["xp"])
        if "jink" in c:
            c["money"] = c.pop("jink")
        self._set("character", c)
        self.db.commit()
        (self.saves / "_current.txt").write_text(save, encoding="utf-8")
        return {**self._world_rules(), **self.context()}

    def list_saves(self):
        return sorted(p.stem for p in self.saves.glob("*.db")) if self.saves.exists() else []

    # ---------- 冒险 ----------
    def _overlay_adv_places(self, aid):
        for p in self.adv.get("places") or []:
            self.db.execute("INSERT OR IGNORE INTO places VALUES(?,?,?,?,?)",
                            (p["id"], _name(p.get("name")) or p["id"], p.get("summary", ""),
                             p.get("region", ""), aid))
        for r in self.adv.get("routes") or []:
            self._add_route(r["from"], r["to"], r.get("days", 0), r.get("how", ""), aid)

    def _start_adv(self, aid, teleport=False):
        self._load_adventure(self._get("world"), aid)
        self._overlay_adv_places(aid)
        rid = self.adv.get("rule_pack") or self.world["rule_pack"]
        self._load_rules(rid)
        self._set("rules", rid)
        # shortcut: 计数器、锚点、到访记录只留当前冒险的（id 可能跟上一个冒险撞）；事实和日志一直保留
        self.db.execute("DELETE FROM clocks")
        self.db.execute("DELETE FROM anchors_fired")
        self.db.execute("DELETE FROM visits")
        for k in self.adv.get("clocks") or []:
            self.db.execute("INSERT INTO clocks VALUES(?,?,?,?)", (k["id"], 0, k["max"], k.get("desc", "")))
        self._set("adventure", aid)
        self._set("ended", None)
        start = self.adv["start"]
        start_place = self.nodes[start].get("location")
        self._log("system", f"开始冒险 {aid}")
        if teleport or self._get("place") == start_place:
            self._set("place", start_place)
            self._set("node", start)
            self._visit(start)
            return self._fire_anchors()
        self._set("node", None)   # 角色不在起点：DM 要先把他引过去，到了自动进场
        return []

    def start_adventure(self, adventure):
        self._need()
        cur = self._get("adventure")
        if cur and not self._get("ended"):
            raise ValueError(f"当前冒险 {cur} 还没结局，先 end_game")
        fired = self._start_adv(adventure)
        self.db.commit()
        return {**self.context(), "just_fired": fired}

    # ---------- 地图 ----------
    def _add_route(self, a, b, days, how, source):
        self.db.execute("INSERT OR REPLACE INTO routes VALUES(?,?,?,?,?)", (a, b, int(days), how, source))

    def _known_place(self, pid):
        return pid in self.world["entries"] or \
            self.db.execute("SELECT 1 FROM places WHERE id=?", (pid,)).fetchone() is not None

    def _place(self, pid, full=False):
        e = self.world["entries"].get(pid)
        if e:
            out = {"id": pid, "name": _name(e["name"]), "summary": e.get("summary")}
            if full:
                out.update({k: e[k] for k in ("details", "hooks") if e.get(k)})
            return out
        r = self.db.execute("SELECT name,summary,region FROM places WHERE id=?", (pid,)).fetchone()
        return {"id": pid, "name": r[0], "summary": r[1]} if r else {"id": pid}

    def _graph(self):
        g = {}

        def edge(a, b, days, how):
            g.setdefault(a, []).append((b, int(days), how))
            g.setdefault(b, []).append((a, int(days), how))

        ents = self.world["entries"]
        for e in ents.values():
            for r in e.get("relations") or []:
                tgt = ents.get(r.get("to"))
                if r.get("kind") == "located_in" and tgt and tgt.get("kind") in AUTO_ROUTE_KINDS:
                    edge(e["id"], r["to"], 0, "城里走过去")
                elif r.get("kind") == "gate_to" and tgt:
                    edge(e["id"], r["to"], 0, "穿过大门")
        for r in self.world["routes"]:
            edge(r["from"], r["to"], r.get("days", 0), r.get("how", ""))
        for a, b, days, how in self.db.execute("SELECT a,b,days,how FROM routes"):
            edge(a, b, days, how)
        return g

    def _routes_from(self, pid):
        best = {}
        for to, days, how in self._graph().get(pid, []):
            if to not in best or days < best[to]["days"]:
                best[to] = {"to": to, "name": self._place(to).get("name", to), "days": days, "how": how}
        return sorted(best.values(), key=lambda r: (r["days"], r["to"]))

    def _shortest(self, src, dst):
        """返回 (天数, [地点 id...])，没路返回 None。天数相同时少换乘优先。"""
        g = self._graph()
        pq, seen = [(0, 0, src, [src])], set()
        while pq:
            days, hops, cur, path = heapq.heappop(pq)
            if cur == dst:
                return days, path
            if cur in seen:
                continue
            seen.add(cur)
            for nxt, d, _ in g.get(cur, []):
                if nxt not in seen:
                    heapq.heappush(pq, (days + d, hops + 1, nxt, path + [nxt]))
        return None

    def place_add(self, pid, name, near, days, summary="", how=""):
        """DM 临时建一个地图外的地点，连到一个已知地点上。存进存档，以后还能再去。"""
        self._need()
        if not SAVE_NAME.match(pid or ""):
            raise ValueError("地点 id 只能用小写字母、数字、- 和 _")
        if self._known_place(pid):
            raise ValueError(f"地点 {pid} 已经有了：直接 move 过去")
        if not self._known_place(near):
            raise ValueError(f"不认识 {near}：near 要填已有的地点 id（先 lookup）")
        if int(days) < 0:
            raise ValueError("days 不能是负数")
        self.db.execute("INSERT INTO places VALUES(?,?,?,?,?)", (pid, name, summary, "", "dm"))
        self._add_route(pid, near, days, how, "dm")
        self._log("place", f"+ {pid}（{name}），离 {near} {days} 天")
        self.db.commit()
        return {"place": self._place(pid),
                "routes": [f"{r['to']} {r['name']} {r['days']}天" for r in self._routes_from(pid)]}

    # ---------- 节点、时间与锚点 ----------
    def _visit(self, node):
        seq = self._log("move", node)
        self.db.execute("INSERT OR IGNORE INTO visits VALUES(?,?)", (node, seq))

    def _clock(self, cid):
        r = self.db.execute("SELECT value,max FROM clocks WHERE id=?", (cid,)).fetchone()
        if not r:
            raise ValueError(f"没有计数器 {cid}")
        return r

    def _set_clock(self, cid, n, reason):
        old, mx = self._clock(cid)
        new = max(0, min(mx, old + int(n)))
        self.db.execute("UPDATE clocks SET value=? WHERE id=?", (new, cid))
        self._log("clock", f"{cid} {old}->{new}/{mx} {reason}")
        return {"clock": cid, "old": old, "new": new, "max": mx, "full": new >= mx}

    def _fired_ids(self):
        return {r[0] for r in self.db.execute("SELECT id FROM anchors_fired")}

    def _fire_anchors(self):
        if not self.adv or self._get("ended"):
            return []
        fired_ids = self._fired_ids()
        node = self._get("node")
        out = []
        changed = True
        while changed:   # 一个锚点触发后可能满足另一个的 after
            changed = False
            for a in self.adv.get("anchors") or []:
                if a["id"] in fired_ids:
                    continue
                t = a.get("trigger") or {"at_node": a.get("at")}
                if "at_node" in t and t["at_node"] != node:
                    continue
                if "clock" in t and self._clock(t["clock"])[0] < t.get("gte", 1):
                    continue
                if "after" in t and t["after"] not in fired_ids:
                    continue
                seq = self._log("anchor", a["id"])
                self.db.execute("INSERT INTO anchors_fired VALUES(?,?)", (a["id"], seq))
                fired_ids.add(a["id"])
                out.append({"id": a["id"], "at": a.get("at"), "event": a.get("event")})
                changed = True
        return out

    def _pass_days(self, days, reason):
        """时间往前走：记天数，按冒险包里写了 tick.per_day 的计数器自动推。返回推了哪些。"""
        days = int(days)
        if days < 0:
            raise ValueError("时间不能倒流：days 要 ≥ 0")
        if days == 0:
            return []
        self._set("day", (self._get("day") or 0) + days)
        self._log("time", f"+{days} 天 {reason}")
        ticks = []
        if self.adv and not self._get("ended"):
            fired = self._fired_ids()
            for k in self.adv.get("clocks") or []:
                t = k.get("tick") or {}
                if t.get("per_day") and (not t.get("after") or t["after"] in fired):
                    ticks.append(self._set_clock(k["id"], t["per_day"] * days, f"过了 {days} 天"))
        return ticks

    def advance_time(self, days, reason="", rest=False):
        self._need()
        ticks = self._pass_days(days, reason)
        out = {"day": self._get("day"), "clock_ticks": ticks}
        if rest:
            c = self._get("character")
            out["hp"] = {"old": c["hp"], "new": c["max_hp"]}
            c["hp"] = c["max_hp"]
            self._set("character", c)
            self._log("adjust", f"hp {out['hp']['old']}->{c['hp']} 休息")
        out["just_fired"] = self._fire_anchors()
        self.db.commit()
        return out

    def _node_at(self, place, prefer=None):
        if not self.adv:
            return None
        hits = [nid for nid, n in self.nodes.items() if n.get("location") == place]
        # shortcut: 同一地点有多个节点时取 prefer（目标节点 / 当前节点），否则取冒险包里第一个
        return prefer if prefer in hits else (hits[0] if hits else None)

    def move(self, to):
        self._need()
        cur_node, cur_place = self._get("node"), self._get("place")
        exits = {e["to"]: e for e in (self.nodes[cur_node].get("exits") or [])} if cur_node else {}
        if to in exits:   # 冒险出口（可能是秘密的路，比如哼调子开的门）
            dest, target = self.nodes[to].get("location"), to
            days, path = int(exits[to].get("days", 0)), [cur_place, dest]
            how = exits[to].get("how", "")
        else:
            if to in self.nodes:
                dest, target = self.nodes[to].get("location"), to
            elif self._known_place(to):
                dest, target = to, None
            else:
                raise ValueError(f"不认识地点 {to}：先 lookup 查 id；地图上真没有就用 place_add 临时建一个")
            found = (0, [cur_place]) if dest == cur_place else self._shortest(cur_place, dest)
            if not found:
                raise ValueError(f"地图上没有从 {cur_place} 到 {dest} 的路：用 place_add 补一个中转地点，"
                                 f"或者让玩家先去别处")
            days, path = found
            how = "；".join(r["how"] for a, b in zip(path, path[1:])
                           for r in self._routes_from(a) if r["to"] == b) if len(path) > 1 else ""
            target = self._node_at(dest, prefer=target or cur_node)
        ticks = self._pass_days(days, f"{cur_place} -> {dest}")
        self._set("place", dest)
        self._set("node", target)
        revisit = bool(target) and self.db.execute(
            "SELECT 1 FROM visits WHERE node=?", (target,)).fetchone() is not None
        if target:
            self._visit(target)
        else:
            self._log("move", dest)
        fired = self._fire_anchors()
        self.db.commit()
        return {"path": [self._place(p).get("name", p) for p in path], "days": days, "how": how,
                "day": self._get("day"), "clock_ticks": ticks, **self._scene(brief=revisit), "just_fired": fired}

    # ---------- 视图 ----------
    def _level_for(self, xp):
        table = self.rules.get("xp_levels") or [0]
        return max(i + 1 for i, need in enumerate(table) if xp >= need)

    def _char_view(self):
        c = dict(self._get("character"))
        table = self.rules.get("xp_levels") or []
        lv = c.get("level", 1)
        c["next_level_xp"] = table[lv] if lv < len(table) else None
        return c

    def _scene(self, brief=False):
        """当前位置的场景：有冒险节点就给节点，没有就是自由探索。
        brief=True（回到来过的节点）只给场景和人名，线索/检定/NPC 细节要看再调 context，省 token。"""
        place, node_id = self._get("place"), self._get("node")
        routes = [f"{r['to']} {r['name']} {r['days']}天" for r in self._routes_from(place)]
        out = {"place": self._place(place, full=not node_id), "routes": routes}
        if node_id:
            node = self.nodes[node_id]
            npcs = node.get("npcs") or []
            if brief:
                out["node"] = {"id": node_id, "name": node.get("name"), "scene": node.get("scene"),
                               "revisit": "来过：线索、检定、NPC 细节要用再调 context"}
                out["npcs"] = [_name(x.get("name")) or self._place(x["ref"]).get("name", x.get("ref"))
                               for x in npcs]
            else:
                out["node"] = {k: node.get(k) for k in ("id", "name", "region", "scene", "clues", "checks")}
                out["npcs"] = [{"id": x["ref"], **{k: v for k, v in self._place(x["ref"]).items() if k != "id"}}
                               if "ref" in x and x["ref"] in self.world["entries"] else x for x in npcs]
            out["exits"] = [f"{e['to']}（{e.get('days', 0)}天）：{e.get('how', '')}" for e in node.get("exits") or []]
        else:
            out["node"] = None
        out["clocks"] = {r[0]: {"value": r[1], "max": r[2]}
                         for r in self.db.execute("SELECT id,value,max FROM clocks")}
        return out

    def context(self):
        """当前回合需要的全部信息。"""
        self._need()
        facts = [{"id": r[0], "text": r[1], "tags": r[2]} for r in
                 self.db.execute("SELECT id,text,tags FROM facts ORDER BY id DESC LIMIT 8")]
        out = {"save": self.save, "day": self._get("day"), **self._scene()}
        if self.adv:
            start_place = self.nodes[self.adv["start"]].get("location")
            out["adventure"] = {
                "id": self._get("adventure"), "title": self.adv.get("title"), "ended": self._get("ended"),
                "endings": self.adv.get("endings"),
                "clock_desc": {k["id"]: k.get("desc") for k in self.adv.get("clocks") or []},
                "anchors_fired": [r[0] for r in self.db.execute("SELECT id FROM anchors_fired ORDER BY seq")],
                "visited": [r[0] for r in self.db.execute("SELECT node FROM visits ORDER BY first_seq")],
            }
            if not self._get("node") and not out["adventure"]["visited"]:
                out["adventure"]["starts_at"] = self._place(start_place)
        else:
            out["adventure"] = None
        out["character"] = self._char_view()
        out["recent_facts"] = facts
        return out

    # ---------- 掷骰与检定 ----------
    def roll(self, expr, reason=""):
        self._need()
        total, parts = roll_expr(expr, self.rng)
        self._log("roll", f"{expr}={total} {reason}")
        self.db.commit()
        return {"expr": expr, "total": total, "parts": parts, "reason": reason}

    def check(self, skill, dc, advantage="none", reason=""):
        self._need()
        if advantage not in ("none", "adv", "dis"):
            raise ValueError("advantage 只能是 none / adv / dis")
        c = self._get("character")
        mod = int(c.get("mods", {}).get(skill, 0))
        rolls = [self.rng.randint(1, 20) for _ in range(1 if advantage == "none" else 2)]
        kept = max(rolls) if advantage == "adv" else min(rolls)
        total = kept + mod
        ok = total >= int(dc)
        self._log("check", f"{skill} DC{dc} {rolls}->{kept}{mod:+d}={total} {'成功' if ok else '失败'} {reason}")
        self.db.commit()
        return {"skill": skill, "dc": int(dc), "rolls": rolls, "kept": kept, "mod": mod,
                "total": total, "success": ok, "natural": kept if kept in (1, 20) else None,
                "mod_known": skill in c.get("mods", {})}

    # ---------- 角色 ----------
    def _apply_level(self, c):
        """xp 过了门槛就升级：加 HP 上限（当前 HP 同步加）。返回升级记录。"""
        ups = []
        lu = self.rules.get("level_up") or {}
        while c.get("level", 1) < self._level_for(c.get("xp", 0)):
            c["level"] = c.get("level", 1) + 1
            gain = int(lu.get("max_hp", 0))
            c["max_hp"] += gain
            c["hp"] += gain
            ups.append({"level": c["level"], "max_hp": c["max_hp"], "skill_points": lu.get("skill_points", 0)})
            self._log("level", f"升到 {c['level']} 级，HP 上限 +{gain}")
        return ups

    def adjust(self, field, delta, reason=""):
        self._need()
        c = self._get("character")
        field = {"jink": "money"}.get(field, field)   # 老字段名
        if field not in ("hp", "money", "xp"):
            raise ValueError("adjust 只能改 hp / money / xp；其他字段用 set_field")
        old = int(c.get(field, 0))
        new = old + int(delta)
        if field == "money" and new < 0:
            raise ValueError(f"钱不够：有 {old}，要花 {-int(delta)}")
        if field == "xp" and new < 0:
            raise ValueError("xp 不能是负数")
        if field == "hp":
            new = max(0, min(new, int(c.get("max_hp", new))))
        c[field] = new
        out = {"field": field, "old": old, "new": new}
        if field == "xp":
            ups = self._apply_level(c)
            if ups:
                out["level_up"] = ups
                out["note"] = "升级了：让玩家每级挑 skill_points 个技能 +1，用 set_field mods.<技能> 记"
        self._set("character", c)
        self._log("adjust", f"{field} {old}->{new} {reason}")
        self.db.commit()
        if field == "hp" and new == 0:
            out["warning"] = "HP 归零：按规则包处理倒地/濒死"
        return out

    def set_field(self, field, value):
        """建卡用：name / max_hp / ac / notes / 以及 mods.<技能>（如 mods.stealth）。"""
        self._need()
        c = self._get("character")
        if field.startswith("mods."):
            c.setdefault("mods", {})[field[5:]] = int(value)
        elif field in ("name", "max_hp", "ac", "notes"):
            c[field] = value if field in ("name", "notes") else int(value)
        else:
            raise ValueError("set_field 只能改 name / max_hp / ac / notes / mods.<技能>")
        self._set("character", c)
        self._log("set", f"{field}={value}")
        self.db.commit()
        return c

    def inventory(self, add=None, remove=None):
        self._need()
        c = self._get("character")
        inv = c.setdefault("inventory", [])
        if remove:
            if remove not in inv:
                raise ValueError(f"身上没有 {remove}。现有：{inv}")
            inv.remove(remove)
            self._log("item", f"- {remove}")
        if add:
            inv.append(add)
            self._log("item", f"+ {add}")
        self._set("character", c)
        self.db.commit()
        return inv

    # ---------- 计数器 ----------
    def clock_advance(self, cid, n=1, reason=""):
        self._need()
        out = self._set_clock(cid, n, reason)
        out["just_fired"] = self._fire_anchors()
        self.db.commit()
        return out

    # ---------- 事实与日志 ----------
    def fact_add(self, text, tags=""):
        self._need()
        cur = self.db.execute("INSERT INTO facts(text,tags) VALUES(?,?)", (text, tags))
        self.db.commit()
        return {"id": cur.lastrowid}

    def fact_search(self, query, limit=10):
        self._need()
        q = f"%{query}%"
        rows = self.db.execute("SELECT id,text,tags FROM facts WHERE text LIKE ? OR tags LIKE ? "
                               "ORDER BY id DESC LIMIT ?", (q, q, int(limit)))
        return [{"id": r[0], "text": r[1], "tags": r[2]} for r in rows]

    def log_line(self, speaker, text):
        self._need()
        self._log(f"say:{speaker}", text)
        self.db.commit()
        return {"ok": True}

    def log_tail(self, n=20):
        self._need()
        rows = self.db.execute("SELECT id,kind,text FROM log ORDER BY id DESC LIMIT ?", (int(n),))
        return [{"id": r[0], "kind": r[1], "text": r[2]} for r in rows][::-1]

    def end_game(self, ending):
        """冒险结局：发结局 xp。存档不结束，之后可以自由探索或 start_adventure。"""
        self._need()
        if not self.adv:
            raise ValueError("现在没有进行中的冒险")
        if self._get("ended"):
            raise ValueError(f"这个冒险已经结局了：{self._get('ended')}")
        ends = {e["id"]: e for e in self.adv.get("endings") or []}
        if ending not in ends:
            raise ValueError(f"没有结局 {ending}。可选：{list(ends)}")
        self._set("ended", ending)
        self._log("end", ending)
        self.db.commit()
        out = {"ended": ending, "next": "冒险结束，角色还在世界里：可以自由探索，或 start_adventure 接新冒险"}
        xp = int(ends[ending].get("xp", 0))
        if xp:
            out["xp"] = self.adjust("xp", xp, f"结局 {ending}")
        return out

    # ---------- 查设定（含语音纠错） ----------
    def lookup(self, term, limit=3, world=None):
        """按英文名 / 中文名 / 别名 / 语音误识别查世界包。没开游戏时查 world（只有一个世界包时可以不填）。
        词条和它指向的条目合成一条返回（不重复），默认最多 3 条。"""
        if world and (not self.world or self.world["meta"].get("id") != world) and not self.db:
            self._load_world(world)
        if not self.world:
            ids = [w["id"] for w in self.catalog()]
            if len(ids) != 1:
                raise ValueError(f"还没开游戏，要指定 world：{ids}")
            self._load_world(ids[0])
        q = _norm(term)
        exact, partial = [], []

        def keys_of_term(t):
            return [t.get("en"), t.get("zh")] + list(t.get("misheard") or [])

        def keys_of_entry(e):
            n = e.get("name") or {}
            return [e["id"], n.get("en"), n.get("zh")] + list(e.get("aliases") or [])

        for t in self.world["terms"]:
            ks = [_norm(k) for k in keys_of_term(t) if k]
            hit = {k: t.get(k) for k in ("ref", "zh", "en", "kind", "meaning")}
            e = self.world["entries"].get(t.get("ref"))
            if e:
                hit["summary"] = e.get("summary")
            (exact if q in ks else partial if any(q in k or k in q for k in ks if len(k) > 1) else []).append(hit)
        for eid, e in self.world["entries"].items():
            ks = [_norm(k) for k in keys_of_entry(e) if k]
            n = e.get("name") or {}
            hit = {"id": eid, "zh": n.get("zh"), "en": n.get("en"), "summary": e.get("summary")}
            (exact if q in ks else partial if any(q in k for k in ks) else []).append(hit)
        out, seen = [], set()
        for h in exact + partial:
            key = h.get("ref") or h.get("id") or h.get("en")
            if key not in seen:
                seen.add(key)
                out.append(h)
        return out[:int(limit)]


DM_RULES = """你是单人跑团的 DM，玩家多半用语音说话。规则：
0. 开局先 catalog 看有哪些世界包和冒险，跟玩家快速建卡，再 new_game；接着玩就 list_saves + load_game。
   new_game / load_game 返回的 truths 和 dm_notes 是这个世界的铁律和给 DM 的叮嘱，整局都要遵守。
1. 按最近一次工具返回讲：有 node 就按 node 的 scene / npcs / clues 讲；没有 node 就是自由探索，
   按 place 的介绍和 hooks 讲，routes 是从这里能去哪、几天。
   省 token：不要每回合调 context，move 的返回就够用；只在开局、读档、回到来过的节点要看细节、
   或者记不清角色卡和事实时才调 context。
2. 一切数字只能通过工具改：掷骰 roll / check，HP 钱 xp 用 adjust，物品 inventory，计数器 clock_advance，
   时间 advance_time。不准口头宣布数值变化而不调工具。工具报错就照实告诉玩家。
3. 开放世界：玩家想去哪都可以，不要用「不在这次冒险里」拒绝他。
   - move 能去：当前节点的 exits、冒险里的任何节点、地图上任何地点；路线和天数引擎自动算，时间自动推。
   - 地图上没有的地方先 lookup；还是没有就 place_add 临时建一个（挨着哪、几天路），然后 move。
   - 出发前用一句话说清代价：要走几天、哪个计数器会涨、主线会怎样。玩家点头就走。
4. 时间：路上的天数 move 自动算；原地等待、睡觉用 advance_time（睡觉加 rest=true 回满血）。
   计数器写了 per_day 的会跟着时间自动走，just_fired 里有锚点事件时必须讲出来。
5. 成长：打赢一场、解决难题时用 adjust xp 发（参考规则包 xp_guide）；结局 end_game 自动发 xp。
   返回 level_up 时恭喜玩家，让他挑技能 +1，用 set_field mods.<技能> 记。
6. 语音：一次只讲一个节拍，约 120 字、30 秒念完；不用表格和长清单；选项用一句话说完；
   掷骰结果和数值放进句子里，不念一串数字。
7. 玩家说的专有名词可能被语音识别听成发音相近的别的字：听不懂先用 lookup。
8. 不可逆的选择（卖东西给恶魔、杀人、走单向门、结局）先跟玩家确认一次。
9. 玩家知道的重要新事实用 fact_add 记下来；dm_notes 里说永远不揭晓的秘密就永远不揭晓。
10. 冒险结局调 end_game。结局后存档不结束：角色可以继续自由探索，或者 start_adventure 接下一个冒险。"""

mcp = FastMCP("ai-dm", instructions=DM_RULES)
eng = Engine()


@mcp.tool()
def catalog() -> str:
    """有哪些世界包、每个世界有哪些冒险（id、标题、等级、开场）。开局前先看这个。"""
    return _out(eng.catalog())


@mcp.tool()
def new_game(save: str, world: str, adventure: str | None = None, character: dict | None = None) -> str:
    """开新存档。world / adventure 用 catalog 里的 id；adventure 不填就是不带冒险、在地图起点自由探索。
    character 例：{"name":"阿笛","max_hp":12,"hp":12,"ac":13,"money":20,"mods":{"stealth":4,"persuasion":2}}"""
    return _out(eng.new_game(save, world, adventure, character))


@mcp.tool()
def load_game(save: str | None = None) -> str:
    """读档；不填就读上次的存档。"""
    return _out(eng.load_game(save))


@mcp.tool()
def list_saves() -> str:
    """列出所有存档。"""
    return _out(eng.list_saves())


@mcp.tool()
def context() -> str:
    """全量信息：天数、地点、能去哪、冒险节点、计数器、角色卡（含等级）、最近事实。"""
    return _out(eng.context())


@mcp.tool()
def move(to: str) -> str:
    """去一个地方：当前节点的出口、冒险节点 id、或地图上任何地点 id。自动算路线和天数、推时间、触发锚点。
    只返回到达后的场景；要角色卡和事实再调 context。"""
    return _out(eng.move(to))


@mcp.tool()
def advance_time(days: int, reason: str = "", rest: bool = False) -> str:
    """原地过几天（等待、养伤、睡觉）。rest=true 回满血。按天走的计数器会自动推。"""
    return _out(eng.advance_time(days, reason, rest))


@mcp.tool()
def place_add(id: str, name: str, near: str, days: int, summary: str = "", how: str = "") -> str:
    """临时建一个地图外的地点（比如外域某个无名村子），连到已知地点 near，相距 days 天。存进存档。"""
    return _out(eng.place_add(id, name, near, days, summary, how))


@mcp.tool()
def start_adventure(adventure: str) -> str:
    """上一个冒险结局后，接一个新冒险包。角色不在起点时，node 为空、adventure.starts_at 告诉你起点在哪。"""
    return _out(eng.start_adventure(adventure))


@mcp.tool()
def roll(expr: str, reason: str = "") -> str:
    """掷骰，例 1d20+3、2d6、d8-1。"""
    return _out(eng.roll(expr, reason))


@mcp.tool()
def check(skill: str, dc: int, advantage: str = "none", reason: str = "") -> str:
    """技能检定或豁免：d20 + 角色卡 mods[skill] 对 DC。advantage: none / adv / dis。"""
    return _out(eng.check(skill, dc, advantage, reason))


@mcp.tool()
def adjust(field: str, delta: int, reason: str = "") -> str:
    """改 hp / money / xp（加减）。钱不够会报错，HP 不超过上限也不低于 0；xp 过门槛自动升级。"""
    return _out(eng.adjust(field, delta, reason))


@mcp.tool()
def set_field(field: str, value: str) -> str:
    """建卡和升级加点：name / max_hp / ac / notes / mods.<技能>。"""
    return _out(eng.set_field(field, value))


@mcp.tool()
def inventory(add: str | None = None, remove: str | None = None) -> str:
    """加或删一件物品，返回当前物品栏。"""
    return _out(eng.inventory(add, remove))


@mcp.tool()
def clock_advance(clock: str, n: int = 1, reason: str = "") -> str:
    """手动推进计数器（可负数回退），封顶 max，可能触发锚点。按天走的计数器不用手推。"""
    return _out(eng.clock_advance(clock, n, reason))


@mcp.tool()
def fact_add(text: str, tags: str = "") -> str:
    """记一条本局确定的事实（玩家知道了什么、答应了谁什么）。"""
    return _out(eng.fact_add(text, tags))


@mcp.tool()
def fact_search(query: str) -> str:
    """按关键词查已记的事实。"""
    return _out(eng.fact_search(query))


@mcp.tool()
def lookup(term: str, world: str | None = None) -> str:
    """查设定：英文名、中文名、别名、语音误识别都能查。没开游戏时也能用（有多个世界包时要填 world）。"""
    return _out(eng.lookup(term, world=world))


@mcp.tool()
def log_line(speaker: str, text: str) -> str:
    """记一句原话（player / dm）。"""
    return _out(eng.log_line(speaker, text))


@mcp.tool()
def log_tail(n: int = 20) -> str:
    """最近 n 条日志（移动、时间、掷骰、数值变化、原话）。"""
    return _out(eng.log_tail(n))


@mcp.tool()
def end_game(ending: str) -> str:
    """宣布冒险结局（冒险包 endings 里的 id），自动发结局 xp。存档不结束。"""
    return _out(eng.end_game(ending))


if __name__ == "__main__":
    mcp.run()
