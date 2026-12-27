"""CLI。成功时标准输出只有本次 Run 目录的绝对路径。"""

import argparse
import sys
import uuid
from pathlib import Path

from .model import command_model, decide as default_decide
from .runner import TaskError, abort, exit_code_for, load_task, run
from .tools import read as default_read


def main(argv=None, decide=None, read=None, hooks=None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    parser = argparse.ArgumentParser(prog="cmharness")
    sub = parser.add_subparsers(dest="command", required=True)
    run_parser = sub.add_parser("run")
    run_parser.add_argument("--workspace", required=True)
    run_parser.add_argument("--task", required=True)
    run_parser.add_argument("--out", required=True)
    run_parser.add_argument("--model-command", metavar="EXECUTABLE", help="外部模型适配器可执行文件路径")
    sub.add_parser("turn")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else 2
    if args.command == "turn":
        from .hostturn import serve

        for stream in (sys.stdin, sys.stdout):
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure is not None:
                reconfigure(encoding="utf-8")
        return serve(sys.stdin, sys.stdout)
    out = _against_cwd(args.out)
    run_id = str(uuid.uuid4())
    run_dir = out / run_id
    try:
        run_dir.mkdir(parents=True)
    except OSError as exc:
        detail = exc.strerror or str(exc)
        print(f"output_error: 无法创建目录 {run_dir}: {detail}", file=sys.stderr)
        return 5
    workspace = _against_cwd(args.workspace)
    try:
        task = load_task(workspace, args.task)
    except TaskError as exc:
        try:
            result = abort(run_dir, run_id, exc)
        except OSError as output_exc:
            detail = output_exc.strerror or str(output_exc)
            print(f"output_error: 无法记录结果 {run_dir}: {detail}", file=sys.stderr)
            return 5
        _report(result)
        return exit_code_for(result)
    result = run(
        task,
        workspace,
        run_dir,
        decide or (command_model(args.model_command) if args.model_command else default_decide),
        read or default_read,
        hooks=hooks,
    )
    if result["status"] == "succeeded":
        print(str(run_dir.resolve()))
        return 0
    _report(result)
    return exit_code_for(result)


def _against_cwd(text: str) -> Path:
    path = Path(text)
    if path.is_absolute():
        return path
    return Path.cwd() / path


def _report(result: dict) -> None:
    error = result.get("error") or {}
    code = error.get("code", "failed")
    message = error.get("message", "")
    print(f"{code}: {message}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
