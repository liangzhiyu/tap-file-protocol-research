from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
import fcntl
import os
import re
import subprocess
import uuid


PROTOCOL_VERSION = "1"
MESSAGE_SCHEMA = "tapfile.message.v1"
RECEIPT_SCHEMA = "tapfile.receipt.v1"
ARTIFACT_SCHEMA_PREFIX = "tapfile.artifact"
PROTOCOL_DIRS = ("inbox", "reviews", "findings", "handoff", "receipts", "state", "locks", "tmp", "worktrees")
_SAFE_COMPONENT = re.compile(r"[^A-Za-z0-9_.-]+")


class MessageNotFound(FileNotFoundError):
    """Raised when a message id cannot be found in the comms directory."""


@dataclass(frozen=True)
class Message:
    id: str
    path: Path
    metadata: dict[str, Any]
    body: str


@dataclass(frozen=True)
class Receipt:
    message_id: str
    agent: str
    status: str
    path: Path
    metadata: dict[str, Any]


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _compact_ts(value: str) -> str:
    return value.replace(":", "").replace("-", "")


def _safe_component(value: str) -> str:
    cleaned = _SAFE_COMPONENT.sub("-", value.strip()).strip("-._")
    return cleaned or "agent"


def _encode_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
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


def _render_key_values(metadata: dict[str, Any]) -> str:
    return "\n".join(f"{key}: {_encode_scalar(value)}" for key, value in metadata.items())


def _render_frontmatter(metadata: dict[str, Any]) -> str:
    return f"---\n{_render_key_values(metadata)}\n---"


def _parse_key_values(text: str, path: Path) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        if ":" not in line:
            raise ValueError(f"malformed metadata line in {path}: {line!r}")
        key, value = line.split(":", 1)
        metadata[key.strip()] = _decode_scalar(value)
    return metadata


def parse_message_file(path: Path | str) -> Message:
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise ValueError(f"message missing YAML frontmatter: {path}")
    try:
        frontmatter, body = text[4:].split("\n---\n", 1)
    except ValueError as exc:
        raise ValueError(f"message has malformed YAML frontmatter: {path}") from exc
    metadata = _parse_key_values(frontmatter, path)
    message_id = str(metadata.get("id") or path.stem)
    if body.startswith("\n"):
        body = body[1:]
    return Message(id=message_id, path=path, metadata=metadata, body=body.rstrip("\n"))


def parse_receipt_file(path: Path | str) -> Receipt:
    path = Path(path)
    metadata = _parse_key_values(path.read_text(encoding="utf-8"), path)
    return Receipt(
        message_id=str(metadata.get("message_id", "")),
        agent=str(metadata.get("agent", "")),
        status=str(metadata.get("status", "")),
        path=path,
        metadata=metadata,
    )


class TapComms:
    """Production-oriented file-backed collaboration store.

    The inbox file is the canonical message. Writes are atomic, guarded by an
    advisory process lock, and receipts are parsed evidence records. Real-time
    bridges should treat this store as the durable source of truth.
    """

    def __init__(self, root: Path | str = ".tap-comms") -> None:
        self.root = Path(root)

    def init(self) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        for name in PROTOCOL_DIRS:
            (self.root / name).mkdir(parents=True, exist_ok=True)
        config = self.root / "tapfile.json"
        if not config.exists():
            self._atomic_write(config, '{\n  "schema": "tapfile.config.v1",\n  "protocol_version": "1"\n}\n')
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
        with self._locked("inbox"):
            created_at = _now_iso()
            message_id = f"msg-{_compact_ts(created_at)}-{uuid.uuid4().hex[:8]}"
            full_metadata: dict[str, Any] = {
                "schema": MESSAGE_SCHEMA,
                "protocol_version": PROTOCOL_VERSION,
                "id": message_id,
                "from": sender,
                "to": recipient,
                "type": message_type,
                "created_at": created_at,
                "status": "pending",
            }
            if metadata:
                full_metadata.update(metadata)
            filename = f"{_compact_ts(created_at)}_{_safe_component(sender)}_to_{_safe_component(recipient)}_{message_id}.md"
            path = self.root / "inbox" / filename
            self._atomic_write(path, f"{_render_frontmatter(full_metadata)}\n\n{body.rstrip()}\n")
            return parse_message_file(path)

    def inbox(self, agent: str, include_acked: bool = False) -> list[Message]:
        self.init()
        messages = self.messages()
        filtered = [message for message in messages if message.metadata.get("to") == agent]
        if include_acked:
            return filtered
        acked_ids = {receipt.message_id for receipt in self.receipts(agent=agent)}
        return [message for message in filtered if message.id not in acked_ids]

    def messages(self) -> list[Message]:
        self.init()
        return [parse_message_file(path) for path in sorted((self.root / "inbox").glob("*.md"))]

    def receipts(self, agent: str | None = None) -> list[Receipt]:
        self.init()
        receipts = [parse_receipt_file(path) for path in sorted((self.root / "receipts").glob("*.yaml"))]
        if agent is None:
            return receipts
        return [receipt for receipt in receipts if receipt.agent == agent]

    def ack(self, message_id: str, agent: str, status: str = "processed") -> Path:
        self.init()
        with self._locked("receipts"):
            message = self.find_message(message_id)
            existing = self._receipt_for(message.id, agent)
            if existing is not None:
                return existing.path
            created_at = _now_iso()
            receipt_metadata = {
                "schema": RECEIPT_SCHEMA,
                "protocol_version": PROTOCOL_VERSION,
                "message_id": message.id,
                "agent": agent,
                "status": status,
                "created_at": created_at,
                "source": str(message.path.relative_to(self.root)),
            }
            path = self.root / "receipts" / f"{_compact_ts(created_at)}_{_safe_component(agent)}_{message.id}.yaml"
            self._atomic_write(path, _render_key_values(receipt_metadata) + "\n")
            return path

    def find_message(self, message_id: str) -> Message:
        self.init()
        for message in self.messages():
            if message.id == message_id:
                return message
        raise MessageNotFound(message_id)

    def write_artifact(self, kind: str, agent: str, title: str, body: str, metadata: dict[str, Any] | None = None) -> Path:
        if kind not in {"reviews", "findings", "handoff"}:
            raise ValueError("kind must be one of: reviews, findings, handoff")
        self.init()
        with self._locked(kind):
            created_at = _now_iso()
            artifact_metadata = {
                "schema": f"{ARTIFACT_SCHEMA_PREFIX}.{kind}.v1",
                "protocol_version": PROTOCOL_VERSION,
                "id": f"{kind[:-1]}-{_compact_ts(created_at)}-{uuid.uuid4().hex[:8]}",
                "agent": agent,
                "title": title,
                "created_at": created_at,
            }
            if metadata:
                artifact_metadata.update(metadata)
            path = self.root / kind / f"{_compact_ts(created_at)}_{_safe_component(agent)}_{_safe_component(title)}.md"
            self._atomic_write(path, f"{_render_frontmatter(artifact_metadata)}\n\n{body.rstrip()}\n")
            return path

    def status(self) -> dict[str, Any]:
        errors: list[str] = []
        warnings: list[str] = []
        messages, receipts = self._safe_scan(errors, warnings)
        status = self._status_from(messages, receipts)
        status["ok"] = not errors
        status["errors"] = errors
        status["warnings"] = warnings
        return status

    def _status_from(self, messages: list[Message], receipts: list[Receipt]) -> dict[str, Any]:
        acked = {(receipt.message_id, receipt.agent) for receipt in receipts}
        pending_by_agent: dict[str, int] = {}
        for message in messages:
            recipient = str(message.metadata.get("to", ""))
            if recipient and (message.id, recipient) not in acked:
                pending_by_agent[recipient] = pending_by_agent.get(recipient, 0) + 1
        artifacts = {kind: len(list((self.root / kind).glob("*.md"))) for kind in ["reviews", "findings", "handoff"]}
        return {
            "root": str(self.root),
            "protocol_version": PROTOCOL_VERSION,
            "messages": len(messages),
            "receipts": len(receipts),
            "pending_by_agent": dict(sorted(pending_by_agent.items())),
            "artifacts": artifacts,
        }

    def doctor(self) -> dict[str, Any]:
        errors: list[str] = []
        warnings: list[str] = []
        valid_messages, valid_receipts = self._safe_scan(errors, warnings)
        return {"ok": not errors, "errors": errors, "warnings": warnings, "status": self._status_from(valid_messages, valid_receipts)}

    def _safe_scan(self, errors: list[str], warnings: list[str]) -> tuple[list[Message], list[Receipt]]:
        valid_messages: list[Message] = []
        valid_receipts: list[Receipt] = []
        if not self.root.exists():
            errors.append(f"missing root: {self.root}")
            return valid_messages, valid_receipts
        for name in PROTOCOL_DIRS:
            if not (self.root / name).is_dir():
                errors.append(f"missing directory: {name}")
        for path in sorted((self.root / "inbox").glob("*.md")):
            try:
                message = parse_message_file(path)
                valid_messages.append(message)
                if message.metadata.get("schema") != MESSAGE_SCHEMA:
                    warnings.append(f"unexpected message schema: {path.name}")
                if not message.metadata.get("to"):
                    errors.append(f"message missing recipient: {path.name}")
            except Exception as exc:  # noqa: BLE001 - diagnostics should continue
                errors.append(f"invalid message {path.name}: {exc}")
        for path in sorted((self.root / "receipts").glob("*.yaml")):
            try:
                receipt = parse_receipt_file(path)
                valid_receipts.append(receipt)
            except Exception as exc:  # noqa: BLE001 - diagnostics should continue
                errors.append(f"invalid receipt {path.name}: {exc}")
                continue
            if not receipt.message_id or not receipt.agent:
                errors.append(f"invalid receipt: {receipt.path.name}")
            if receipt.message_id and all(message.id != receipt.message_id for message in valid_messages):
                warnings.append(f"orphan receipt: {receipt.path.name}")
        for path in sorted((self.root / "tmp").glob("*.tmp")) if (self.root / "tmp").is_dir() else []:
            warnings.append(f"stale temp file: {path.name}")
        return valid_messages, valid_receipts

    def init_worktree(self, repo: Path | str, agent: str, branch: str | None = None, path: Path | str | None = None) -> Path:
        repo = Path(repo)
        if path is None:
            path = self.root / "worktrees" / _safe_component(agent)
        path = Path(path).resolve()
        branch = branch or f"tapfile/{_safe_component(agent)}"
        self.init()
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-B", branch, str(path)], check=True, text=True, capture_output=True)
        return path

    def _receipt_for(self, message_id: str, agent: str) -> Receipt | None:
        for receipt in self.receipts(agent=agent):
            if receipt.message_id == message_id:
                return receipt
        return None

    @contextmanager
    def _locked(self, name: str) -> Iterator[None]:
        self.init()
        lock_path = self.root / "locks" / f"{_safe_component(name)}.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("w", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _atomic_write(self, path: Path, content: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.root / "tmp" / f"{path.name}.{uuid.uuid4().hex}.tmp"
        tmp_path.parent.mkdir(parents=True, exist_ok=True)
        with tmp_path.open("w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        dir_fd = os.open(str(path.parent), os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
