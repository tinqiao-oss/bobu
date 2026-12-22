# Glancery

Glancery 是一款本地任务与额度看板，可同时查看 Claude Code、OpenAI Codex、Google Antigravity 和自定义脚本的运行情况。运行时仅需 Python 3.10 或更高版本的标准库，无需后台守护进程、云服务或前端构建。

## 快速开始

在项目目录中运行以下命令。钩子会记录 Python 解释器和脚本的绝对路径，请选择长期保留的 Python 环境。

```sh
python -m pip install .
glancery install claude
glancery install codex
glancery install antigravity
glancery doctor
glancery serve
```

可只安装需要的集成，也可用 `glancery install all` 一次安装全部集成。**请在 Codex 中运行 `/hooks`，检查并信任 Glancery 钩子。** 安装后请新开一次智能体会话。打开[本地看板](http://127.0.0.1:8765/)，按 Ctrl+C 停止服务。也可直接运行 `glancery status` 查看本地 JSON 状态，无需启动服务。所有命令都支持以 `python -m glancery` 调用。

页面可见时每 2.5 秒读取一次本地状态。展开卡片即可查看事件、子任务和详细信息。Recent 标签显示当前未在运行或等待审批的任务。等待审批超过两分钟时，看板会提示状态尚未确认。卡片标题优先使用会话自己的标题，没有标题时显示文件夹名。如果无法验证进程身份，交互任务连续十分钟没有新活动就会显示状态未知，计时停在最后一次观测。子任务在上报结束前退出或进程号被复用时，看板会提示连接已断开。

## 实时数据流（不装钩子）

`glancery feed` 不需要安装任何集成，也不改任何配置。它每秒读取一次三家工具自己留在本机的记录，有变化就向标准输出写一行 JSON，供[桌面小窗](desktop/README.md)等程序使用。标准输入关闭时它随之退出。

- Claude Code 从 `~/.claude/sessions/*.json` 读取忙碌、等待你和空闲状态。
- Codex 从会话记录读取任务的开始与结束，以及周额度。它不记录是否在等待批准，等待时仍显示为运行中。
- Antigravity 从会话索引读取最后活动时间。一分钟没有动静就显示为停下，可能是做完了，也可能在等你确认。

这些记录的格式都没有官方文档，工具升级后可能失效。看板页面和 `glancery status` 仍使用下面的钩子。

## 数据与覆盖范围

| 集成 | 相对于用户主目录的配置文件 | 可观测信息 |
| --- | --- | --- |
| Claude Code | `.claude/settings.json` | 会话、轮次、失败、权限审批、后台任务数和状态栏额度 |
| Codex | `.codex/hooks.json` | 会话、轮次、中断和手动刷新的额度 |
| Antigravity | `.gemini/config/hooks.json` 和 `.gemini/antigravity-cli/settings.json` | IDE 和 CLI 钩子可报告会话开始及任务停止。CLI 状态栏还可报告活动、待审批状态和额度。 |

Glancery **不读取任何凭据**，也不会直接请求服务商 API 或定时调用服务商命令行工具。钩子仅记录必要的标识符、时间、项目路径、模型、进程身份和任务状态，不保存提示词、助手回复、工具参数、环境变量转储或电子邮箱地址。钩子不会报告审批何时通过、Claude 何时被打断或长任务是否还在推进，因此看板会读取 Claude Code 会话记录末尾和 Codex 的会话标题索引，从中只取会话标题、时间和是否被打断，不保存也不展示其他内容。标题由智能体根据对话生成，可能透露任务主题。已有状态栏命令会收到原始输入字节，其输出会原样传回。为便于卸载时恢复，原命令会保存在本地。请仅使用可信命令，并妥善保管包含原配置的备份。

服务仅监听 IPv4 回环地址，校验 Host 请求头，刷新时还会检查同源地址和页面令牌。本机其他程序也能读取看板状态，请仅在可信设备上运行。看板允许复制日志路径，不打开日志文件。请勿在任务名、路径或标识符中填写敏感信息。

## 额度

缺少数据的时间窗口显示为 Unknown。看板显示剩余百分比、重置时间和快照距今时长。Claude 在收到有效状态栏数据时自动更新。点击 Refresh Quota 会通过官方 CLI 刷新全部三家。也可以单独手动刷新。向 `glancery feed` 的标准输入写入 `refresh`，会刷新超过十分钟的额度。

```sh
glancery refresh-quota claude
glancery refresh-quota codex
glancery refresh-quota antigravity
```

Codex 通过 `codex app-server` 调用 `account/rateLimits/read`，Antigravity 使用 `agy usage --json`，Claude 使用 `claude -p "/usage"`，不调用模型。官方工具自行处理身份验证，可能会连接各自的服务。Codex 的请求超时为 15 秒，其余为 30 秒，失败时保留原快照。每个服务商独立计算冷却时间，最短为 300 秒，失败也计入冷却，重启后仍然生效。可为 `serve` 或 `refresh-quota` 添加 `--cooldown 600` 延长冷却时间。

外部脚本可通过标准输入向 `glancery emit --quota-codex` 传入以下格式的 JSON。也可以直接写入 `snapshots/manual/codex.json`，此时需要提供采集时间。

```json
{"captured_at":"2026-01-01T10:00:00Z","windows":[{"window":"3h","used_percent":24,"resets_at":"2026-01-01T13:00:00Z"}]}
```

## 上报脚本任务

```sh
glancery emit --kind run_start --run-id build-1 --label "Build" --cwd . --auto-parent
glancery emit --kind run_update --run-id build-1 --role compiler
glancery emit --kind run_end --run-id build-1 --outcome error --exit-code 1
glancery emit --kind run_start --run-id build-2 --retry-of build-1 --label "Build again"
glancery emit --kind run_end --run-id build-2 --exit-code 0 --answer-present --outcome ok
```

每次运行请使用唯一标识符。进程存活时传入 `--pid` 即可记录创建时间，降低进程号复用造成的误判。可用 `--parent-run` 或 `--parent-session` 显式指定父任务或父会话，必要时用 `--parent-source` 限定来源。自动归属仅在环境中存在唯一服务商的会话标识时生效。找不到父任务或无法确定归属时，任务会单独显示。只有显式提供 `--retry-of` 才会标记为重试。为被包装的智能体进程设置 `GLANCERY_WRAPPED_RUN_ID` 可避免钩子重复上报。完整参数见 `glancery emit --help`。

## 存储与卸载

可用绝对路径设置 `GLANCERY_HOME` 覆盖默认位置。安装程序、智能体进程和看板应使用相同的设置。

- Windows 使用 `%LOCALAPPDATA%\glancery`。
- macOS 使用 `~/Library/Application Support/glancery`。
- Linux 使用 `$XDG_STATE_HOME/glancery` 或 `~/.local/state/glancery`。

状态目录包含按 UTC 日期划分的事件、快照、冷却记录和 `install_state.json`。启动服务时会清理超过七天的事件目录，默认展示最近两个 UTC 日期的记录。可用 `glancery serve --days 3 --retention-days 14 --port 8765` 调整范围和端口。

安装程序会在原配置文件旁创建 `*.glancery-*.bak` 备份，保留 Codex 的主配置及通知设置。删除软件包或状态目录前，请先运行 `glancery uninstall all`。卸载时只移除 Glancery 注册的处理程序，恢复原有状态栏，并保留用户后来替换的状态栏。本地历史记录和备份会保留。最后可用 `python -m pip uninstall glancery` 删除软件包。

## 开发与许可

安装后运行 `python -m unittest discover -s tests`，或在已安装 pytest 的源码目录中运行 `python -m pytest`。测试使用隔离的主目录和模拟的服务商响应。构建工具为 Hatchling，项目采用 [MIT 许可证](LICENSE)。
