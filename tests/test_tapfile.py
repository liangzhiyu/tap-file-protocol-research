from pathlib import Path

import pytest

from tapfile.protocol import TapComms, MessageNotFound, parse_message_file


def test_init_creates_protocol_directories(tmp_path):
    comms = TapComms(tmp_path / ".tap-comms")

    created = comms.init()

    assert created == comms.root
    for name in ["inbox", "reviews", "findings", "handoff", "receipts", "state"]:
        assert (comms.root / name).is_dir()


def test_send_writes_markdown_message_with_yaml_metadata(tmp_path):
    comms = TapComms(tmp_path / ".tap-comms")
    comms.init()

    message = comms.send(
        sender="agent-a",
        recipient="agent-b",
        message_type="review-request",
        body="Please review branch feat/demo.",
        metadata={"branch": "feat/demo", "requires_response": True},
    )

    assert message.path.exists()
    assert message.path.parent == comms.root / "inbox"
    parsed = parse_message_file(message.path)
    assert parsed.metadata["id"] == message.id
    assert parsed.metadata["from"] == "agent-a"
    assert parsed.metadata["to"] == "agent-b"
    assert parsed.metadata["type"] == "review-request"
    assert parsed.metadata["branch"] == "feat/demo"
    assert parsed.metadata["requires_response"] is True
    assert parsed.body == "Please review branch feat/demo."


def test_inbox_lists_only_messages_for_recipient_in_created_order(tmp_path):
    comms = TapComms(tmp_path / ".tap-comms")
    comms.init()

    first = comms.send("agent-a", "agent-b", "note", "first")
    comms.send("agent-a", "agent-c", "note", "not for b")
    second = comms.send("agent-c", "agent-b", "note", "second")

    inbox = comms.inbox("agent-b")

    assert [m.id for m in inbox] == [first.id, second.id]
    assert [m.body for m in inbox] == ["first", "second"]


def test_ack_writes_receipt_and_removes_message_from_pending_inbox(tmp_path):
    comms = TapComms(tmp_path / ".tap-comms")
    comms.init()
    message = comms.send("agent-a", "agent-b", "note", "hello")

    receipt = comms.ack(message.id, agent="agent-b", status="processed")

    assert receipt.exists()
    receipt_text = receipt.read_text()
    assert f"message_id: {message.id}" in receipt_text
    assert "agent: agent-b" in receipt_text
    assert "status: processed" in receipt_text
    assert comms.inbox("agent-b") == []


def test_ack_unknown_message_raises_clear_error(tmp_path):
    comms = TapComms(tmp_path / ".tap-comms")
    comms.init()

    with pytest.raises(MessageNotFound, match="missing"):
        comms.ack("missing", agent="agent-b")
