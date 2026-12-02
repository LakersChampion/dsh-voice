# @dsh-voice/dsh-memory-sync

DSH 外部 Bundle：所有 Agent 空闲超过 5 分钟后，安全同步两类共享记忆：

1. 官方 Memory MCP 的 `memory.jsonl` 知识图谱。
2. Agent Brain 的 Markdown 文件。

## 触发条件

- 监听 `agent/status`、`agent/created`、`session/event` 更新活动时间。
- 任一 Agent 正在 `running` 时绝不改动本地记忆文件。
- 默认空闲 300 秒后开始；网络失败不会把文件内容当成零更新。
- 启动 DSH 前可执行一次 preflight，使新设备在第一次模型请求前拿到云端快照。

## 图谱同步

本地 `memory.jsonl` 与上次同步基线做语义 diff：

- 新增/删除实体；
- 新增/删除观察；
- 新增/删除关系；
- 排序、空格和格式变化不产生操作；
- 少于 `minObservationChars` 的观察默认忽略。

每个操作有确定性 `op_id`。云端事务内去重，删除使用 tombstone，多个设备同时
添加不同内容不会互相覆盖。

## Agent Brain 文档同步

`DSH_AGENT_BRAIN_DIR` 下的 Markdown 会按文件同步：

- `MEMORY.md`
- `UNFINISHED.md`
- `memory/**/*.md`
- `knowledge/**/*.md`
- `skills/**/*.md`

插件在本地 SQLite 保存每个文件上一次的云端基线。同步请求发送：

```json
{
  "path": "MEMORY.md",
  "base_hash": "...",
  "base_content": "...",
  "content": "...",
  "deleted": false
}
```

云端执行三方行级合并：

- 只有一边变化：直接采用变化；
- 两边修改不同段落：合并；
- 两边修改同一段落：保留双方内容并写冲突标记；
- 删除同样基于基线，旧设备不能误删新版本。

同步返回完整活动文档快照。插件检查文件在请求期间没有再次变化后才原子写回，
避免覆盖正在进行的自进化或多设备新编辑。

## Agent 工具

- `memory_sync_status`：图谱和 Agent Brain 的本地/云端 hash、revision、
  pending 文档数、空闲时间、冲突状态和最后错误。
- `memory_sync_now`：Agent 运行时返回 `deferred`；空闲时立即同步。

## 配置

```dotenv
DSH_MEMORY_FILE_PATH=data/memory.jsonl
DSH_AGENT_BRAIN_DIR=data/agent-brain
DSH_MEMORY_CLOUD_URL=https://memory.example.com
DSH_MEMORY_CLOUD_TOKEN=设备token
DSH_MEMORY_CLOUD_NAMESPACE=local-user
DSH_MEMORY_SYNC_DEVICE_ID=home-pc
DSH_MEMORY_SYNC_STATE_DB=data/memory-sync/state.sqlite
DSH_MEMORY_SYNC_IDLE_MINUTES=5
DSH_MEMORY_SYNC_POLL_SECONDS=30
DSH_MEMORY_SYNC_TIMEOUT_SECONDS=20
DSH_MEMORY_SYNC_MIN_OBSERVATION_CHARS=4
```

`DSH_AGENT_BRAIN_DIR` 为空时只同步图谱。云端配置缺失时整个 Bundle 保持禁用。

## 启动前同步

```powershell
node plugins\dsh-memory-sync\bin\sync.js --once --apply
```

`--apply` 允许把云端合并结果写回本地；不带该参数时，发现云端与本地不一致会
报错而不是静默假装同步完成。
