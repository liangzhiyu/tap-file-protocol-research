# tapfile Production Architecture

`tapfile` is a local-first, file-backed collaboration protocol for heterogeneous LLM agents.

## Design goals

1. **Durable message truth:** inbox files are canonical; notification layers are optional.
2. **Crash-safe writes:** every protocol artifact is written through temp-file + fsync + atomic rename.
3. **Concurrent agent safety:** write paths use advisory file locks under `.tap-comms/locks/`.
4. **Auditable state:** receipts, reviews, findings, and handoffs are append-only evidence.
5. **Runtime neutral:** agents only need file access and a CLI or Python API.
6. **Git-native isolation:** production coding agents can use per-agent worktrees.

## Store layout

```text
.tap-comms/
  tapfile.json             # store config and protocol version
  inbox/                   # canonical Markdown messages
  receipts/                # processed evidence by message + agent
  reviews/                 # review artifacts
  findings/                # defect / observation artifacts
  handoff/                 # session transfer artifacts
  state/                   # reserved for receiver cursors and runtime state
  locks/                   # advisory file locks
  tmp/                     # temp files for atomic writes
  worktrees/               # default git worktree location
```

## Message flow

```text
agent-a tapfile send
  -> lock inbox
  -> write tmp file under .tap-comms/tmp
  -> fsync tmp
  -> atomic rename into .tap-comms/inbox
  -> receiver polls or watches inbox
  -> receiver reads canonical Markdown file
  -> receiver writes receipt with tapfile ack
```

Receipts hide a message from that agent's pending inbox, but they do **not** delete or mutate the original message.

## Failure model

| Failure | Expected behavior |
| --- | --- |
| Process crash during write | Only a temp file can be left; canonical inbox file is not partially written |
| Receiver restart | Pending messages remain in `inbox/` until receipt exists |
| Duplicate ack | Idempotent: returns the existing receipt path |
| Runtime notification failure | No message loss; file polling / `watch` still sees the message |
| Bad artifact | `doctor` reports parse/schema errors without stopping at the first issue |

## Commands

- `tapfile init` — initialize the store
- `tapfile send` — write a canonical message
- `tapfile inbox` — list pending messages
- `tapfile watch` — bounded or long-running poll loop
- `tapfile read` — read by message id
- `tapfile ack` — write idempotent receipt
- `tapfile artifact` — write review/finding/handoff
- `tapfile status` — summarize counts and pending state without mutating the store
- `tapfile doctor` — validate store health without repairing corruption
- `tapfile worktree init` — create an isolated git worktree for one agent

## What is production-grade here

This release is production-grade as a **local file protocol core**: durable writes, locking, schema metadata, structured CLI errors, diagnostics, tests, and CI. It is not yet a full replacement for HUA-Labs/tap's runtime-specific bridges.

Next layers can be added without changing the file contract:

1. MCP server exposing the same API.
2. Claude / Codex adapters that call the CLI or Python API.
3. WebSocket or desktop bridges that notify receivers after file write.
4. Receiver cursor state in `.tap-comms/state/`.
5. Remote sync / mounted filesystem validation.
