# 冒险包格式 v0

冒险包 = 一张节点图。每个节点是一个场景（地点 + 人 + 线索 + 出口），AI 当 DM 时每回合只看
「当前节点 + 下一个锚点事件 + 相关事实 + 角色卡」。

完整示例：`adventures/demo/sunken-bell.yaml`。下面的片段有的取自作者自己的私有设定包，只看格式。

文件放在 `adventures/<世界包 id>/<冒险 id>.yaml`，引用的地点、人物、概念都用世界包里的 id。

## 顶层字段

```yaml
id: sunken-bell              # 必填
world: demo                  # 必填，对应 worlds/<id>/
title: {zh: 沉钟, en: The Sunken Bell}
premise: 一两句话的开场（中文）
rule_pack: dnd5e
level: 1-2
start: lighthouse            # 必填，起始节点 id
regions: {harbor: 1, marsh: 1, underwater: 2}   # 自动统计也行，写上方便看比例

places:                      # 冒险自带的地点（世界包里没有的），叠到世界地图上，冒险结束后还在
  - {id: hag-market, name: {zh: 灰姥的集市, en: ...}, region: outer-plane, summary: ...}
routes:                      # 公开的路，move 会自动算；秘密的路（比如哼调子开的门）只写在节点 exits 里
  - {from: hades, to: hag-market, days: 1, how: 沿车辙路走}

clocks:                      # 引擎负责记数，AI 只能通过工具改
  - {id: grayness, max: 3, desc: ...}
  - id: nok-fade
    max: 3
    tick: {per_day: 1, after: a-fade-start}   # 可选：按天自动走；after 写了就等那个锚点触发后才开始

nodes: [...]
anchors: [...]               # 不管玩家做什么都会发生的事件
endings:                     # xp：end_game 时引擎自动发
  - {id: e-rescue, xp: 300, desc: ...}
sources: [...]               # 用到的世界包条目以外的来源
```

## 冒险怎么叠在世界上

- 存档是一个角色的长期战役，角色永远站在世界地图的某个地点上
- 每个节点的 `location` 把它挂在一个地点上（世界包 id 或本冒险 `places` 里的 id）。角色走到那个地点就进入这个节点的场景；离开就是自由探索
- 玩家可以去冒险以外的任何地方，路上的天数会让按天走的计数器照常涨，这就是「可以去，但有代价」
- 结局后存档不结束，可以 `start_adventure` 接下一个冒险

## 节点

```yaml
- id: gatehouse
  name: 门房
  location: gatehouse        # 世界包 id
  region: sigil              # sigil / outlands / outer-plane / other
  scene: 进场时 AI 要描述的东西（要点，不是成稿）
  npcs:
    - {ref: dabus}                           # 世界包里有的
    - {id: nell, name: 内尔, desc: ..., wants: ..., knows: [...]}   # 冒险自带的
  clues:
    - {id: c-drawings, text: ..., points_to: hopeless}
  checks:
    - {what: 读懂达布斯的画谜, skill: investigation, dc: 12, success: ..., fail: ...}
  exits:
    - {to: hopeless, how: 哼着那段调子穿过蜂巢区的旧拱门, days: 0}   # days 默认 0
```

## 规则

- **三线索法则**：除起点外，每个节点至少有 3 条线索指向它（校验脚本会警告）
- `exits.to`、`clues.points_to`、`anchors.at` 必须是本冒险的节点 id
- 每个节点必须有 `location`，而且是世界包 id 或本冒险 `places` 的 id；`npcs.ref` 必须是世界包里的 id
- `places` 的 id 不能跟世界包重名；`routes` 两端要是已知地点；`days`、`xp` 是 ≥ 0 的整数
- 锚点每个只触发一次，由引擎判断。`trigger` 里的条件全部满足才触发：
  `at_node`（主角在这个节点）、`clock` + `gte`（计数器到某个值）、`after`（另一个锚点已触发）。
  没写 `trigger` 时默认是 `{at_node: <at>}`，即第一次到 `at` 节点时触发
- 数值（DC、clock）只写在这里，跑团时由引擎执行，AI 不自己改
