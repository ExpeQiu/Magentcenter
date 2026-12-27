# AgentCenter 的 CMharness 独立副本

复制自 [ExpeQiu/CPclaw 的 CMharness](https://github.com/ExpeQiu/CPclaw/tree/5e58749ce6d8d2fec93956e0adf7e4277efd82ac/CMharness)，固定提交为 `5e58749ce6d8d2fec93956e0adf7e4277efd82ac`。目录内的 `UPSTREAM` 和 `seam.patch` 保留 CPclaw 自身的 Mharness 来源信息。AgentCenter 不需要检出其他仓库或连接 CPclaw。

本地版本使用包内相对导入，把 `hostturn.py` 的聊天循环提取成可由 JSONL 命令行和异步宿主共同驱动的 `chat_steps`。`cmharness/kernel.py` 提供内核入口、分工和补充评审决策。宿主适配代码在 [superagent](../domain/superagent/host.py)，工作流与预算见 [SuperAI 任务分配与回收](../../../guide/super-ai-task-lifecycle.md)。

在本目录使用以下命令验证独立运行。

```sh
python3 -m unittest discover -s tests -v
python3 -m cmharness run --workspace examples --task task.json --out runs
```

`python3 -m cmharness turn` 保留原有宿主通信协议，使用单行 JSON 交换工具结果和模型动作。AgentCenter 服务在进程内调用内核，使用自身的任务和会话数据库。
