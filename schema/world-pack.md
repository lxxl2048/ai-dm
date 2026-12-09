# 世界包格式 v0

一个设定 = `worlds/<id>/` 下的一组 YAML。引擎只认这个格式，不认识任何具体设定。

## 文件

| 文件 | 放什么 |
|---|---|
| `world.yaml` | 设定总览：名字、基调、世界铁律、默认规则包、来源 |
| `planes.yaml` | 大区域（位面、大陆、国家……按设定叫法） |
| `locations.yaml` | 具体地点（城区、地标、门镇） |
| `factions.yaml` | 势力 |
| `npcs.yaml` | 人物 |
| `peoples.yaml` | 种族 / 族群 |
| `concepts.yaml` | 世界运转的规律（魔法原理、宇宙法则），AI 讲故事时不能违反 |
| `glossary.yaml` | 专有名词表：给语音识别纠错 + 统一译名 |
| `map.yaml` | 世界地图：起点和地点之间的路、走几天（见下） |

## 通用条目字段

`planes` / `locations` / `factions` / `npcs` / `peoples` / `concepts` 每个文件顶层都是 `entries:` 列表，每条：

```yaml
- id: sigil                     # 必填，小写 kebab-case，全包唯一
  name: {zh: 印记城, en: Sigil}  # 必填
  aliases: [City of Doors, 门之城]
  kind: city                    # 自由填，比如 plane / ward / faction / person / race / law
  summary: 一两句话说清它是什么   # 必填，中文，自己的话
  details:                      # 要点，一条一句
    - ...
  relations:                    # 指向其他条目的 id
    - {to: lady-of-pain, kind: ruled_by}
  hooks:                        # 冒险钩子：能直接拿来开剧情的点
    - ...
  secrets:                      # 玩家一开始不知道的事，DM 才能看
    - ...
  tags: [hub]
  sources: [https://...]        # 必填，至少一个
  confidence: high              # high / med / low：事实或中文译名有多大把握
```

`relations.kind` 常用值：`located_in` `connects_to` `ruled_by` `leads` `member_of` `ally` `enemy` `rival` `headquarters` `native_to` `worships`。可以自造，但要用英文 snake_case。

## glossary.yaml

```yaml
terms:
  - en: Sigil
    zh: 印记城
    ref: sigil                  # 对应条目 id，没有就省略
    kind: place                 # place / faction / person / race / slang / concept
    meaning: 一句话解释（黑话尤其要写）
    misheard: [西久, 西吉尔]     # 语音识别可能听成什么
    confidence: high
```

## map.yaml

```yaml
start: sigil                    # 不带冒险开新存档时站在哪
routes:                         # 双向；两端都要是条目 id
  - {from: hopeless, to: torch, days: 7, how: 沿外域大路走, confidence: low}
```

引擎还会按 `relations` 自动连 0 天的路，不用写进 map：

- `located_in` 指向 `kind: city` 或 `kind: ward` 的条目（城里走动）
- `gate_to`（门镇穿过大门进位面）

地图上没有的地方，跑团时 DM 用 `place_add` 临时加，存在存档里。

## 写条目的规矩

- 用自己的话概括，不搬原文
- 版本冲突（2e 和 5e 说法不同）写进 `details`，注明哪个版本
- 中文译名没有公认说法就标 `confidence: low`，后面统一改
