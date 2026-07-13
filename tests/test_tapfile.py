import pytest

from tapfile.protocol import TapComms, MessageNotFound, parse_message_file


def test_init_creates_protocol_directories(tmp_path):
    comms = TapComms(tmp_path / ".tap-comms")

    created = comms.init()

    assert created == comms.root
    for name in ["inbox", "reviews", "findings", "handoff", "receipts", "state", "locks", "tmp", "worktrees"]:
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
    assert parsed.metadata["schema"] == "tapfile.message.v1"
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
    assert "schema: tapfile.receipt.v1" in receipt_text
    assert "agent: agent-b" in receipt_text
    assert "status: processed" in receipt_text
    assert comms.inbox("agent-b") == []


def test_ack_is_idempotent_for_same_agent_and_message(tmp_path):
    comms = TapComms(tmp_path / ".tap-comms")
    message = comms.send("agent-a", "agent-b", "note", "hello")

    first = comms.ack(message.id, agent="agent-b")
    second = comms.ack(message.id, agent="agent-b")

    assert first == second
    assert len(list((comms.root / "receipts").glob("*.yaml"))) == 1


def test_atomic_write_leaves_no_temp_files(tmp_path):
    comms = TapComms(tmp_path / ".tap-comms")

    comms.send("agent-a", "agent-b", "note", "hello")

    assert list(comms.root.rglob("*.tmp")) == []


def test_status_counts_messages_receipts_and_pending_by_agent(tmp_path):
    comms = TapComms(tmp_path / ".tap-comms")
    first = comms.send("agent-a", "agent-b", "note", "hello")
    comms.send("agent-c", "agent-b", "note", "second")
    comms.send("agent-a", "agent-c", "note", "third")
    comms.ack(first.id, agent="agent-b")

    status = comms.status()

    assert status["messages"] == 3
    assert status["receipts"] == 1
    assert status["pending_by_agent"] == {"agent-b": 1, "agent-c": 1}


def test_doctor_reports_ok_for_valid_store(tmp_path):
    comms = TapComms(tmp_path / ".tap-comms")
    comms.send("agent-a", "agent-b", "note", "hello")

    report = comms.doctor()

    assert report["ok"] is True
    assert report["errors"] == []


def test_doctor_reports_malformed_files_without_crashing(tmp_path):
    comms = TapComms(tmp_path / ".tap-comms")
    comms.init()
    (comms.root / "inbox" / "bad.md").write_text("not frontmatter\n")
    (comms.root / "receipts" / "bad.yaml").write_text("not-valid\n")

    report = comms.doctor()

    assert report["ok"] is False
    assert any("invalid message" in item for item in report["errors"])
    assert any("invalid receipt" in item for item in report["errors"])


def test_doctor_reports_missing_directories_without_recreating_them(tmp_path):
    comms = TapComms(tmp_path / ".tap-comms")
    comms.init()
    (comms.root / "inbox").rmdir()

    report = comms.doctor()

    assert report["ok"] is False
    assert "missing directory: inbox" in report["errors"]
    assert not (comms.root / "inbox").exists()


def test_status_is_non_mutating_and_resilient_on_corrupt_store(tmp_path):
    comms = TapComms(tmp_path / ".tap-comms")
    comms.init()
    (comms.root / "inbox" / "bad.md").write_text("not frontmatter\n")
    (comms.root / "receipts" / "bad.yaml").write_text("not-valid\n")
    (comms.root / "handoff").rmdir()

    status = comms.status()

    assert status["ok"] is False
    assert status["messages"] == 0
    assert any("invalid message" in item for item in status["errors"])
    assert any("invalid receipt" in item for item in status["errors"])
    assert "missing directory: handoff" in status["errors"]
    assert not (comms.root / "handoff").exists()


def test_ack_unknown_message_raises_clear_error(tmp_path):
    comms = TapComms(tmp_path / ".tap-comms")
    comms.init()

    with pytest.raises(MessageNotFound, match="missing"):
        comms.ack("missing", agent="agent-b")
