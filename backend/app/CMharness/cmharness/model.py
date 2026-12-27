"""确定性的离线摘录模型与可选的外部模型命令。"""

import json
import subprocess


def decide(task_view: dict, history: list) -> dict:
    source = task_view["source"]
    if not history:
        return {"type": "call_tool", "name": "read_file", "args": {"path": source}}
    text = next(item["text"] for item in reversed(history)
                if item.get("type") == "tool_result" and item["path"] == source)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    headings = task_view["sections"]
    if len(lines) < len(headings):
        raise ValueError("离线摘录需要每个栏目至少对应一行非空原文")
    return {
        "type": "finish",
        "sections": [
            {"heading": heading, "body": line, "source": source, "quote": line}
            for heading, line in zip(headings, lines)
        ],
    }


def command_model(executable: str):
    """调用操作者指定的可执行适配器，每轮交换一份 JSON。"""
    def invoke(task_view, history):
        request = json.dumps({"task": task_view, "history": history}, ensure_ascii=False)
        try:
            response = subprocess.run(
                [executable], input=request, capture_output=True, encoding="utf-8",
                timeout=30, check=True,
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError("模型命令超过 30 秒") from None
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(f"模型命令退出码 {exc.returncode}") from None
        try:
            return json.loads(response.stdout)
        except json.JSONDecodeError:
            # runner 将无效动作反馈给模型，修正尝试计入轮次预算。
            return None
    return invoke
