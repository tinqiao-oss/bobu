# Glancery

一眼看清本机上哪个编程智能体在等你、哪些任务在跑、每周额度够不够用。支持 Claude Code、OpenAI Codex 和 Google Antigravity。

不装钩子，也不改这些工具的任何配置。分两部分：

- `glancery` 是 Python 包，负责读取状态，需要 Python 3.10 或更高版本，没有其他依赖。
- [桌面小窗](desktop/README.md)负责显示，目前只支持 Windows。

## 使用

```sh
python -m pip install .
glancery status
```

- `glancery status` 以 JSON 输出当前状态。
- `glancery feed` 在状态有变化时输出一行 JSON，标准输入关闭时退出，桌面小窗用的就是它。向它的标准输入写入 `refresh`，会刷新超过十分钟的额度。
- `glancery refresh-quota [claude|codex|antigravity]` 通过官方命令行工具查询当前额度。

```json
{"rows": [{"id": "claude:…", "source": "claude", "title": "修复构建", "state": "running", "since": 1800000000}],
 "quota": {"claude": {"left": 87.5, "resets": 1800400000}}}
```

`state` 有四种：`running` 在跑，`waiting` 在等你，`done` 刚做完（保留十分钟），`stopped` 停下了。

## 状态从哪来

- Claude Code：从 `~/.claude/sessions/*.json` 读取忙碌、等待你和空闲状态。
- Codex：从会话记录读取任务的开始与结束，以及周额度。它不记录是否在等待批准，等待时仍显示为在跑。
- Antigravity：从会话索引读取最后活动时间。一分钟没有动静就显示为停下，可能是做完了，也可能在等你确认。

这些记录的格式都没有官方文档，工具升级后可能失效。

## 额度

只显示每周额度。Antigravity 有两份：`antigravity` 是 Gemini 模型的，`antigravity_claude` 是其中 Claude 和 GPT 模型共用的。

Codex 通过 `codex app-server` 查询，Antigravity 用 `agy usage --json`，Claude 用 `claude -p "/usage"`，不调用模型。登录由这些工具自己处理，它们可能会连接各自的服务。每家最多五分钟查一次，失败也算一次。查询失败时保留上次的数值。

## 隐私

Glancery 不读取任何凭据，自己也不向外发送数据。对话内容只用到标题、时间和是否被打断。标题可能透露任务主题。

本地只保存最近一次的额度，位置是 Windows 的 `%LOCALAPPDATA%\glancery`、macOS 的 `~/Library/Application Support/glancery` 和 Linux 的 `~/.local/state/glancery`，可用 `GLANCERY_HOME` 更改。

## 开发与许可

运行 `python -m pytest`。测试使用独立的主目录和模拟的查询结果。采用 [MIT 许可证](LICENSE)。
