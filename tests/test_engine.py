"""引擎自测：python tests/test_engine.py（不需要 pytest）。用仓库自带的原创示例 demo 世界和 sunken-bell 冒险。"""
import random
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
from server import Engine, _out, roll_expr  # noqa: E402


def raises(fn, frag):
    try:
        fn()
    except ValueError as e:
        assert frag in str(e), (frag, str(e))
        return
    raise AssertionError(f"应该报错: {frag}")


def new_engine(d, seed=1):
    # content=[]：只用本仓库的内容，不受 AI_DM_CONTENT 环境变量影响
    return Engine(saves_dir=d, rng=random.Random(seed), content=[])


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    rng = random.Random(7)

    # 掷骰解析
    for _ in range(200):
        t, parts = roll_expr("2d6+3", rng)
        assert 5 <= t <= 15 and len(parts[0]["rolls"]) == 2
        t, _ = roll_expr("d20 - 1", rng)
        assert 0 <= t <= 19
    raises(lambda: roll_expr("2x6", rng), "看不懂")
    raises(lambda: roll_expr("1d20+abc", rng), "看不懂")
    raises(lambda: roll_expr("500d6", rng), "超范围")

    # 工具返回给模型的是紧凑 JSON：不缩进、中文不转义、去掉空值
    s = _out({"a": None, "b": [], "c": {}, "d": 0, "e": False, "f": "中文", "g": [{"h": None}]})
    assert s == '{"d":0,"e":false,"f":"中文","g":[{}]}', s

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        eng = new_engine(d)
        raises(eng.context, "还没有进行中的游戏")
        raises(lambda: eng.new_game("../evil", "demo", "sunken-bell", {}), "存档名")
        raises(lambda: eng.new_game("x", "nope", None, {}), "没有世界包")

        # 目录；没开游戏也能 lookup（多个世界包时要指定 world）
        cat = eng.catalog()
        demo = [w for w in cat if w["id"] == "demo"][0]
        assert demo["name"] == "雾港" and demo["adventures"][0]["id"] == "sunken-bell", cat
        assert eng.lookup("五港", world="demo")[0]["ref"] == "mistharbor"

        ctx = eng.new_game("t1", "demo", "sunken-bell",
                           {"name": "阿笛", "hp": 12, "max_hp": 12, "jink": 20, "mods": {"stealth": 4}})
        assert ctx["node"]["id"] == "lighthouse" and ctx["just_fired"] == []
        assert ctx["place"]["id"] == "old-lighthouse" and ctx["day"] == 0
        assert ctx["clocks"]["fog"]["value"] == 0
        assert ctx["character"]["money"] == 20 and "jink" not in ctx["character"], "老字段名 jink 转成 money"
        assert ctx["character"]["level"] == 1 and ctx["character"]["next_level_xp"] == 300
        assert "dm_rules" in ctx and ctx["currency"] == "铜板" and ctx["dm_notes"], "开局带上 DM 规则和世界规矩"
        raises(lambda: eng.new_game("t1", "demo", "sunken-bell", {}), "已存在")

        # 地图：不认识的地点、没路的地点
        raises(lambda: eng.move("atlantis"), "不认识地点")
        raises(lambda: eng.move("far-isle"), "没有从")
        # 出口带天数；没过 a-dive 的计数器不按天走
        r = eng.move("village")
        assert [a["id"] for a in r["just_fired"]] == ["a-fog"], r["just_fired"]
        assert r["days"] == 2 and r["day"] == 2 and r["clock_ticks"] == []
        assert r["place"]["id"] == "reed-village"
        assert "character" not in r, "move 只返回场景，不返回整份 context"
        r = eng.move("lighthouse")
        # 回到来过的节点只给简报（省 token），细节在 context 里
        assert "revisit" in r["node"] and "clues" not in r["node"] and r["npcs"][0] == "温婆", r
        assert "clues" in eng.context()["node"]
        r = eng.move("village")
        assert r["just_fired"] == [], "锚点只能触发一次"
        assert eng.context()["day"] == 6

        # 钱和 HP
        raises(lambda: eng.adjust("money", -25, "买船票"), "钱不够")
        assert eng.adjust("jink", -10)["new"] == 10   # 老字段名还能用
        assert eng.adjust("hp", -50)["new"] == 0
        assert eng.adjust("hp", 99)["new"] == 12
        raises(lambda: eng.adjust("ac", 1), "只能改")

        # 检定
        for adv in ("none", "adv", "dis"):
            c = eng.check("stealth", 13, adv)
            assert c["total"] == c["kept"] + 4 and c["success"] == (c["total"] >= 13)
            if adv == "adv":
                assert c["kept"] == max(c["rolls"])
            if adv == "dis":
                assert c["kept"] == min(c["rolls"])
        assert eng.check("religion", 12)["mod_known"] is False

        # 计数器按天自动走，触发锚点，链式 after
        eng.move("hall")
        assert "a-dive" in eng.context()["adventure"]["anchors_fired"]
        r = eng.move("crypt")                         # 出口 1 天
        assert r["clock_ticks"][0]["new"] == 1 and r["just_fired"] == []
        eng.adjust("hp", -5)
        r = eng.advance_time(1, "在钟窖里歇了一晚", rest=True)
        assert r["hp"] == {"old": 7, "new": 12} and r["clock_ticks"][0]["new"] == 2
        assert [a["id"] for a in r["just_fired"]] == ["a-toll"]
        raises(lambda: eng.advance_time(-1), "时间不能倒流")
        assert eng.clock_advance("fog", -1)["new"] == 1
        assert eng.clock_advance("fog", 5)["new"] == 3   # 封顶
        raises(lambda: eng.clock_advance("nope"), "没有计数器")

        # 开放世界：从钟窖直接回雾港，路线和天数引擎算
        day0 = eng.context()["day"]
        r = eng.move("mistharbor")
        assert r["node"] is None and r["days"] == 3, r   # 钟窖 -> 沉殿 1 -> 苇村 0 -> 雾港 2
        assert r["path"][0] == "钟窖" and r["path"][-1] == "雾港", r["path"]
        assert eng.context()["day"] == day0 + 3 and r["place"]["hooks"]
        assert any(x.startswith("reed-village ") for x in r["routes"]), r["routes"]
        # 临时地点
        raises(lambda: eng.place_add("Bad Id", "x", "mistharbor", 1), "地点 id")
        raises(lambda: eng.place_add("mill", "磨坊", "nowhere", 1), "不认识")
        raises(lambda: eng.place_add("far-isle", "x", "mistharbor", 1), "已经有了")
        r = eng.place_add("mill", "风车磨坊", "mistharbor", 2, "路边的磨坊", "沿河往上游走")
        assert r["routes"] == ["mistharbor 雾港 2天"], r["routes"]
        assert eng.move("mill")["days"] == 2
        # 去冒险节点（不是出口）也行：自动进场，之前的锚点照常触发
        r = eng.move("lighthouse")
        assert r["node"]["id"] == "lighthouse" and r["days"] == 2, r   # 磨坊 2 + 城里 0
        assert [a["id"] for a in r["just_fired"]] == ["a-echo"], r["just_fired"]

        # xp 和升级
        raises(lambda: eng.adjust("xp", -1), "不能是负数")
        assert "level_up" not in eng.adjust("xp", 299)
        r = eng.adjust("xp", 1, "打赢一场")
        assert r["level_up"] == [{"level": 2, "max_hp": 18, "skill_points": 1}], r
        c = eng.context()["character"]
        assert c["level"] == 2 and c["hp"] == 18 and c["next_level_xp"] == 900

        # 物品、事实、建卡
        assert eng.inventory(add="钟绳") == ["钟绳"]
        raises(lambda: eng.inventory(remove="钥匙"), "身上没有")
        eng.fact_add("温婆想要钟回家", "温婆")
        assert eng.fact_search("温婆")[0]["text"] == "温婆想要钟回家"
        assert eng.set_field("mods.religion", "3")["mods"]["religion"] == 3
        raises(lambda: eng.set_field("hp", "99"), "只能改")

        # 语音纠错查设定；词条和条目不重复
        assert eng.lookup("瘟婆")[0]["ref"] == "keeper-wen"
        assert eng.lookup("Drowned Hall")[0].get("ref") == "drowned-hall"
        hits = eng.lookup("雾港")
        keys = [h.get("ref") or h.get("id") for h in hits]
        assert len(hits) <= 3 and len(keys) == len(set(keys)) and hits[0]["summary"], hits

        # 结局发 xp；存档不结束
        raises(lambda: eng.start_adventure("sunken-bell"), "还没结局")
        raises(lambda: eng.end_game("e-nope"), "没有结局")
        r = eng.end_game("e-ring")
        assert r["xp"]["new"] == 600 and "level_up" not in r["xp"], r
        raises(lambda: eng.end_game("e-ring"), "已经结局")
        assert eng.advance_time(1)["clock_ticks"] == [], "结局后计数器不再按天走"
        days_before = eng.context()["day"]
        eng.move("reed-village")   # 结局后照样能在世界里走
        eng2 = new_engine(d)
        ctx = eng2.load_game()
        assert ctx["save"] == "t1" and ctx["node"]["id"] == "village" and "dm_rules" in ctx
        assert ctx["adventure"]["ended"] == "e-ring" and ctx["day"] == days_before + 2
        assert ctx["character"]["money"] == 10 and ctx["character"]["level"] == 2
        assert ctx["clocks"]["fog"]["value"] == 3
        assert any(r["to"] == "mill" for r in eng2._routes_from("mistharbor")), "临时地点存进了存档"
        assert any(x["kind"] == "check" for x in eng2.log_tail(80))
        # 接新冒险：计数器重置；角色不在起点时 node 为空，告诉 DM 起点在哪
        ctx = eng2.start_adventure("sunken-bell")
        assert ctx["node"] is None and ctx["adventure"]["starts_at"]["id"] == "old-lighthouse"
        assert ctx["clocks"]["fog"]["value"] == 0 and ctx["adventure"]["ended"] is None
        r = eng2.move("lighthouse")
        assert r["node"]["id"] == "lighthouse" and r["just_fired"] == []
        eng.db.close()
        eng2.db.close()

        # 不带冒险开局：在地图起点自由探索
        eng3 = new_engine(d, seed=2)
        ctx = eng3.new_game("t2", "demo", None, {"name": "流浪者"})
        assert ctx["place"]["id"] == "mistharbor" and ctx["node"] is None and ctx["adventure"] is None
        assert "hooks" in ctx["place"] and len(ctx["routes"]) == 2
        raises(lambda: eng3.end_game("e-ring"), "没有进行中的冒险")
        assert eng3.move("reed-village")["days"] == 2

        # 老存档（没有 place / day / level，钱还叫 jink）读档时补上
        eng3.new_game("t3", "demo", "sunken-bell", {"name": "老档", "xp": 950})
        eng3.db.execute("DELETE FROM meta WHERE k IN ('place','day','rules')")
        c = eng3._get("character")
        del c["level"]
        c["jink"] = c.pop("money")
        eng3._set("character", c)
        eng3.db.commit()
        eng4 = new_engine(d)
        ctx = eng4.load_game("t3")
        assert ctx["place"]["id"] == "old-lighthouse" and ctx["day"] == 0
        assert ctx["character"]["level"] == 3 and ctx["character"]["money"] == 10
        eng3.db.close()
        eng4.db.close()

        # 额外内容目录（AI_DM_CONTENT）：私有设定包放在别处也能找到
        extra = Path(d) / "extra"
        (extra / "worlds" / "tiny").mkdir(parents=True)
        (extra / "worlds" / "tiny" / "world.yaml").write_text(
            "id: tiny\nname: {zh: 小世界}\nstart: hut\n"
            "entries:\n  - {id: hut, name: {zh: 小屋}, summary: s, sources: [x]}\n", encoding="utf-8")
        eng5 = Engine(saves_dir=d, content=[extra])
        assert {w["id"] for w in eng5.catalog()} >= {"tiny", "demo"}
        assert eng5.new_game("t4", "tiny", None, {})["place"]["id"] == "hut"
        eng5.db.close()

    print("engine tests ok")


if __name__ == "__main__":
    main()
