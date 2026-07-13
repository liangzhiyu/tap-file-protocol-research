from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .protocol import MessageNotFound, TapComms


class TapfileError(Exception):
    def __init__(self, code: str, message: str, exit_code: int = 2) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code


def _message_payload(message) -> dict[str, Any]:
    return {
        "id": message.id,
        "from": message.metadata.get("from"),
        "to": message.metadata.get("to"),
        "type": message.metadata.get("type"),
        "created_at": message.metadata.get("created_at"),
        "path": str(message.path),
        "metadata": message.metadata,
        "body": message.body,
    }


def _print_json(payload: Any, *, stderr: bool = False) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2), file=sys.stderr if stderr else sys.stdout)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tapfile", description="Production-oriented file-based protocol for LLM agent collaboration")
    parser.add_argument("--comms-dir", default=".tap-comms", help="Shared communication directory")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="Create the comms directory layout")
    sub.add_parser("status", help="Show message, receipt, pending, and artifact counts")
    sub.add_parser("doctor", help="Validate store integrity and runtime evidence")

    send = sub.add_parser("send", help="Write a canonical inbox message")
    send.add_argument("--from", dest="sender", required=True)
    send.add_argument("--to", dest="recipient", required=True)
    send.add_argument("--type", dest="message_type", default="note")
    send.add_argument("--body", required=True)
    send.add_argument("--meta", action="append", default=[], help="Extra metadata as key=value; repeatable")

    inbox = sub.add_parser("inbox", help="List pending inbox messages for an agent")
    inbox.add_argument("agent")
    inbox.add_argument("--include-acked", action="store_true")

    watch = sub.add_parser("watch", help="Poll inbox for an agent and print pending messages")
    watch.add_argument("agent")
    watch.add_argument("--once", action="store_true", help="Check once and exit")
    watch.add_argument("--interval", type=float, default=2.0, help="Poll interval in seconds")
    watch.add_argument("--max-iterations", type=int, default=0, help="Stop after N polls; 0 means forever unless --once")

    read = sub.add_parser("read", help="Read one inbox message by id")
    read.add_argument("message_id")

    ack = sub.add_parser("ack", help="Write a receipt for a message")
    ack.add_argument("message_id")
    ack.add_argument("--agent", required=True)
    ack.add_argument("--status", default="processed")

    artifact = sub.add_parser("artifact", help="Write a review, finding, or handoff artifact")
    artifact.add_argument("kind", choices=["reviews", "findings", "handoff"])
    artifact.add_argument("--agent", required=True)
    artifact.add_argument("--title", required=True)
    artifact.add_argument("--body", required=True)
    artifact.add_argument("--meta", action="append", default=[], help="Extra metadata as key=value; repeatable")

    worktree = sub.add_parser("worktree", help="Manage git worktrees for agent isolation")
    worktree_sub = worktree.add_subparsers(dest="worktree_command", required=True)
    worktree_init = worktree_sub.add_parser("init", help="Create or reset an agent worktree")
    worktree_init.add_argument("--repo", required=True, help="Git repository root")
    worktree_init.add_argument("--agent", required=True, help="Concrete agent name")
    worktree_init.add_argument("--branch", help="Branch name; defaults to tapfile/<agent>")
    worktree_init.add_argument("--path", help="Output worktree path")

    return parser


def _parse_meta(items: list[str]) -> dict[str, str]:
    metadata: dict[str, str] = {}
    for item in items:
        if "=" not in item:
            raise TapfileError("INVALID_META", f"--meta must be key=value, got: {item}")
        key, value = item.split("=", 1)
        if not key:
            raise TapfileError("INVALID_META", "--meta key cannot be empty")
        metadata[key] = value
    return metadata


def _watch_once(comms: TapComms, agent: str) -> dict[str, Any]:
    return {"agent": agent, "messages": [_message_payload(message) for message in comms.inbox(agent)]}


def run(args: argparse.Namespace) -> int:
    comms = TapComms(Path(args.comms_dir))

    if args.command == "init":
        root = comms.init()
        _print_json({"status": "ok", "root": str(root), "dirs": ["inbox", "reviews", "findings", "handoff", "receipts", "state", "locks", "tmp", "worktrees"]})
        return 0

    if args.command == "status":
        _print_json(comms.status())
        return 0

    if args.command == "doctor":
        report = comms.doctor()
        _print_json(report)
        return 0 if report["ok"] else 1

    if args.command == "send":
        message = comms.send(args.sender, args.recipient, args.message_type, args.body, _parse_meta(args.meta))
        _print_json(_message_payload(message))
        return 0

    if args.command == "inbox":
        _print_json([_message_payload(message) for message in comms.inbox(args.agent, include_acked=args.include_acked)])
        return 0

    if args.command == "watch":
        iterations = 1 if args.once else args.max_iterations
        count = 0
        while True:
            payload = _watch_once(comms, args.agent)
            if args.once or payload["messages"]:
                _print_json(payload)
                return 0
            count += 1
            if iterations and count >= iterations:
                _print_json(payload)
                return 0
            time.sleep(args.interval)

    if args.command == "read":
        _print_json(_message_payload(comms.find_message(args.message_id)))
        return 0

    if args.command == "ack":
        path = comms.ack(args.message_id, args.agent, args.status)
        _print_json({"status": args.status, "message_id": args.message_id, "agent": args.agent, "path": str(path)})
        return 0

    if args.command == "artifact":
        path = comms.write_artifact(args.kind, args.agent, args.title, args.body, _parse_meta(args.meta))
        _print_json({"status": "ok", "kind": args.kind, "path": str(path)})
        return 0

    if args.command == "worktree" and args.worktree_command == "init":
        path = comms.init_worktree(args.repo, args.agent, branch=args.branch, path=args.path)
        _print_json({"status": "ok", "agent": args.agent, "path": str(path)})
        return 0

    raise TapfileError("UNKNOWN_COMMAND", f"unknown command: {args.command}")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return run(args)
    except MessageNotFound as exc:
        _print_json({"ok": False, "code": "MESSAGE_NOT_FOUND", "message": str(exc)}, stderr=True)
        return 2
    except TapfileError as exc:
        _print_json({"ok": False, "code": exc.code, "message": exc.message}, stderr=True)
        return exc.exit_code
    except subprocess.CalledProcessError as exc:
        _print_json({"ok": False, "code": "SUBPROCESS_FAILED", "message": exc.stderr or str(exc)}, stderr=True)
        return 1
    except Exception as exc:  # noqa: BLE001 - CLI boundary must be structured
        _print_json({"ok": False, "code": "INTERNAL_ERROR", "message": str(exc)}, stderr=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
