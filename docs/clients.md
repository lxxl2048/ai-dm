# 接到各家 AI 客户端

引擎是一个标准的 stdio MCP server：`python engine/server.py`。任何支持 MCP 的客户端都能接。

**通用注意事项**

- 先 `pip install -r requirements.txt`，客户端调用的 `python` 要是装了依赖的那个（用虚拟环境的话写它的完整路径）
- 下面的 `/path/to/ai-dm` 换成你的实际路径。Windows 也用正斜杠：`C:/Users/you/ai-dm/engine/server.py`
- Windows 上建议加环境变量 `PYTHONIOENCODING=utf-8`，避免中文乱码
- 设定包放在仓库外面时，加环境变量 `AI_DM_CONTENT`（见 README）
- 引擎自带 DM 规则（MCP 的 server instructions）。有些客户端不读这个，所以 `new_game` / `load_game` 也会把规则返回给 AI。第一次可以直接说：「你是跑团 DM，先调 catalog 看有什么可玩」

> 实测情况：只在 **Claude Code** 上实际跑过一整局。其他客户端是按各家文档的配置格式写的，还没逐个实测，有问题欢迎提 issue。

## Claude Code（已实测）

在仓库目录里：把 `.mcp.json.example` 复制成 `.mcp.json`，开会话时同意启用 `ai-dm`。或者用命令加：

```bash
claude mcp add ai-dm -e PYTHONIOENCODING=utf-8 -- python /path/to/ai-dm/engine/server.py
```

## Claude Desktop

编辑 `claude_desktop_config.json`（设置 → 开发者 → 编辑配置），然后重启：

```json
{
  "mcpServers": {
    "ai-dm": {
      "command": "python",
      "args": ["/path/to/ai-dm/engine/server.py"],
      "env": {"PYTHONIOENCODING": "utf-8"}
    }
  }
}
```

## Cursor

项目里的 `.cursor/mcp.json`，或者全局的 `~/.cursor/mcp.json`：

```json
{
  "mcpServers": {
    "ai-dm": {
      "command": "python",
      "args": ["/path/to/ai-dm/engine/server.py"],
      "env": {"PYTHONIOENCODING": "utf-8"}
    }
  }
}
```

## VS Code（Copilot 代理模式）

项目里的 `.vscode/mcp.json`（注意顶层键是 `servers`）：

```json
{
  "servers": {
    "ai-dm": {
      "type": "stdio",
      "command": "python",
      "args": ["/path/to/ai-dm/engine/server.py"],
      "env": {"PYTHONIOENCODING": "utf-8"}
    }
  }
}
```

## Gemini CLI

`~/.gemini/settings.json`（或项目里的 `.gemini/settings.json`）：

```json
{
  "mcpServers": {
    "ai-dm": {
      "command": "python",
      "args": ["/path/to/ai-dm/engine/server.py"],
      "env": {"PYTHONIOENCODING": "utf-8"}
    }
  }
}
```

## Codex CLI

`~/.codex/config.toml`：

```toml
[mcp_servers.ai-dm]
command = "python"
args = ["/path/to/ai-dm/engine/server.py"]
env = { PYTHONIOENCODING = "utf-8" }
```

## Windsurf

`~/.codeium/windsurf/mcp_config.json`：

```json
{
  "mcpServers": {
    "ai-dm": {
      "command": "python",
      "args": ["/path/to/ai-dm/engine/server.py"],
      "env": {"PYTHONIOENCODING": "utf-8"}
    }
  }
}
```

## Cline / Roo Code 等

在插件的 MCP 设置里加一个 stdio server，内容同上：`command` 填 `python`，`args` 填 `server.py` 的完整路径。
