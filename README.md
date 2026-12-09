# ai-dm：通用 AI DM 引擎

> A rules-and-state engine (MCP server) that lets any MCP-capable AI run a solo tabletop RPG.
> The AI tells the story; the engine owns every number — dice, HP, money, XP, items, clocks,
> time, location. Content (worlds, adventures, rules) is plain YAML. Docs and sample content are in Chinese.

任何设定集或小说拆成 YAML 丢进来，就能让 AI 当 DM 跑一局单人跑团，适合用语音玩。

- **AI 只讲故事，数字全归引擎**：掷骰、检定、HP、钱、xp 和升级、物品、计数器、时间、所在位置，只能通过工具改，存进 SQLite 存档
- **开放世界**：角色站在世界地图上，想去哪都行，路上几天、计数器涨多少引擎自动算；冒险包是叠在地点上的任务，结局后存档不结束
- **任何支持 MCP 的 AI 都能用**：Claude Code、Claude Desktop、Cursor、VS Code、Gemini CLI、Codex CLI、Windsurf……配置见 [docs/clients.md](docs/clients.md)
- **省 token**：工具返回紧凑 JSON，回到来过的场景只给简报

## 快速开始

```bash
git clone https://github.com/lxxl2048/ai-dm.git
cd ai-dm
pip install -r requirements.txt
python tests/test_engine.py        # 应该输出 engine tests ok
```

然后把 `.mcp.json.example` 复制成 `.mcp.json`（Claude Code 用），或者按 [docs/clients.md](docs/clients.md) 配到你用的客户端里。
对 AI 说「开一局沉钟」，它会先调 `catalog` 看有什么可玩，跟你建卡，再 `new_game` 开局。下次说「接着玩」就会 `load_game`。

## 自带内容

| 内容 | 说明 |
|---|---|
| `worlds/demo/` | 原创示例世界《雾港》：一座终年起雾的港口城、盐沼边的村子、沼底的沉殿 |
| `adventures/demo/sunken-bell.yaml` | 原创示例冒险《沉钟》，1–2 级，四个场景 |
| `rules/dnd5e.yaml` | D&D 5e 简化版：xp 门槛，每级 HP 上限 +6、挑 1 个技能 +1 |

## 用自己的设定

照 `worlds/demo/` 的样子写一个世界包，格式见 [schema/world-pack.md](schema/world-pack.md)；冒险包格式见 [schema/adventure-pack.md](schema/adventure-pack.md)。写完先校验：

```bash
python tools/check_pack.py worlds/<你的世界> adventures/<你的世界>/<冒险>.yaml
```

设定包可以放在仓库外面（比如有版权、只想自己用的）：把那个目录加进环境变量 `AI_DM_CONTENT`，目录下照样是 `worlds/`、`adventures/`、`rules/`，多个目录用系统路径分隔符隔开（Windows 是 `;`）。存档目录用 `AI_DM_SAVES` 改，默认是 `saves/`。

## 工具一览

| 工具 | 做什么 |
|---|---|
| `catalog` | 有哪些世界和冒险 |
| `new_game` / `load_game` / `list_saves` | 开存档、读档（会带上 DM 规则和这个世界的铁律） |
| `context` | 全量信息：地点、场景、计数器、角色卡、最近事实 |
| `move` | 去出口、冒险节点或地图上任意地点；自动算路线和天数、推时间、触发锚点 |
| `advance_time` | 原地过几天，`rest=true` 回满血 |
| `place_add` | 临时建一个地图外的地点 |
| `start_adventure` / `end_game` | 接新冒险 / 宣布结局（自动发 xp） |
| `roll` / `check` | 掷骰 / d20 检定（优势、劣势） |
| `adjust` / `set_field` / `inventory` | 改 HP、钱、xp / 建卡和升级加点 / 物品 |
| `clock_advance` | 手动推计数器 |
| `fact_add` / `fact_search` | 记下和查本局确定的事实 |
| `lookup` | 查设定，支持别名和语音误识别 |
| `log_line` / `log_tail` | 记原话 / 看最近日志 |

## 目录

| 路径 | 是什么 |
|---|---|
| `engine/server.py` | 引擎 MCP server（单文件） |
| `schema/` | 世界包、冒险包格式说明 |
| `worlds/`、`adventures/`、`rules/` | 内容（YAML） |
| `tests/test_engine.py` | 引擎自测：`python tests/test_engine.py` |
| `tools/check_pack.py` | 内容校验；`--selftest` 跑自测 |
| `docs/clients.md` | 各家 MCP 客户端怎么接 |

## 许可

代码和示例内容按 [AGPL-3.0](LICENSE) 发布。`rules/dnd5e.yaml` 里的 xp 门槛等数值取自 D&D 5e SRD（CC-BY-4.0）。
用别人的设定（小说、游戏世界）写世界包时，版权归原作者，请只自己玩，不要公开分发。
