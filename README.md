<picture><source media="(prefers-color-scheme: dark)" srcset="icon/white.svg"><img src="icon/black.svg" width="96" alt=""></picture>

# Bobu

English · [中文](README.zh-CN.md) · [bobu.tools](https://bobu.tools)

A small island on your Windows desktop. It shows which coding agent is waiting for you, what is still running, and whether your weekly quota will last.

![The closed island lights up when Claude begins to work, shows that Antigravity waits, and opens into a panel with the tasks and quotas](docs/bobu.en.gif)

- **Four agents in one place.** Claude Code, OpenAI Codex, Google Antigravity and Grok Build, with their subagents.
- **Will the week last?** The tick on each bar is the time left until the quota resets. Green is spare. A thin yellow line means you are using it too fast.
- **How long is the conversation?** A ring shows how full the context is. When the ring is full, the agent compacts the conversation.
- **Looks, never touches.** Bobu installs no hooks, changes no settings of your agents, reads no login credentials and sends nothing itself.
- **Quiet.** Closed, it takes about 1% of one processor core.

![The four styles: plain, dial, notch and discs](docs/styles.en.png)

## Install

Download the setup file from the [latest release](https://github.com/tinqiao-oss/bobu/releases/latest) and run it. You need 64-bit Windows 11, or Windows 10 version 2004 or later. You do not need Python or administrator rights.

Bobu is not signed yet, so Windows may warn about an unknown publisher. Choose **More info**, then **Run anyway**. If Smart App Control is on, it may block the setup file. GitHub [builds every release](.github/workflows/build.yml) from this source code, and `SHA256SUMS.txt` has the checksum.

## Use

- Rest the cursor on the island to open it, or press `Ctrl+Alt+G`.
- Drag it anywhere.
- Right-click it for the settings.

The [guide](desktop/README.md) explains every sign and setting.

## Quotas

Bobu asks the official command-line tools for your quotas when it starts, when you open it, and every half hour.

- **Claude quota is off at first.** Tasks show up without it. To turn it on, right-click the island, choose **Claude quota** and confirm. Bobu then runs Claude Code in the background.
- **Do you use a proxy for Claude?** Check it before you turn this on. A proxy that is set only in a terminal or in the Windows system settings usually does not apply. [More about proxies](docs/reference.md#proxy)
- **Antigravity** needs its command-line tool `agy` for quotas. The desktop app does not include it, so [install it](https://antigravity.google/docs/getting-started) too. If it does not use the sign-in of the app, run `agy login` once.
- **With an API key or another model**, such as DeepSeek, Kimi or GLM, Claude Code and Codex show the model but no quota.

## What it cannot see

- Agents in WSL, in a container or on another computer.
- Codex waiting for your approval. Codex does not record this, so the task still looks like it is running.

## Privacy

Bobu reads the files that the agents keep on your computer, conversations included. It takes only what it shows: titles, models, times, states, quotas and context size. It sends nothing itself, but the official tools go online to get your quotas. [What it reads](docs/reference.md#what-bobu-reads)

It never looks for updates by itself. To check, choose **More** > **Check for updates** in the menu.

## Something wrong?

Choose **More** > **Report a problem** in the menu. Bobu writes a report and opens it. It should hold no titles, folders or names, but please have a look before you add it to an [issue](https://github.com/tinqiao-oss/bobu/issues/new). Also tell us the version of the agent, because updates often change the files Bobu reads.

## Uninstall

Uninstalling keeps your settings, the last quotas and the error log. To remove them too, delete the folders `%APPDATA%\tools.bobu.desktop` and `%LOCALAPPDATA%\bobu`. Any `config.json` of your own is in there as well.

## For developers

Bobu also works without the island, on macOS and Linux too. The [technical reference](docs/reference.md) covers the command line, the JSON output, how to show your own scripts, and how to build it.

[MIT License](LICENSE). Bobu is not affiliated with Anthropic, OpenAI, Google or xAI. Their names and logos only show which product is meant.
