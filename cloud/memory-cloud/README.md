# DSH Memory Cloud

多用户 namespace、多设备并发共享记忆的云端服务。

## 为什么不是云盘整文件覆盖

两台设备同时上传 `memory.jsonl` 或 `MEMORY.md` 时，后上传的整文件会覆盖先上传
的内容。云盘版本号只能检测冲突，不能替用户合并。

本服务保留两类权威状态：

- Memory MCP 知识图谱实体、观察、关系；
- Agent Brain Markdown 文档。

## 云端组件

生产建议：

- PostgreSQL：命名空间、设备、操作日志、图谱和文档权威状态；
- TLS 反向代理：保护设备 token 和私人记忆；
- 持久化快照目录：可挂到对象存储或备份系统；
- Docker/Compose：当前仓库提供容器配置。

Redis 和消息队列不是同步正确性的必要条件。所有幂等检查、版本分配和合并都在
数据库事务内完成。

## 本地开发

```powershell
cd E:\dsharness\软件\dsh-voice
python -m venv .venv
.\.venv\Scripts\python -m pip install -e .\cloud\memory-cloud

$env:MEMORY_DATABASE_URL = "sqlite:///E:/dsharness/软件/dsh-voice/data/cloud/memory.sqlite"
$env:MEMORY_CLOUD_ADMIN_TOKEN = "local-admin-secret"
$env:MEMORY_SNAPSHOT_DIR = "E:/dsharness/软件/dsh-voice/data/cloud/snapshots"
.\.venv\Scripts\dsh-memory-cloud
```

创建设备：

```powershell
$env:MEMORY_DATABASE_URL = "sqlite:///E:/dsharness/软件/dsh-voice/data/cloud/memory.sqlite"
.\.venv\Scripts\dsh-memory-cloud-admin create-namespace local-user
.\.venv\Scripts\dsh-memory-cloud-admin create-device local-user home-pc
```

设备 token 只显示一次，写入对应设备的 `.env`。

## 图谱 API

`POST /v1/namespaces/{namespace}/sync`

支持：

- `entity_upsert` / `entity_delete`
- `observation_upsert` / `observation_delete`
- `relation_upsert` / `relation_delete`

不同设备并发添加观察会保留双方；重复 `op_id` 幂等；删除使用 tombstone。

`GET /v1/namespaces/{namespace}/snapshot`

返回当前图谱和快照 hash。

## Markdown API

`POST /v1/namespaces/{namespace}/documents/sync`

```json
{
  "base_revision": 12,
  "documents": [
    {
      "op_id": "doc-...",
      "path": "MEMORY.md",
      "base_hash": "...",
      "base_content": "# Memory\n...",
      "content": "# Memory\n...",
      "deleted": false
    }
  ]
}
```

服务端按文件执行三方行级合并，并返回 namespace 中完整活动文档快照：

```json
{
  "revision": 13,
  "documents": [
    {
      "path": "MEMORY.md",
      "content": "...",
      "content_hash": "...",
      "revision": 13
    }
  ],
  "snapshot_hash": "...",
  "accepted_documents": 1,
  "ignored_documents": 0,
  "conflict_documents": 0,
  "rebased": false
}
```

同一段冲突会写标准 `<<<<<<< cloud` / `=======` / `>>>>>>> local` 标记，不丢失
任何一方内容。

## 管理 API

- `POST /v1/admin/namespaces`
- `POST /v1/admin/namespaces/{namespace}/devices`

管理请求需要 `Authorization: Bearer $MEMORY_CLOUD_ADMIN_TOKEN`。设备 token
只能访问绑定的 namespace。

## 并发保证

- `(namespace, op_id)` 唯一，重复上传不会重复应用。
- `(namespace, revision)` 唯一。
- PostgreSQL 使用 namespace 行锁串行化写入事务。
- SQLite 开发模式使用进程内写锁；不要用多个进程共享同一个 SQLite 文件。
- 图谱和 Markdown 共用 namespace revision，便于审计两端变更顺序。
- 每次变更生成不可变快照文件，路径记录在响应中。

## Docker / PostgreSQL

```powershell
cd cloud\memory-cloud
Copy-Item .env.example .env
docker compose up -d --build
```

生产环境必须替换默认管理密钥，并在反向代理上启用 TLS。
