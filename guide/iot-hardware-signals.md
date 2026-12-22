# 智能硬件上报信号

日期：2026-12-08

## 目标

通过智能硬件方式接入的设备不再读取本机智能体。握手和心跳上报主机名、系统，以及已经连上的蓝牙音频口。IOT 抽屉在在线状态旁列出这些口。超级 AI 不调用它们。

智能体仍从智能体平台的 MCP 连接进入 Ant。

## 非目标

- 不派发任务到这些信号，也不把它们写进 Ant。
- 不扫描 GPIO、传感器或未连接的蓝牙设备。
- 不改连接器的任务领取循环。名册里没有智能体之后，新的派发对不上这个节点。
- 电脑平台（darwin、win32、windows）的连接器继续上报智能体。

## 选定做法

智能硬件指 `plugin` 或 `webhook`，且平台不是 darwin、win32、windows。

这类节点的握手、登记和心跳丢掉上报来的智能体。蓝牙音频口只收录 `Connected: yes` 且带 Audio Sink 的设备。信号只保存和展示，不执行。

```json
{"id":"bt:MAC","name":"IN糖6","kind":"audio","direction":"control","state":"connected"}
```

格式：

- `id` 稳定，蓝牙口继续用 `bt:MAC`。
- `direction` 只留 `collect`（采集）和 `control`（控制）。旧的 `play` 读入时收成 `control`。
- `kind` 这一步仍只收 `audio`。GPIO、传感器等有第二种真实设备再加，不做种类注册表。
- `state` 只描述端上看到的事实，例如 `connected`。

## 验收

- 树莓派连接器心跳后，云端该节点的智能体名单为空。
- 上报 `direction=play` 时，名册里写成 `control`。
- IOT 的智能硬件抽屉里，pi-qiubin2021 下面能看到已连接的 IN糖6，方向显示为控制。
- 一台 darwin 连接器仍然必须带智能体才能握手。

## 继续或停止

到 2026-12-15：云端 IOT 上这只音响显示为控制，且名册里不再出现 `play`。若页面仍写播放，或音响未连接，这一步不算完成。

## 独立硬件指令协议

下面的 API 面向实现了指令执行和读回的专用硬件端。IOT 信号上报、普通执行节点和语音终端沿用各自的入口。接入时，设备适配器负责校验设备支持的动作与参数，按自身能力执行并读回状态。

1. 操作员使用本机会话或管理令牌，向 `POST /api/v2/enrollments` 申请 `role=hardware` 的一次性登记券。设备用登记券调用 `POST /api/v2/nodes/enroll`，保存返回的 `node_token`，后续放在 `X-Node-Token`。使用独立的设备 ID。
2. 操作员向 `POST /api/v2/hardware/commands` 显式提交设备 ID、命令、参数及可选幂等键。单次授权只覆盖这组参数和目标，最长 120 秒。SuperAgent 准入策略约束来源与操作员身份类别，策略版本更新会使未执行的指令失去授权。`off` 暂停常规控制，明确提交且通过准入检查的 `emergency_stop` 仍可排队，并优先领取。模型和自动化均不获得提交权限。
3. 设备向 `POST /api/v2/hardware/commands/claim` 领取指令 ID。随后用 `POST /api/v2/hardware/commands/{id}/start` 请求执行，服务端复核设备凭据、目标、有效期、撤销与策略版本。收到 `authorized` 及参数后，设备在有效期内开始动作。同一个 ID 只发放一次执行许可。启动响应丢失、进程重启或执行结果不明时，设备应读回核对，避免重新下发动作。
4. 用 `POST /api/v2/hardware/commands/{id}/report` 提交 `outcome` 和 `observation`。结果为 `verified`、`failed` 或 `uncertain`。验证成功需携带设备读回，急停需报告 `{"stopped": true}`。重复提交相同结果返回原记录。
5. 操作员用 `GET /api/v2/hardware/commands/{id}` 查询状态。已领取或已获执行许可都还在等待物理结果。执行许可发出后，到期仍无回报时显示 `uncertain`，设备仍可补报。升级前直接标为 `applied` 的历史记录也显示 `uncertain`。操作员可用 `POST /api/v2/hardware/commands/{id}/cancel` 撤销未获执行许可的指令，或用 `POST /api/v2/hardware/devices/{id}/revoke` 撤销硬件凭据。

远程急停依赖设备在线和端侧实现。硬件本地急停应独立生效，服务端根据设备读回记录结果。
