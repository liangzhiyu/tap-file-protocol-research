from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .protocol import MessageNotFound, TapComms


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


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tapfile", description="Minimal file-based protocol for LLM agent collaboration")
    parser.add_argument("--comms-dir", default=".tap-comms", help="Shared communication directory")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="Create the comms directory layout")

    send = sub.add_parser("send", help="Write a canonical inbox message")
    send.add_argument("--from", dest="sender", required=True)
    send.add_argument("--to", dest="recipient", required=True)
    send.add_argument("--type", dest="message_type", default="note")
    send.add_argument("--body", required=True)
    send.add_argument("--meta", action="append", default=[], help="Extra metadata as key=value; repeatable")

    inbox = sub.add_parser("inbox", help="List pending inbox messages for an agent")
    inbox.add_argument("agent")
    inbox.add_argument("--include-acked", action="store_true")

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

    return parser


def _parse_meta(items: list[str]) -> dict[str, str]:
    metadata: dict[str, str] = {}
    for item in items:
        if "=" not in item:
            raise SystemExit(f"--meta must be key=value, got: {item}")
        key, value = item.split("=", 1)
        metadata[key] = value
    return metadata


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    comms = TapComms(Path(args.comms_dir))

    try:
        if args.command == "init":
            root = comms.init()
            _print_json({"status": "ok", "root": str(root), "dirs": ["inbox", "reviews", "findings", "handoff", "receipts", "state"]})
            return 0

        if args.command == "send":
            message = comms.send(args.sender, args.recipient, args.message_type, args.body, _parse_meta(args.meta))
            _print_json(_message_payload(message))
            return 0

        if args.command == "inbox":
            _print_json([_message_payload(message) for message in comms.inbox(args.agent, include_acked=args.include_acked)])
            return 0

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

    except MessageNotFound as exc:
        print(f"message not found: {exc}", file=sys.stderr)
        return 2

    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
