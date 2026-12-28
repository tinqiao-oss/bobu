<picture><source media="(prefers-color-scheme: dark)" srcset="icon/white.svg"><img src="icon/black.svg" width="96" alt=""></picture>

# Bobu

[English](README.md) · 中文

Windows 桌面上的一个小窗，一眼看清哪个编程智能体在等你、哪些任务在跑、这周的额度够不够用。

![小窗在 Claude 开始干活时亮起来，提示 Antigravity 在等你，再展开成任务和额度面板](docs/bobu.zh.gif)

- **四家放在一起看**：Claude Code、OpenAI Codex、Google Antigravity 和 Grok Build，连同它们的子智能体。
- **这周够不够用**：每条额度上的刻度，是离重置还剩多少时间。超出刻度的绿色是富余，刻度前面的黄色细线是用快了、已经没了的部分。
- **对话有多长了**：每个任务都写着用了多少上下文，圆环满了就会自动压缩。
- **不打扰，也不外传**：不装钩子，不改这些工具的配置，不读登录凭据，自己不向外发送数据。
- **收起时很安静**：只有某家开始跑时图标弹一下，处理器约占一个核心的 1%。有四种风格，深色浅色都有，支持中文和英文。

![四种风格：简洁、仪表、刘海、圆片](docs/styles.zh.png)

## 安装

到[最新版本](https://github.com/tinqiao-oss/bobu/releases/latest)下载安装程序，双击运行。支持 64 位的 Windows 11，以及 2004 版以后的 Windows 10，不需要另装 Python，也不需要管理员权限。

它目前没有签名。Windows 可能提示「未知发布者」，点「更多信息」，再点「仍要运行」；开了「智能应用控制」的电脑可能直接拦下。每个版本都由 GitHub 用这里的源码[自动打包](.github/workflows/build.yml)，旁边的 `SHA256SUMS.txt` 是校验值。

鼠标停在小窗上，或按 `Ctrl+Alt+G`，就会展开。其他设置都在托盘图标的菜单里，详见[使用说明](desktop/README.zh-CN.md)。

- Bobu 不会自己检查更新。菜单里的「检查更新」会打开下载页。
- Claude Code 和 Codex 用 API 密钥，或接 DeepSeek、Kimi、GLM 等其他模型时也能用：小窗显示实际的型号，不显示额度。
- **Claude 额度查询默认关闭。** 任务和上下文从本地文件读取，装好就能看。想查额度，右键点托盘图标，选择「查询 Claude 额度」并确认。需要代理的话，请先[检查代理设置](#额度)。
- 小窗启动、展开时以及每隔半小时，Bobu 会在后台运行官方命令行工具，查询已开启的额度。不想查某一家，就在启动 Bobu 前把它在 [`config.json`](#额度) 里设为 `null`。
- 只装了 Antigravity 桌面端时，能看到它的任务，看不到额度。额度要靠它的命令行工具 `agy` 来查，桌面端不带，需要[另外安装](https://antigravity.google/docs/getting-started)。装好后一般会沿用桌面端的登录；没有的话，运行一次 `agy login`。
- 看不到在 WSL、容器或另一台电脑里跑的智能体。
- 卸载时保留设置、最近的额度和错误记录。想清干净，再删掉 `%APPDATA%\tools.bobu.desktop` 和 `%LOCALAPPDATA%\bobu` 这两个文件夹，你自己写的 `config.json` 也在里面。

## 遇到问题

菜单里的「反馈问题」会把哪些正常、哪些不正常写成一个文本文件并打开。里面不应该有任务标题、文件夹或名字，但附到[问题反馈](https://github.com/tinqiao-oss/bobu/issues/new)之前请先看一眼。也请写上相关智能体的版本号，因为它们更新时常会改动 Bobu 读取的文件。

## 不用小窗时

读取状态的部分是一个 Python 包，需要 Python 3.10 或更高版本，没有其他依赖，在 macOS 和 Linux 上也能用。

```sh
python -m pip install .
bobu status
```

- `bobu status` 以 JSON 输出当前状态。
- `bobu feed` 在状态有变化时输出一行 JSON，标准输入关闭时退出，桌面小窗用的就是它。向它的标准输入写入 `refresh`，会刷新超过十分钟的额度。写入 `hide grok codex` 后不再读这两家，只写 `hide` 就恢复全部读取。
- `bobu doctor` 列出哪些正常、哪些不正常，反馈问题时用。
- `bobu refresh-quota [claude|codex|antigravity|grok]` 直接调用官方命令行工具。不指定时会查所有未在 `config.json` 中禁用的工具，包括 Claude。托盘开关只控制 `feed`。
- `bobu claude-check` 在本地检查命令来源和代理设置，不运行 Claude Code，也不输出代理变量的值。

```json
{"agents": ["claude", "codex"],
 "rows": [{"id": "claude:…", "source": "claude", "title": "修复构建", "state": "running", "since": 1800000000,
           "model": "Opus 5.6", "context": {"used": 216000, "line": 367000}}],
 "quota": {"claude": {"left": 87.5, "resets": 1800400000, "at": 1799999940, "short": {"left": 0, "resets": 1800010000}}},
 "unreadable": {"state": [], "quota": []}}
```

`agents` 是这台电脑上用过的智能体。`bobu feed` 还会用 `missing` 列出上次刷新时没找到的命令行工具，用 `claude_disabled` 表示 `config.json` 是否明确禁用了 Claude 额度查询。`feed` 默认不显示 Claude 额度。启动时设 `BOBU_CLAUDE_QUOTA=1` 可开启，也可以向标准输入写入 `claude-quota on` 或 `claude-quota off` 来切换。

`state` 有四种：`running` 在跑，`waiting` 在等你，`done` 刚做完（保留十分钟），`stopped` 停下了。[自己上报的任务](#上报自己的任务)另有 `failed` 失败和 `lost` 中途断了，同样保留十分钟。Antigravity 里没回答的提问最多保留一天。

`context` 是上下文的大小，取整到千：`used` 是最近一次回答后用了多少，`line` 是到多少会压缩。不知道会在哪里压缩时没有 `line`，比如 Claude Code 接了别家模型。

有子智能体在跑的一行会用 `subs` 列出它们，各有 `source` 和 `title`。知道型号时，任务和子智能体都带 `model`：最近一次回答用的，或会话选定的。上报的任务也列在启动它的会话下面；别的智能体用命令启动的 Codex、Claude Code 和 Antigravity（`codex exec`、`claude -p`、`agy -p`）也一样。是谁启动的，靠父进程查出来。脚本给 Codex 单独设了 `CODEX_HOME` 时看不到，可以由脚本[自己上报](#上报自己的任务)。Antigravity 和 Codex 用一个进程服务多个对话，这时算给最近活动的那个。做完的子智能体直接消失。

## 状态从哪来

- Claude Code：从 `~/.claude/sessions/*.json` 读取忙碌、等待你和空闲状态。
- Codex：从会话记录读取任务的开始与结束，以及周额度，再从它自己的会话索引找出接着聊的旧会话。它不记录是否在等待批准，等待时仍显示为在跑。
- Antigravity：从会话索引读取最后活动时间和是否还有东西在跑，从对话自己的数据库读取最后几步的状态。没有给出完整回复就结束的，比如被取消或出错，显示为停下。
- Grok：从 `~/.grok/active_sessions.json` 读取打开着的会话，Grok 1 的每一轮开始与结束、等待批准和向你提问，从会话的 `events.jsonl` 读取。Grok 2 的每一轮从 `~/.grok/logs/unified.jsonl` 读取，等待批准和提问从它后台服务的日志读取，写文件超过三秒就算在等批准；MCP 工具在等批准时仍显示为在跑。用 `-p` 运行的不显示。

上下文用了多少，也是从这些文件里读的：

| | 用了多少 | 到多少压缩 |
|---|---|---|
| Claude Code | 对话记录里最后一次回答 | 按[官方文档的规则](https://code.claude.com/docs/en/model-config#set-the-auto-compact-window)算，没改过设置的话，现在的型号是 36.7 万。只看你自己的 `settings.json` 和环境变量，不看项目里的设置和启动参数。 |
| Codex | 会话记录 | 窗口的 90%，或 `config.toml` 里的 `model_auto_compact_token_limit` |
| Antigravity | 对话自己的数据库 | 数据库里写着的上限 |
| Grok | 会话的 `signals.json`；Grok 2 是后台服务的日志 | 窗口的 85%，Grok 1 以 `models_cache.json` 里写的为准 |

它们有时也会提前压缩，比如对话放着很久没动的时候。

这些记录的格式都没有官方文档，工具升级后可能失效。读不懂时会写进 `unreadable`：`state` 是状态文件连续一分钟对不上的工具，`quota` 是最近一次额度答复认不出的工具（最多报两周，因为账号可能换成了没有周额度的）。格式没变、只是意思变了的，发现不了。额度里的 `at` 是读到它的时间。

## 上报自己的任务

会启动智能体或其他长任务的脚本也可以显示进来。在[隐私](#隐私)一节列出的目录里，每次运行写一个小文件 `runs/<编号>.json`，结束时改写它：

```json
{"title": "检查收件箱改动", "by": "审计 · GPT", "pid": 4711, "started": 1800000000,
 "session": "01a29c48-…", "ended": 1800000300, "ok": false}
```

开始时写 `title`、`pid` 和 `started`（Unix 时间）就够，结束时补上 `ended` 和 `ok`。失败的显示为 `failed`，成功的直接消失。进程没了却没有 `ended`，显示为 `lost`。`session` 填实际干活的 Codex 或 Antigravity 会话编号，避免同一件事列两次。`model` 写型号，可以是 `gpt-6.3-astra` 这样的编号，也可以是名字，一开始就会显示；不写的话，等查到 `session` 的型号才显示。旧文件由脚本自己清理。

## 额度

小窗显示每周额度。Grok 从 2.0 起才提供。Antigravity 有两份：`antigravity` 是 Gemini 模型的，`antigravity_claude` 是其中 Claude 和 GPT 模型共用的。

某份额度另有 5 小时限额、并且给出恢复时间时（Claude、Antigravity 和 Codex 的部分套餐），写在 `short` 里，同样是 `left` 和 `resets`。小窗只在它用完时显示。

Codex 通过 `codex app-server` 查询，Antigravity 用 `agy usage --json`，Grok 用 `grok usage --json`，Claude 用 `claude -p "/usage"`，不调用模型。登录由这些工具自己处理，它们可能会连接各自的服务。每家最多五分钟查一次，失败也算一次。查询失败时保留上次的数值。

**开启 Claude 额度查询前**，请先确认 Claude Code 会怎样联网。只在终端里设的代理和 Windows 系统代理通常不起作用。`~/.claude/settings.json` 的 `env` 里设的代理，在启动初期可能还没生效。确认框会显示 Bobu 继承了哪类代理设置。Bobu 无法验证实际出口 IP。更改 Windows 环境变量后，请重启 Bobu。

如需改用其他可执行文件或包装脚本，可在[隐私](#隐私)一节的目录里放一个可选的 `config.json`。`bobu feed`、`bobu refresh-quota`、`bobu claude-check` 和 `bobu doctor` 也支持 `--config <路径>` 来强制要求指定的配置文件。

```json
{"commands": {"claude": ["/absolute/path/to/wrapper", "--flag"], "codex": null}}
```

每条命令开头必须是可执行文件的绝对路径；Windows 下请直接填可执行文件，不要填 `.cmd` / `.bat`（批处理会破坏带引号的参数）。Bobu 会自动在后面补上原有的查询参数。填 `null` 表示禁用该项刷新，省略则保持默认查找。配置文件无效或不可读，或显式指定的配置文件不存在时，会拒绝运行所有额度命令。

写入 `{"commands":{"claude":null}}` 后，托盘菜单也无法开启 Claude 额度查询，面板上的提示会消失。Antigravity 提供的那份 Claude 额度不受影响。

**可选提示词，交给 Codex、Antigravity 或 Grok（请勿交给 Claude）**

> 帮我起草 Bobu 的 `config.json` 配置，让 Windows 包装脚本只给 Claude Code 设置代理，并原样转发 Bobu 传入的参数。只提供建议和草稿，不要修改文件，不要运行 `claude` 测试，不要修改系统代理或防火墙规则。不要让我粘贴代理密码，也不要把密码写进草稿。

## 隐私

Bobu 不读取登录凭据，自己也不向外发送数据。它会读上面说的那些文件，包括对话记录，但只取标题（没有标题时用文件夹名）、子智能体的任务说明、型号、时间、状态、额度和上下文的大小。为了查出命令是谁启动的，它会看正在运行的进程的名字、启动时间和父进程。标题可能透露任务主题，可以在桌面小窗的[设置](desktop/README.zh-CN.md#设置)里隐藏；在那里关掉的智能体完全不读。Claude Code 的 `settings.json` 和 Codex 的 `config.toml` 里可能有密钥：Bobu 会打开这两个文件，但只留下和自动压缩有关的几项。

本地目录里保存最近一次的额度和查询时间、可选的 `config.json`，以及其他程序放进来的任务文件。位置是 Windows 的 `%LOCALAPPDATA%\bobu`、macOS 的 `~/Library/Application Support/bobu` 和 Linux 的 `~/.local/state/bobu`（或 `XDG_STATE_HOME` 里），可用 `BOBU_HOME` 更改。

## 开发与许可

运行 `python -m pytest`，在 `desktop` 里运行 `cargo test`。测试使用独立的主目录和模拟的查询结果。

`python installer/build.py` 生成安装包，需要 [Rust](https://rustup.rs) 和 [Inno Setup 6](https://jrsoftware.org/isdl.php)，运行这个脚本的 Python 会被打包进去。推送 `v0.2.0` 这样的标签，GitHub 就会打包并准备好一个版本。`python docs/record.py` 重新生成上面的动图和截图。

采用 [MIT 许可证](LICENSE)。Bobu 与 Anthropic、OpenAI、Google 和 xAI 没有关系，使用它们的名字和图标只是为了说明指的是哪个产品。
