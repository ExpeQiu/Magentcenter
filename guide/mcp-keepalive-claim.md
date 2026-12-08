# MCP 端探活，并用 fleet 领取任务

日期：2026-12-09

## 目标

树莓派上的 MCP 桥在 OpenClaw 网关待机时也保持心跳，Ant 里的嘉宝和 info-agent随这条端显示在线。派到这条端上的任务由同一台树莓派用现有 `/api/fleet/claim` 和 `finish` 领走并执行。

## 非目标

- 不把领取、回写做成 MCP 工具。工具仍只有 `ping` 和 `register_agents`。
- 不让智能硬件连接器再上报智能体。
- 不在这一步做语音播放。

## 选定做法

1. 桥接以 `--serve` 常驻。每 20 秒 `ping`。没有执行令牌时，带 `X-Need-Node-Token: 1` 向云端要一次，只在这次 `ping` 的结果里返回明文，之后只存哈希。令牌落在桥接目录，不进 MCP 工具。
2. 云端没有本机调用方时，超级 AI 仍把任务排到目标端上，调用方记为 `cloud`。树莓派用该端的 fleet 令牌领取，并在本机执行 OpenClaw。

## 验收

- 常驻进程在跑时，MCP 端 `last_seen` 不超过心跳窗口，Ant 显示在线。
- 没有本机节点时，`call_peer_as_cloud` 能把任务排到已绑定的 MCP 端，`claim` 能领到。
- `tools/list` 仍然只有 `ping` 和 `register_agents`。

## 继续或停止

到 2026-12-15：Ant 上嘉宝显示在线，且一条排到该端的任务能被树莓派领走。若常驻进程退出后仍显示在线，或领取走了新的 MCP 工具，这一步不算完成。
