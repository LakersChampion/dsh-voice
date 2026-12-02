# DSH Voice Agent

A local-first voice agent for a personal external device. The current device edge
is a Windows Bluetooth headset; the agent runtime is DeepSeek Harness (DSH) with
external bundles, so the DSH source tree stays unchanged.

```text
Bluetooth microphone
  -> Pipecat Smart Turn + personal pause profile
  -> DeepSeek ASR + intent cleanup
  -> durable DSH Session
  -> Agent Brain plugin
       tiered memory / Markdown knowledge / guarded self-evolution
  -> DeepSeek TTS
  -> Bluetooth speaker
```

## Included

- Callback-based Windows Bluetooth audio and full-duplex barge-in.
- Pipecat Smart Turn v3.2 semantic endpointing with fixed-silence fallback.
- Per-user endpoint learning from corrections such as "wait, I have not finished".
- Chinese intent extraction after ASR.
- Real DSH SDK Sessions with persistence, resume, compaction, tools and web access.
- Three-tier memory: context, daily Markdown, and core `MEMORY.md`.
- SQLite FTS5 plus Chinese hybrid vector retrieval.
- Markdown knowledge base and link graph.
- Deep Dream memory distillation with date catch-up, backup and undo.
- Guarded self-evolution of memory, open loops, knowledge pages and personal skills.
- Phone home/away presence as personal context, never as attendance or work proof.
- Conflict-safe graph and Markdown synchronization across devices.
- FastAPI cloud service with SQLite development mode and PostgreSQL production mode.

## Setup

```powershell
cd E:\dsharness\软件\dsh-voice
.\scripts\setup.ps1
```

Set `DEEPSEEK_API_KEY` in `.env`, then run:

```powershell
.\scripts\run.ps1 doctor --audio
.\scripts\self-test.ps1
.\scripts\run.ps1 run
```

Install a cloud deployment under `cloud/memory-cloud`. Device memory sync runs
only after all agents have been idle for five minutes. Graph updates use idempotent
operations and tombstones; Agent Brain Markdown uses baseline-aware three-way
line merging and preserves explicit conflict markers.

## Data

```text
data/
  agent-brain/       MEMORY.md, daily memory, knowledge, skills, backups
  dsh-home/          profiles, bundles, durable sessions
  memory.jsonl       official Memory MCP graph
  memory-sync/       local sync cursor and document baselines
  presence/          phone home-network transitions
  speech/            per-user endpointing profile
  sessions.json      user/device to DSH Session mapping
```

See [Chinese README](README.zh.md), [architecture](docs/architecture.md), and
[troubleshooting](docs/troubleshooting.md). Every commit is summarized in
[CHANGELOG.md](CHANGELOG.md).
