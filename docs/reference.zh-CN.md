# 技术参考

[English](reference.md) · 中文 · [回到 Bobu](../README.zh-CN.md)

写给开发者。只用小窗的话，不需要看这一篇。

## 命令行

Bobu 读取各家状态的部分是一个 Python 包，只需要 Python 3.10 或更高版本，在 Windows、macOS 和 Linux 上都能用。

```sh
python -m pip install .
bobu status
```

| 命令 | 作用 |
|---|---|
| `bobu status` | 用 JSON 输出当前状态。 |
| `bobu feed` | 状态一有变化就输出一行 JSON，标准输入关闭时退出。小窗用的就是它。 |
| `bobu doctor` | 列出哪些正常、哪些不正常，反馈问题时用。 |
| `bobu refresh-quota [claude\|codex\|antigravity\|grok]` | 马上查额度。不写名字就全部查一遍，**包括 Claude**，不管小窗里怎么设置。在 [`config.json`](#configjson) 里关掉的不查。 |
| `bobu claude-check` | 说明 `claude` 命令是按默认方式找到的还是来自 `config.json`，以及设了哪类代理。不会运行 Claude Code，也不会输出代理地址。 |

可以向 `bobu feed` 的标准输入写这几种命令，一行一条：

| 写入 | 作用 |
|---|---|
| `refresh` | 重新查超过十分钟的额度。 |
| `hide grok codex` | 不再读这两家。只写 `hide` 就恢复全部读取。 |
| `claude-quota on`、`claude-quota off` | 开关 Claude 额度，默认关闭。启动时设环境变量 `BOBU_CLAUDE_QUOTA=1`，就一开始是开的。 |

## JSON

```json
{"agents": ["claude", "codex"],
 "rows": [{"id": "claude:…", "source": "claude", "title": "修复构建", "state": "running", "since": 1800000000,
           "model": "Opus 5.6", "context": {"used": 216000, "line": 367000}}],
 "quota": {"claude": {"left": 87.5, "resets": 1800400000, "at": 1799999940, "short": {"left": 0, "resets": 1800010000}}},
 "unreadable": {"state": [], "quota": []}}
```

| 字段 | 意思 |
|---|---|
| `agents` | 这台电脑上用过的智能体。 |
| `rows` | 任务。 |
| `state` | `running` 在跑，`waiting` 在等你，`done` 刚做完，`stopped` 停下了。[上报的任务](#上报自己的任务)是 `running`、`failed` 失败或 `lost` 中途断了。 |
| `model` | 最近一次回答用的型号，或会话选定的型号。不知道时没有这一项。 |
| `context` | `used` 是最近一次回答后上下文有多大，取整到千；`line` 是到多少会压缩。不知道时没有。 |
| `subs` | 任务里正在跑的子智能体，各有 `source` 和 `title`。 |
| `quota` | `left` 是这周还剩百分之几，`resets` 是重置时间，`at` 是读到的时间。`short` 是 5 小时限额，有的套餐才有。 |
| `unreadable` | Bobu 读不懂的智能体：`state` 是状态文件，`quota` 是额度答复。 |
| `missing` | 只在 `bobu feed` 里有：没找到的命令行工具。 |
| `claude_disabled` | 只在 `bobu feed` 里有：`config.json` 是否关掉了 Claude 额度。 |

- 做完、失败和停下的任务保留十分钟。Antigravity 里没回答的提问最多保留一天。
- Antigravity 有两份额度：`antigravity` 是 Gemini 模型的，`antigravity_claude` 是其中 Claude 和 GPT 模型共用的。Grok 从 2.0 起才有周额度。
- 一个智能体用 `codex exec`、`claude -p` 或 `agy -p` 启动另一个时，后者列在前者的 `subs` 里。是谁启动的，靠父进程查出来。Codex 和 Antigravity 可能用一个进程服务几个对话，这时算给最近活动的那个。
- 单独设了 `CODEX_HOME` 的 Codex，Bobu 看不到，可以由启动它的脚本[自己上报](#上报自己的任务)。

## Bobu 读什么

| 智能体 | 任务 | 上下文用了多少 | 到多少压缩 |
|---|---|---|---|
| Claude Code | `~/.claude/sessions/*.json` | 对话记录 | [官方文档的规则](https://code.claude.com/docs/en/model-config#set-the-auto-compact-window)，没改过设置的话，现在的型号是 36.7 万 |
| Codex | 它的会话记录和索引 | 会话记录 | 窗口的 90%，或 `config.toml` 里的 `model_auto_compact_token_limit` |
| Antigravity | 它的会话索引和对话数据库 | 对话数据库 | 数据库里写的上限 |
| Grok 1 | `~/.grok/active_sessions.json` 和会话的 `events.jsonl` | 会话的 `signals.json` | `models_cache.json` 里写的，没写就是窗口的 85% |
| Grok 2 | `~/.grok/active_sessions.json`、`~/.grok/logs/unified.jsonl` 和后台服务的日志 | 后台服务的日志 | 窗口的 85% |

**留下什么**：Bobu 会打开这些文件，包括对话记录，但只留下标题、子智能体的任务说明、型号、时间、状态、额度和上下文大小。没有标题的任务用文件夹名。它还会看正在运行的进程的名字、启动时间和父进程。

**密钥**：Bobu 从不读登录凭据。Claude Code 的 `settings.json` 和 Codex 的 `config.toml` 里可能有密钥，Bobu 会打开这两个文件，但只留下和自动压缩有关的几项。

**可能不准的地方**

- 这些文件的格式都没有官方文档，智能体一更新就可能读不出来。
- Codex 不记录自己在等批准，这时显示为在跑。Grok 2 的 MCP 工具在等批准时也一样。
- Grok 2 不会说明写文件是不是在等批准，超过三秒 Bobu 就当它在等。
- 用 `-p` 运行的 Grok 不显示。
- 对 Claude Code，Bobu 看不到项目里的设置和启动参数。
- 智能体有时会提前压缩，比如对话放了很久没动。

## 上报自己的任务

会启动智能体或其他长任务的脚本，也可以把任务显示到 Bobu 里。每次运行在[状态目录](#目录)里写一个小文件 `runs/<编号>.json`：

```json
{"title": "检查收件箱改动", "by": "审计 · GPT", "pid": 4711, "started": 1800000000,
 "session": "01a29c48-…", "ended": 1800000300, "ok": false}
```

1. 开始时写 `title`、`pid` 和 `started`（Unix 时间）。
2. 结束时重写这个文件，补上 `ended` 和 `ok`。

成功的直接消失，失败的显示为 `failed`。进程没了却没有 `ended`，显示为 `lost`。旧文件由脚本自己清理。

[`examples/report_run.py`](../examples/report_run.py) 能替任何命令做这件事，智能体也可以用它启动另一个智能体。只需要 Python：

```sh
python examples/report_run.py "检查收件箱改动" -- codex exec "检查最近一次提交"
```

下面几项可以不写：

- `session`：实际干活的 Codex 或 Antigravity 会话编号，免得同一件事列两次。
- `model`：型号，可以是 `gpt-6.3-astra` 这样的编号，也可以是名字。不写的话，等查到 `session` 的型号再显示。
- `by`：谁在干活。查不到任务是哪家启动的时候，小窗按这里写的名字，把它放到那一家旁边。这一项也没有的话，只在展开后才看得到。

## 额度命令

| 智能体 | 命令 |
|---|---|
| Claude Code | `claude -p "/usage"`，不调用模型 |
| Codex | `codex app-server` |
| Antigravity | `agy usage --json` |
| Grok | `grok usage --json` |

登录由这些工具自己处理，它们可能会联网。每家最多五分钟查一次，失败也算一次。查询失败时保留上次的数值。

### 代理

开启 Claude 额度前，先弄清 Bobu 启动的 Claude Code 会怎样联网：

- 只在终端里设的代理，或者 Windows 的系统代理，通常不起作用。
- 写在 `~/.claude/settings.json` 的 `env` 里的代理，可能要等 Claude Code 启动之后才生效，那就晚了。
- Bobu 会把自己环境变量里的代理传给 Claude Code。开启前的确认框会显示从中找到了哪类代理。在 Windows 里改过环境变量后，要重启 Bobu。
- Bobu 无法验证实际的出口 IP。

### config.json

想换一个程序来查额度，或者关掉某一家，就在[状态目录](#目录)里放一个 `config.json`：

```json
{"commands": {"claude": ["/absolute/path/to/wrapper", "--flag"], "codex": null}}
```

- 命令开头写程序的绝对路径，后面的参数 Bobu 会自动补上。Windows 下不要用 `.cmd` 或 `.bat`，它们会改坏带引号的参数。
- `null` 表示不查这一家。`"claude": null` 时，在菜单里也开不了，面板上的提示也会消失。Antigravity 里的那份 Claude 额度不受影响。
- 没写的照常查。
- 文件写错了或读不了时，Bobu 一家都不查。

`bobu feed`、`refresh-quota`、`claude-check` 和 `doctor` 可以用 `--config <路径>` 指定另一个文件，这个文件必须存在。

## 目录

| 目录 | 里面有什么 |
|---|---|
| **状态目录**<br>Windows：`%LOCALAPPDATA%\bobu`<br>macOS：`~/Library/Application Support/bobu`<br>Linux：`~/.local/state/bobu`，或 `XDG_STATE_HOME` 里 | 最近的额度、查额度用的 `config.json`、`runs`。可以用 `BOBU_HOME` 换地方。 |
| **小窗目录**<br>`%APPDATA%\tools.bobu.desktop` | `settings.json`、`place.json`、`errors.txt`、`report.txt`，以及小窗自己的 `config.json`。 |

## 编译

| 要做什么 | 运行 |
|---|---|
| 测试 | `python -m pytest`，再到 `desktop` 里运行 `cargo test`。测试用单独的主目录和编造的答复。 |
| 编译小窗 | 在 `desktop` 里运行 `cargo build --release`，程序是 `target/release/bobu-desktop.exe`。 |
| 打安装包 | `python installer/build.py`。需要 [Rust](https://rustup.rs) 和 [Inno Setup 6](https://jrsoftware.org/isdl.php)，运行它的 Python 会被打包进去。 |
| 准备新版本 | 推送 `v0.2.0` 这样的标签，GitHub 会打好安装包。 |
| 重新生成动图和截图 | `python docs/record.py` |

自己编译的小窗要能在 `PATH` 里找到 `bobu`。找不到的话，在小窗目录的 `config.json` 里写明命令。它和查额度用的 `config.json` 不是同一个文件。

```json
{"feed": ["C:/path/to/python.exe", "-m", "bobu", "feed"]}
```
