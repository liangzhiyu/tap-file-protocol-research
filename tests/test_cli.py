import json
import os
import subprocess
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def run_cli(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(PROJECT_ROOT / "src")
    return subprocess.run(
        [sys.executable, "-m", "tapfile.cli", *args],
        cwd=cwd,
        text=True,
        capture_output=True,
        check=False,
        env=env,
    )


def test_cli_init_and_send_and_inbox_json(tmp_path):
    init = run_cli(tmp_path, "init")
    assert init.returncode == 0
    assert (tmp_path / ".tap-comms" / "inbox").is_dir()

    sent = run_cli(tmp_path, "send", "--from", "agent-a", "--to", "agent-b", "--type", "note", "--body", "hello")
    assert sent.returncode == 0
    sent_payload = json.loads(sent.stdout)
    assert sent_payload["to"] == "agent-b"
    assert sent_payload["path"].endswith(".md")

    inbox = run_cli(tmp_path, "inbox", "agent-b")
    assert inbox.returncode == 0
    inbox_payload = json.loads(inbox.stdout)
    assert len(inbox_payload) == 1
    assert inbox_payload[0]["body"] == "hello"


def test_cli_ack_hides_message_from_pending_inbox(tmp_path):
    run_cli(tmp_path, "init")
    sent = run_cli(tmp_path, "send", "--from", "agent-a", "--to", "agent-b", "--type", "note", "--body", "hello")
    message_id = json.loads(sent.stdout)["id"]

    ack = run_cli(tmp_path, "ack", message_id, "--agent", "agent-b")
    assert ack.returncode == 0
    assert json.loads(ack.stdout)["status"] == "processed"

    inbox = run_cli(tmp_path, "inbox", "agent-b")
    assert json.loads(inbox.stdout) == []


def test_cli_artifact_writes_review_file(tmp_path):
    run_cli(tmp_path, "init")

    result = run_cli(tmp_path, "artifact", "reviews", "--agent", "agent-b", "--title", "PR 1 review", "--body", "Looks good")

    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["kind"] == "reviews"
    path = tmp_path / payload["path"]
    assert path.exists()
    assert "Looks good" in path.read_text()
