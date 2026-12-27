"""本地读工具。授权与实际读取分开，被拒请求不会进入 read。"""

import hashlib
from pathlib import Path


class ToolError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class ReadError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class ReadResult(str):
    """读到的文本。sha256 是原始字节摘要，便于证据比对。"""

    sha256: str

    def __new__(cls, text: str, sha256: str):
        value = str.__new__(cls, text)
        value.sha256 = sha256
        return value


def unsafe_relative(path_text: str) -> bool:
    if not isinstance(path_text, str) or path_text == "" or "\x00" in path_text:
        return True
    path = Path(path_text)
    return path.is_absolute() or ".." in path.parts


def authorize(workspace: Path, source: str, args: dict) -> Path:
    """核对工具参数是否指向任务授权的那个工作区文件。不读取内容。"""
    if not isinstance(args, dict):
        raise ToolError("path_denied", "路径不在授权范围内")
    path_text = args.get("path")
    if not isinstance(path_text, str) or unsafe_relative(path_text) or path_text != source:
        raise ToolError("path_denied", "路径不在授权范围内")
    root = Path(workspace).resolve()
    candidate = (root / path_text).resolve()
    if not candidate.is_relative_to(root):
        raise ToolError("path_denied", "解析后的路径逃出工作区")
    if not candidate.is_file():
        raise ToolError("path_denied", "授权路径不是普通文件")
    return candidate


def read(path: Path, limit: int) -> ReadResult:
    """最多读取 limit 个字节。超过则拒绝；恰好等于上限可以读。"""
    try:
        with open(path, "rb") as handle:
            data = handle.read(limit + 1)
    except OSError as exc:
        detail = exc.strerror or str(exc)
        raise ReadError("read_error", f"读取失败：{detail}") from exc
    if len(data) > limit:
        raise ReadError("input_too_large", "资料超过字节上限")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ReadError("read_error", "资料不是严格 UTF-8") from exc
    return ReadResult(text, hashlib.sha256(data).hexdigest())
