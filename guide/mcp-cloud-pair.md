# 云端远程 MCP 配对

日期：2026-12-07  
2026-12-08 起，子智能体登记见 [mcp-pc-agents.md](./mcp-pc-agents.md)。派发仍不走 MCP。  
选定做法：云端提供远程 MCP 地址。客户端只填 URL，用配对码换成设备身份。不安装 AgentCenter。

## 目标

云端增加一个 Streamable HTTP MCP 端点。操作者在云端控制台生成一次性配对地址，把整段 URL 填进 MCP 客户端。客户端完成 MCP `initialize` 后，云端名册里出现这台端，状态为已绑定。本机不需要安装 AgentCenter，也不需要 node-agent。

## 非目标

- 不把技能目录暴露成 MCP 工具。
- 不把任务派发、领取、回写改成 MCP。
- 不替换现有 `/api/fleet/handshake`。那条握手仍要求对方报出 OpenClaw 或 Hermes 智能体。
- 不做 stdio 桥，也不做 edge 与云端互为 MCP 客户端。
- 配对地址被日志记下的风险这一期只提示，不另做 OAuth。

## 选定做法

1. 云端控制台已登录的人生成配对码。服务端只存哈希，明文只在这一次响应里出现。有效期 10 分钟，用过即废。
2. 给人的地址是 `https://云端/mcp?pair=配对码`。客户端配置里只填这一段 URL，不另填请求头。
3. `GET/POST /mcp` 实现 MCP Streamable HTTP。第一次 `initialize` 核对配对码，通过后建立会话，并在名册写入一台端：`mode=mcp`，平台 `mcp`，可以没有 OpenClaw/Hermes 智能体。
4. 会话标识放在服务端。同一配对码不能开第二个会话。客户端之后用会话继续连；配对码作废。
5. 这一期 MCP 只提供一个工具 `ping`，返回这台端的 id 和名称。用来证明会话已配对。
6. 名册里这台端按其他端显示。已有的「删除」可以把它移出名册，并作废会话。

## 验收标准

- 未带有效配对码或有效会话时，`/mcp` 的 `initialize` 被拒绝。
- 用一次配对码完成 `initialize` 后，`GET /api/fleet/nodes` 能看到这台 `mode=mcp` 的端，且 `bound=true`。
- 同一配对码的第二次 `initialize` 失败。
- `ping` 返回的 id 与名册中的 id 一致。
- 删除该端后，原会话再调 `ping` 失败。
- 上述路径有测试，不启动本机 AgentCenter 界面，也不扫描 OpenClaw。

## 继续或停止

2026-12-14 前，若一条只配置了配对 URL 的 MCP `initialize` 不能让云端名册出现对应端，就停止，不继续加派发或技能工具。
