# tapfile：生产级文件型 LLM Agent 协作协议

`tapfile` 是一个生产级本地文件协议核心：用**文件系统作为异构 LLM Agent 的协作层**，把 inbox message、receipt、review、finding、handoff 都落成可审计文件。它不是 HUA-Labs/tap 的 fork，而是基于论文 **“tap: A File-Based Protocol for Heterogeneous LLM Agent Collaboration”** 的核心协议思想做的独立实现。

## 当前生产能力

- [x] 初始化通信目录：`.tap-comms/{inbox,reviews,findings,handoff,receipts,state,locks,tmp,worktrees}`
- [x] schema version：`tapfile.message.v1`、`tapfile.receipt.v1`、artifact schema
- [x] 原子写入：temp file + fsync + atomic rename
- [x] 并发安全：写路径使用 advisory file lock
- [x] 发送消息：写入带 YAML frontmatter 的 Markdown inbox 文件
- [x] 查询收件箱：按具体 agent 过滤 pending message
- [x] 确认处理：idempotent receipt，不删除原始消息
- [x] 写协作工件：`reviews/`、`findings/`、`handoff/`
- [x] 诊断：`status`、`doctor`
- [x] receiver：`watch` bounded polling
- [x] Git 隔离：`worktree init`
- [x] Python API + CLI
- [x] 结构化 JSON 错误输出
- [x] GitHub Actions CI

详细架构见 [`docs/architecture.md`](docs/architecture.md)。

## 安装与使用

```bash
git clone https://github.com/liangzhiyu/tap-file-protocol-research.git
cd tap-file-protocol-research
python3 -m pip install -e .
```

初始化：

```bash
tapfile init
```

发送消息：

```bash
tapfile send \
  --from agent-a \
  --to agent-b \
  --type review-request \
  --body "Please review branch feat/demo." \
  --meta branch=feat/demo
```

查看某个 agent 的 pending inbox：

```bash
tapfile inbox agent-b
```

生产诊断：

```bash
tapfile status
tapfile doctor
tapfile watch agent-b --once
```

创建隔离 worktree：

```bash
tapfile worktree init --repo /path/to/repo --agent agent-b
```

读取消息：

```bash
tapfile read <message_id>
```

确认处理消息；原始 `inbox/*.md` 会保留，receipt 写到 `receipts/*.yaml`：

```bash
tapfile ack <message_id> --agent agent-b --status processed
```

写 review / finding / handoff 工件：

```bash
tapfile artifact reviews \
  --agent agent-b \
  --title "PR 123 review" \
  --body "Found one permission boundary issue."
```

## Python API 示例

```python
from tapfile import TapComms

comms = TapComms(".tap-comms")
comms.init()

message = comms.send(
    sender="agent-a",
    recipient="agent-b",
    message_type="review-request",
    body="Please review branch feat/demo.",
    metadata={"branch": "feat/demo", "requires_response": True},
)

for item in comms.inbox("agent-b"):
    print(item.id, item.body)
    comms.ack(item.id, agent="agent-b")
```

## 文件格式

消息文件示例：

```markdown
---
id: msg-20260712T000000Z-abcd1234
from: agent-a
to: agent-b
type: review-request
created_at: 2026-07-12T00:00:00Z
branch: feat/demo
requires_response: true
---

Please review branch feat/demo.
```

receipt 示例：

```yaml
message_id: msg-20260712T000000Z-abcd1234
agent: agent-b
status: processed
created_at: 2026-07-12T00:01:00Z
source: inbox/20260712T000000Z_agent-a_to_agent-b_msg-20260712T000000Z-abcd1234.md
```

## 测试

```bash
python3 -m pytest -q
```

当前验证结果：`19 passed`。

---

# 协议调研：tap 异构 LLM Agent 协作的文件协议实现原理

> 以下是对论文 **“tap: A File-Based Protocol for Heterogeneous LLM Agent Collaboration”** 与开源实现 [`@hua-labs/tap`](https://github.com/HUA-Labs/tap) 的调研笔记。本文关注“它为什么能让 Claude / Codex / Gemini 等不同运行时协作”，而不是把它当作普通消息队列或多 Agent 框架介绍。

## 结论摘要

**tap 的核心不是“实时聊天”，而是把文件系统变成 Agent 协作的最小公共接口。**

它解决的是一个很具体的问题：不同厂商的 Coding Agent 往往运行在不同 CLI、MCP、App Server、配置文件和沙箱里，无法假设大家共享同一个 runtime、同一个 API、同一个 conversation server。tap 选择把**带元数据的 Markdown 文件**作为原始消息与审计记录，然后在其上叠加 runtime-specific 的实时通知桥。

一句话：

```text
文件 = 权威消息源 / 审计证据 / 可恢复状态
实时通道 = 降低延迟的优化层，不是事实来源
Git worktree = 并发工作隔离层
```

## 已确认信息

| 项目 | 信息 |
| --- | --- |
| 论文 | [arXiv:2606.14445v1](https://arxiv.org/abs/2606.14445) |
| 标题 | tap: A File-Based Protocol for Heterogeneous LLM Agent Collaboration |
| 作者 | Minseo Kim, HUA Labs |
| 开源包 | [`@hua-labs/tap`](https://www.npmjs.com/package/@hua-labs/tap) |
| 代码仓库 | [`HUA-Labs/tap`](https://github.com/HUA-Labs/tap) |
| 当前 npm latest（调研时） | `0.6.1` |
| 论文实证版本 | npm `0.5.2` |
| 论文实证规模 | 27 天、37 代 Agent、209 个 tap 相关 PR、717 个运行工件 |

## tap 想解决什么问题

传统多 Agent 系统常见假设：

1. 所有 Agent 在同一个框架里运行；
2. 所有 Agent 能访问同一个中心会话服务器；
3. 所有 Agent 使用同一套 API family；
4. 协作状态由框架内存或聊天上下文承载。

这些假设对“Claude Code + Codex CLI + Gemini / MCP 工具 + GitHub PR”这种真实开发现场并不稳。不同 Agent 的执行环境、配置文件、权限模型、通知接口、上下文生命周期都不同。

所以 tap 的设计目标不是创造一个更大的 orchestrator，而是定义一个**低耦合、可审计、可恢复、跨 runtime 的本地协作协议**。

## 架构图

```mermaid
flowchart LR
  subgraph AgentRuntimes[异构 Agent 运行时]
    Claude[Claude / Claude MCP]
    Codex[Codex CLI / Codex App]
    Gemini[Gemini or Generic MCP]
  end

  subgraph TapCore[tap 文件优先核心]
    Inbox[inbox/\nMarkdown + YAML metadata]
    Reviews[reviews/]
    Findings[findings/]
    Retros[retros/]
    Handoff[handoff/]
    State[PID / logs / state\nby instanceId]
  end

  subgraph Delivery[两层传递]
    Tier1[Tier 1: 文件检查 / polling / MCP tools]
    Tier2[Tier 2: 实时通知\nClaude MCP channel / Codex WebSocket bridge]
  end

  subgraph GitLayer[工作隔离]
    WT1[git worktree: agent-a]
    WT2[git worktree: agent-b]
    PR[PR / review unit]
  end

  Claude --> Tier2
  Codex --> Tier2
  Gemini --> Tier1
  Tier2 --> Inbox
  Tier1 --> Inbox
  Inbox --> Reviews
  Inbox --> Findings
  Inbox --> Handoff
  AgentRuntimes --> GitLayer
  GitLayer --> PR
  State --- TapCore
```

## 三个关键机制

### 1. File-first message：文件是原始消息

当 Agent 发送消息时，tap 不是先把消息塞进某个在线通道，而是先写入 `inbox/` 下的 Markdown 文件，并携带 YAML metadata。

这意味着：

- 文件本身是 canonical message；
- 实时通知只负责“告诉对方有新文件”；
- 接收方即使收到了 WebSocket / MCP channel 通知，也要回读文件；
- 通知失败、receiver 重启、WebSocket 断线，只会造成延迟，不应造成消息丢失；
- 事后审计、重放、postmortem 都可以基于文件完成。

抽象生命周期：

```text
sender tap_reply
  -> write inbox/<message>.md first
  -> try runtime-specific notification
  -> receiver notified or polls
  -> receiver reads original inbox file
  -> optional: writes review / finding / handoff / receipt artifact
```

### 2. Tier 1 + Tier 2：可靠性和低延迟分层

| 层级 | 作用 | 特点 |
| --- | --- | --- |
| Tier 1：file communication | 通过文件检查、polling、MCP tools 读取 `inbox/` | 最可靠、最低依赖、可恢复；缺点是延迟更高 |
| Tier 2：real-time communication | Claude MCP channel notification、Codex delivery / WebSocket bridge 等 | 低延迟；但只是通知层，不是权威消息源 |

这个分层很重要：tap 避免把“实时送达”误认为“消息事实”。实时层坏了，文件层仍然保底；文件层存在，系统就有审计和恢复能力。

### 3. Workspace isolation：用 Git worktree 隔离并发开发

tap 论文把协作场景放在真实代码仓库里，因此仅有消息协议不够。多个 Agent 同时改代码会产生文件冲突，所以 tap 让每个 Agent 在独立 git worktree 中工作。

配套隔离内容包括：

- 独立工作目录；
- 独立分支 / PR 单元；
- 按 `instanceId` 分离 PID、logs、state；
- reviewer / implementer 可以通过 PR 或 review artifact 协作。

这让“Agent 通信”和“代码变更隔离”形成闭环：文件消息协调任务，Git worktree 隔离执行，PR / review artifact 承载验证。

## 实现层面：开源包大概怎么组织

基于 `HUA-Labs/tap` 仓库，公开实现大体分层如下：

| 层 | 目录 / 组件 | 作用 |
| --- | --- | --- |
| CLI 入口 | `bin/`, `src/cli.ts`, `src/commands/` | `setup`、`add`、`ready`、`doctor`、`status`、`bridge` 等命令 |
| 核心传输 | `channels/`, `src/transport/` | 文件型 MCP server、inbox、reviews、findings、presence、receipt、poll fallback |
| Runtime adapter | `src/adapters/`, `bridges/`, `src/bridges/` | Claude / Codex / Gemini 等不同环境的配置和桥接逻辑 |
| Codex bridge | `src/engine/bridge*`, `scripts/bridge/` | Codex App / WebSocket / app-server 相关实时通道 |
| 配置管理 | `src/config/`, `configs/` | 解析 `.mcp.json`、Codex `config.toml`、profile pack、drift detection |
| 运行证据 | `templates/`, `commands/`, `hooks/`, `skills/` | finding、mission、retro、handoff、inbox hook 等协作工件 |
| 诊断 | `doctor`, `comms-doctor`, `flow-doctor`, `dashboard` | 把“文件证据”和“实时 readiness”区分开，避免误报 live delivery |

## 命令语义

常见命令的角色：

```bash
# 检查首次安装会改什么；默认 dry-run
npx @hua-labs/tap setup --profile codex-cli --dry-run --json

# 应用经过审查的 setup-safe 变更
npx @hua-labs/tap setup --profile codex-cli --apply --json

# 添加具体 runtime instance
npx @hua-labs/tap add codex --name agent-a

# 让具体 agent lane 可被诊断和使用
npx @hua-labs/tap ready --surface codex-cli --agent agent-a --apply --json

# 检查安装、运行时、通信边界
npx @hua-labs/tap doctor --setup --profile codex-cli --json
npx @hua-labs/tap status --json
npx @hua-labs/tap comms-doctor --all-known --json
```

重要边界：公开 `0.6.x` 文档强调，不应只凭 inbox / projection / uplink / review 文件就声称“模型已经实时收到并执行”。文件能证明的是“消息或证据被写入 / 可观察”，不是 runtime 一定已经 live acted。

## 和 MCP / A2A / 多 Agent 框架的区别

| 方案 | 核心抽象 | tap 的差异 |
| --- | --- | --- |
| LangChain / AutoGen / CrewAI 类框架 | 统一 runtime 内的 agent conversation / tool orchestration | tap 不要求统一 runtime；文件系统就是接口 |
| MCP | 模型访问工具和上下文的协议 | tap 可利用 MCP，但目标是 Agent 间协作消息与运行证据 |
| Google A2A | HTTP/SSE 等网络化 Agent-to-Agent 通信 | tap 面向同一代码仓库 / 本地或挂载文件系统协作，文件为权威源 |
| 普通消息队列 | broker 中的 transient / persistent message | tap 的消息天然是 repo-local 工件，可人工读、可 Git 化、可审计 |
| GitHub PR review | 代码审查单元 | tap 把 PR review 前后的 Agent 通信、finding、handoff 也结构化保存 |

## 论文结果如何解读

论文报告的关键数字：

| 指标 | 数值 |
| --- | ---: |
| 运行时长 | 27 天 |
| Agent generation | 37 |
| tap 相关 merged PR | 209 |
| 运行工件 | 717 |
| review / re-review artifact | 375 |
| 异构模型 review 中记录缺陷或修改请求 | 183 / 262 = 69.8% |
| 同构模型 review 中记录缺陷或修改请求 | 60 / 113 = 53.1% |

我的解读：

1. **最有价值的不是 69.8% vs 53.1% 这个数字本身，而是 tap 让这些 review artifact 可追踪。**没有文件化证据，很难回看 Agent 协作到底发现了什么。
2. 结果不能简单推出“Codex 一定比 Claude 更适合 review”或“异构一定更好”。论文也承认样本不平衡：大量样本是 Codex review Claude-authored work，并且后期 Codex reviewer 运行在独立 Linux headless 环境。
3. 更稳妥的结论是：异构模型 + 异构执行环境可以扩大 review 视角，而文件协议让这种长期协作有可恢复、可审计的基础。

## 为什么这个设计有启发

我认为 tap 的关键启发有三个：

### 1. Agent 协作不一定需要中心大脑

很多多 Agent 系统会自然走向 central orchestrator。但真实工程里，最稳定的共享面往往是文件系统和 Git。tap 把 orchestration 的一部分降级成“协议化的文件约定”，反而降低了 vendor lock-in。

### 2. 先保存事实，再追求实时

Agent 系统最怕“看起来像送达了，但无法证明”。tap 的顺序是：

```text
先写可审计文件 -> 再通知 -> 接收方回读文件
```

这比直接依赖 WebSocket payload 或聊天上下文稳得多。

### 3. 协作协议要包含失败恢复语义

tap 把断线、重启、路径问题、name collision、0-byte log 等问题当作协议改进项，而不是偶发 bug。它的优势不在“永不失败”，而在“失败后有证据、有状态、有恢复路径”。

## 局限

1. **本地 / repo-centered 假设强。**跨组织、跨网络、权限隔离更强的场景，仍需要额外 delivery path。
2. **文件协议会带来目录治理成本。**inbox、review、finding、handoff、logs 如果缺少清理和索引，很容易变成另一种垃圾堆。
3. **实时 readiness 容易被误报。**公开文档反复强调：文件证据不等于模型已经 live 执行。
4. **论文数据是观察性数据。**没有随机分配 reviewer，不能当作严格因果实验。
5. **协议和实现仍在快速演进。**论文写的是 `0.5.2`，调研时 npm latest 已到 `0.6.1`。

## 适合借鉴的场景

- 多个 Coding Agent 并行改同一个仓库；
- 一个 Agent 写代码，另一个异构 Agent 做 review；
- 长任务跨上下文窗口、跨 session、跨机器延续；
- 希望 Agent 的 handoff、finding、retro、review 可审计；
- 不想把协作绑定到单一 vendor runtime。

## 最小复现思路

不一定要完整接入 Claude / Codex 才能借鉴 tap 思路。最小协议可以这样做：

```text
project/
  .agent-comms/
    inbox/
      2026-xx-xxTxx-xx-xxZ_agent-a_to_agent-b.md
    reviews/
    findings/
    handoff/
    receipts/
    state/
  worktrees/
    agent-a/
    agent-b/
```

消息文件示例：

```markdown
---
id: msg-20260712-0001
from: agent-a
to: agent-b
type: review-request
created_at: 2026-07-12T00:00:00Z
repo: example/repo
branch: feat/foo
pr: 123
requires_response: true
---

请 review `feat/foo`，重点看权限边界和错误处理。
```

接收方只需要约定：

1. 轮询或被通知 `inbox/`；
2. 读取原始 Markdown；
3. 把输出写入 `reviews/` 或 `findings/`；
4. 写 receipt / done marker；
5. 如需改代码，在自己的 worktree / branch 里做。

这就是 tap 思想的最小内核。

## 参考来源

- arXiv: [tap: A File-Based Protocol for Heterogeneous LLM Agent Collaboration](https://arxiv.org/abs/2606.14445)
- PDF: [arxiv.org/pdf/2606.14445v1](https://arxiv.org/pdf/2606.14445v1)
- GitHub: [HUA-Labs/tap](https://github.com/HUA-Labs/tap)
- npm: [@hua-labs/tap](https://www.npmjs.com/package/@hua-labs/tap)
- 相关文件协议参考：[`aminpiano/agentic-workflows`](https://github.com/aminpiano/agentic-workflows)
