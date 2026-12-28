# How to use the island

English · [中文](README.zh-CN.md) · [Back to Bobu](../README.md)

## Closed

There is one logo for each agent you have used on this computer. Its ring or bar is the quota left this week.

| You see | It means |
|---|---|
| Bright logo | The agent is working. A number says in how many conversations. |
| Grey logo | It is not working. |
| Small logo with a number | Subagents it is running. |
| Orange dot | It is waiting for you. |
| Green dot | It has just finished. |
| Red dot | A [run that a script reported](../docs/reference.md#report-your-own-runs) failed or was cut off. |
| Yellow dot | It stopped without a complete reply. Only for Antigravity and Grok. |

Green, red and yellow dots stay for ten minutes.

## Open

The panel lists your tasks with their models on the left, and your quotas on the right.

**Context.** The number next to a task, such as `216k`, is how many tokens the conversation holds. When the ring is full, the agent compacts the conversation. It turns yellow at 85%. If there is no ring, Bobu does not know the limit.

**Quota.** The tick is the time left in the week. Compare the bar with it:

| You see | It means |
|---|---|
| White up to the tick (black in the light theme) | Your quota for the rest of the week. |
| Green after the tick | Spare quota. |
| Thin yellow line before the tick | Already used up. At this pace, the quota runs out before the week does. |
| Grey, broken line and a red time, such as `5h 1:20` | The 5-hour limit is used up. The time says when it is back. |
| Everything grey | The number is more than an hour old. |

Antigravity has a second quota, for the Claude and GPT models it offers. It is shown below the first one.

A yellow message means that Bobu can no longer read an agent. Usually an update has changed its files.

If you see "Quota needs the agy command-line tool", [install `agy`](../README.md#quotas). To hide the message instead, set `antigravity` to `null` in [`config.json`](../docs/reference.md#configjson).

## Move it

- Drag it anywhere, open or closed. Near an edge or a corner it attaches. Elsewhere it floats.
- After you let go, it stays small until the cursor has left it.
- The shortcut brings an attached island to the screen with the cursor.
- It hides while a window is full screen.

## Settings

Right-click the island or its tray icon. Changes apply at once.

- **Appearance**: four styles, dark or light, three sizes. The notch style is always black.
- **Show**: only what has a tick is shown.
  - **Agents**: Bobu does not read an agent without a tick, and does not ask for its quota.
  - **Task titles**: turn this off when others can see your screen.
  - **Also when idle**: turn this off to see the island only when something happens. The shortcut still opens it.
- **Sounds**: off at first.
  - **When needed**: an agent is waiting for you, or a reported run failed.
  - **When needed or done**: also a softer sound when a task of a minute or more is finished.
  - Bobu stays silent while a window is full screen, but it does not know about "Do not disturb".
- **Shortcut**: choose one of three, or none.
- **Claude quota**: off at first. [Read this](../README.md#quotas) before you turn it on.
- **More**
  - **Start with Windows**, **Move to top**, and the language.
  - **Check for updates** opens [bobu.tools](https://bobu.tools). Your version is compared in the browser and is not sent.
  - **Report a problem** writes a report and opens it.

## Good to know

Closed, Bobu takes about 1% of one processor core. It uses 90 to 130 MB of memory, most of it for the web view that draws it. It does not read your screen.

The logos belong to Anthropic, OpenAI, Google and xAI. The files come from [lobehub/lobe-icons](https://github.com/lobehub/lobe-icons) (MIT). The sounds are `notification-success-warm` and `notification-alert-clear` from [SFX Kit by Wyzowl](https://github.com/wyzowl/sfx-kit) (CC0), at another volume.
