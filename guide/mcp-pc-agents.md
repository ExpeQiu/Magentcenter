# MCP 端登记为本地 PC 智能体平台

日期：2026-12-08  
选定做法：MCP 会话代表一台本地 PC 上的智能体平台。客户端经同一条会话登记全部子智能体。侧栏把 `mode=mcp` 放进「本地PC-智能体平台」。

## 目标

云端名册里，一条已配对的 MCP 端出现在侧栏「本地PC-智能体平台」下。客户端调用 `register_agents` 后，该端的智能体数量和名字与上报名单一致。会话上的后续 MCP 调用刷新 `last_seen`。

## 非目标

- 不把技能目录暴露成 MCP 工具。
- 不替换 fleet 上 IOT 智能硬件的领取通道。MCP 端自己的分派和回流见 [mcp-task-channel.md](./mcp-task-channel.md)。
- 不把树莓派的 `plugin` 节点改分组。只有 `mode=mcp` 进入这一档。

## 选定做法

1. 侧栏分组文案改为「本地PC-智能体平台」。`mode=mcp` 的端归入这一档，仍按其他端查看，云端控制台不进入它的界面。
2. MCP 增加工具 `register_agents`。参数是 `agents`（`id`、`name`、`runtime`、`model`、可选 `duty`）和可选 `hostname`。只保留 `openclaw` / `hermes`。写入该会话对应端的 `agents_json`、`seen_json`、`runtimes_json`。
3. `ping`、`tools/list`、`tools/call` 等已认证调用更新 `last_seen`。
4. OpenClaw 的 stdio 桥在会话有效后扫描 `openclaw agents list --json`，调用 `register_agents`，并定期 `ping`。扫描失败不把名册清空。

## 验收标准

- 配对后的 MCP 端在分组函数里属于 `pc`。
- `register_agents` 写入的智能体能从 `GET /api/fleet/nodes` 读回；非法 runtime 被丢掉。
- 未带会话时调用该工具被拒绝。
- 测试不扫描本机 OpenClaw，也不派发任务。

## 继续或停止

2026-12-15 前，若配对后的 MCP 端调用 `register_agents` 不能在名册里读回它上报的 OpenClaw 智能体，就停止，不把派发改到 MCP 上。
