from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import re
import uuid


PROTOCOL_DIRS = ("inbox", "reviews", "findings", "handoff", "receipts", "state")
_SAFE_COMPONENT = re.compile(r"[^A-Za-z0-9_.-]+")


class MessageNotFound(FileNotFoundError):
    """Raised when a message id cannot be found in the comms directory."""


@dataclass(frozen=True)
class Message:
    id: str
    path: Path
    metadata: dict[str, Any]
    body: str


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _safe_component(value: str) -> str:
    cleaned = _SAFE_COMPONENT.sub("-", value.strip()).strip("-._")
    return cleaned or "agent"


def _encode_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    text = str(value)
    if not text or text != text.strip() or any(ch in text for ch in [":", "#", "\n", "\r"]):
        escaped = text.replace('"', '\\"')
        return f'"{escaped}"'
    return text


def _decode_scalar(text: str) -> Any:
    text = text.strip()
    if text == "true":
        return True
    if text == "false":
        return False
    if text == "null":
        return None
    if len(text) >= 2 and text[0] == text[-1] == '"':
        return text[1:-1].replace('\\"', '"')
    return text


def _render_frontmatter(metadata: dict[str, Any]) -> str:
    lines = ["---"]
    for key, value in metadata.items():
        lines.append(f"{key}: {_encode_scalar(value)}")
    lines.append("---")
    return "\n".join(lines)


def parse_message_file(path: Path | str) -> Message:
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise ValueError(f"message missing YAML frontmatter: {path}")
    try:
        frontmatter, body = text[4:].split("\n---\n", 1)
    except ValueError as exc:
        raise ValueError(f"message has malformed YAML frontmatter: {path}") from exc

    metadata: dict[str, Any] = {}
    for line in frontmatter.splitlines():
        if not line.strip():
            continue
        if ":" not in line:
            raise ValueError(f"malformed metadata line in {path}: {line!r}")
        key, value = line.split(":", 1)
        metadata[key.strip()] = _decode_scalar(value)

    message_id = str(metadata.get("id") or path.stem)
    if body.startswith("\n"):
        body = body[1:]
    return Message(id=message_id, path=path, metadata=metadata, body=body.rstrip("\n"))


class TapComms:
    """File-backed collaboration store inspired by the tap protocol.

    The inbox file is the canonical message. Receipts are separate evidence that
    a named agent processed a message; they do not modify or delete the source
    message.
    """

    def __init__(self, root: Path | str = ".tap-comms") -> None:
        self.root = Path(root)

    def init(self) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        for name in PROTOCOL_DIRS:
            (self.root / name).mkdir(parents=True, exist_ok=True)
        return self.root

    def send(
        self,
        sender: str,
        recipient: str,
        message_type: str,
        body: str,
        metadata: dict[str, Any] | None = None,
    ) -> Message:
        self.init()
        created_at = _now_iso()
        message_id = f"msg-{created_at.replace(':', '').replace('-', '')}-{uuid.uuid4().hex[:8]}"
        full_metadata: dict[str, Any] = {
            "id": message_id,
            "from": sender,
            "to": recipient,
            "type": message_type,
            "created_at": created_at,
        }
        if metadata:
            full_metadata.update(metadata)

        filename = f"{created_at.replace(':', '').replace('-', '')}_{_safe_component(sender)}_to_{_safe_component(recipient)}_{message_id}.md"
        path = self.root / "inbox" / filename
        path.write_text(f"{_render_frontmatter(full_metadata)}\n\n{body.rstrip()}\n", encoding="utf-8")
        return parse_message_file(path)

    def inbox(self, agent: str, include_acked: bool = False) -> list[Message]:
        self.init()
        messages = [parse_message_file(path) for path in sorted((self.root / "inbox").glob("*.md"))]
        filtered = [message for message in messages if message.metadata.get("to") == agent]
        if include_acked:
            return filtered
        return [message for message in filtered if not self._has_receipt(message.id, agent)]

    def ack(self, message_id: str, agent: str, status: str = "processed") -> Path:
        self.init()
        message = self.find_message(message_id)
        created_at = _now_iso()
        receipt_metadata = {
            "message_id": message.id,
            "agent": agent,
            "status": status,
            "created_at": created_at,
            "source": str(message.path.relative_to(self.root)),
        }
        path = self.root / "receipts" / f"{created_at.replace(':', '').replace('-', '')}_{_safe_component(agent)}_{message.id}.yaml"
        lines = [f"{key}: {_encode_scalar(value)}" for key, value in receipt_metadata.items()]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def find_message(self, message_id: str) -> Message:
        self.init()
        for path in sorted((self.root / "inbox").glob("*.md")):
            message = parse_message_file(path)
            if message.id == message_id:
                return message
        raise MessageNotFound(message_id)

    def write_artifact(self, kind: str, agent: str, title: str, body: str, metadata: dict[str, Any] | None = None) -> Path:
        if kind not in {"reviews", "findings", "handoff"}:
            raise ValueError("kind must be one of: reviews, findings, handoff")
        self.init()
        created_at = _now_iso()
        artifact_metadata = {
            "id": f"{kind[:-1]}-{created_at.replace(':', '').replace('-', '')}-{uuid.uuid4().hex[:8]}",
            "agent": agent,
            "title": title,
            "created_at": created_at,
        }
        if metadata:
            artifact_metadata.update(metadata)
        path = self.root / kind / f"{created_at.replace(':', '').replace('-', '')}_{_safe_component(agent)}_{_safe_component(title)}.md"
        path.write_text(f"{_render_frontmatter(artifact_metadata)}\n\n{body.rstrip()}\n", encoding="utf-8")
        return path

    def _has_receipt(self, message_id: str, agent: str) -> bool:
        needle_message = f"message_id: {message_id}"
        needle_agent = f"agent: {agent}"
        for path in (self.root / "receipts").glob("*.yaml"):
            text = path.read_text(encoding="utf-8")
            if needle_message in text and needle_agent in text:
                return True
        return False
