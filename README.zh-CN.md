<picture><source media="(prefers-color-scheme: dark)" srcset="icon/white.svg"><img src="icon/black.svg" width="96" alt=""></picture>

# Bobu

[English](README.md) · 中文 · [bobu.tools](https://bobu.tools)

Windows 桌面上的一个小窗，一眼看清哪个编程智能体在等你、哪些任务还在跑、这周的额度够不够用。

![小窗在 Claude 开始干活时亮起来，提示 Antigravity 在等你，再展开成任务和额度面板](docs/bobu.zh.gif)

- **四家放在一起看**：Claude Code、OpenAI Codex、Google Antigravity 和 Grok Build，连同它们的子智能体。
- **这周够不够用**：条上的刻度是离重置还有多久。绿色是富余，黄色细线说明用得太快了。
- **对话有多长了**：圆环表示上下文用了多少，满了就会自动压缩。
- **只看，不插手**：不装钩子，不改智能体的设置，不读登录凭据，自己不向外发送数据。
- **安静**：收起时，处理器约占一个核心的 1%。

![四种风格：简洁、仪表、刘海、圆片](docs/styles.zh.png)

## 安装

到[最新版本](https://github.com/tinqiao-oss/bobu/releases/latest)下载安装程序，双击运行。需要 64 位的 Windows 11，或 2004 版以后的 Windows 10。不用装 Python，也不用管理员权限。

安装程序还没有签名，Windows 可能提示「未知发布者」。点「更多信息」，再点「仍要运行」。如果开了「智能应用控制」，可能会被直接拦下。每个版本都由 GitHub 用这里的源码[自动打包](.github/workflows/build.yml)，校验值在 `SHA256SUMS.txt` 里。

## 怎么用

- 鼠标停在小窗上就会展开，也可以按 `Ctrl+Alt+G`。
- 可以拖到任何地方。
- 点右键打开设置。

每个标记和设置的意思，见[使用说明](desktop/README.zh-CN.md)。

## 额度

Bobu 在启动时、展开时和每隔半小时，通过各家官方的命令行工具查一次额度。

- **Claude 额度默认关闭**，不开也能看到任务。想开启，就在小窗上点右键，选「Claude 额度」并确认。之后 Bobu 会在后台运行 Claude Code 来查。
- **用代理连 Claude 的，开启前先检查代理。** 只在终端里设的代理，或者 Windows 的系统代理，通常不起作用。[代理怎么检查](docs/reference.zh-CN.md#代理)
- **Antigravity** 要靠命令行工具 `agy` 查额度。桌面端不带这个工具，需要[另外安装](https://antigravity.google/docs/getting-started)。如果它没有沿用桌面端的登录，运行一次 `agy login`。
- **用 API 密钥，或接了 DeepSeek、Kimi、GLM 等其他模型时**，Claude Code 和 Codex 只显示型号，不显示额度。

## 看不到什么

- 在 WSL、容器或另一台电脑里跑的智能体。
- Codex 在等你批准。它不记录这件事，所以看起来仍然在跑。

## 隐私

Bobu 会读智能体存在你电脑上的文件，包括对话记录，但只取要显示的内容：标题、型号、时间、状态、额度和上下文大小。它自己不向外发送数据，不过官方工具查额度时会联网。[具体读了什么](docs/reference.zh-CN.md#bobu-读什么)

它不会自己检查更新。想看有没有新版本，点菜单里的「更多」→「检查更新」。

## 遇到问题

点菜单里的「更多」→「反馈问题」，Bobu 会写一份报告并打开。里面不应该有任务标题、文件夹或名字，但附到[问题反馈](https://github.com/tinqiao-oss/bobu/issues/new)之前，请先看一眼。也请写上智能体的版本号，因为它们更新时常会改动 Bobu 读的文件。

## 卸载

卸载后会留下设置、最近的额度和错误记录。想清干净，再删掉 `%APPDATA%\tools.bobu.desktop` 和 `%LOCALAPPDATA%\bobu` 这两个文件夹。你自己写的 `config.json` 也在里面。

## 给开发者

不用小窗也能用 Bobu，macOS 和 Linux 上都行。命令行、JSON 输出、怎么显示自己的脚本、怎么编译，见[技术参考](docs/reference.zh-CN.md)。

采用 [MIT 许可证](LICENSE)。Bobu 与 Anthropic、OpenAI、Google 和 xAI 没有关系，使用它们的名字和图标只是为了说明指的是哪个产品。
