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


def test_cli_status_and_doctor_report_store_health(tmp_path):
    run_cli(tmp_path, "init")
    run_cli(tmp_path, "send", "--from", "agent-a", "--to", "agent-b", "--type", "note", "--body", "hello")

    status = run_cli(tmp_path, "status")
    doctor = run_cli(tmp_path, "doctor")

    assert status.returncode == 0
    assert json.loads(status.stdout)["messages"] == 1
    assert doctor.returncode == 0
    assert json.loads(doctor.stdout)["ok"] is True


def test_cli_read_unknown_message_returns_structured_error(tmp_path):
    run_cli(tmp_path, "init")

    result = run_cli(tmp_path, "read", "missing")

    assert result.returncode == 2
    payload = json.loads(result.stderr)
    assert payload["ok"] is False
    assert payload["code"] == "MESSAGE_NOT_FOUND"


def test_cli_watch_once_outputs_pending_messages(tmp_path):
    run_cli(tmp_path, "init")
    run_cli(tmp_path, "send", "--from", "agent-a", "--to", "agent-b", "--type", "note", "--body", "hello")

    result = run_cli(tmp_path, "watch", "agent-b", "--once")

    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["agent"] == "agent-b"
    assert len(payload["messages"]) == 1


def test_cli_worktree_init_runs_git_worktree(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True, text=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("demo\n")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True, text=True)

    result = run_cli(tmp_path, "worktree", "init", "--repo", str(repo), "--agent", "agent-b")

    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert Path(payload["path"]).is_dir()
