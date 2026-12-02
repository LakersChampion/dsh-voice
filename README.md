# DSH Voice 语音智能体

面向个人外接设备的语音 Agent。设备层目前使用 Windows 蓝牙耳机，Agent 运行时
使用不修改源码的 DeepSeek Harness（DSH）插件组合。

```text
蓝牙耳机麦克风
  -> Pipecat Smart Turn + 个人停顿画像
  -> DeepSeek ASR + 语义提取
  -> 持久 DSH Session
  -> Agent Brain 插件
       三层记忆 / Markdown 知识库 / 受保护自进化
  -> DeepSeek TTS
  -> 蓝牙耳机扬声器
```

## 当前能力

### 语音链路

- 自动发现已连接的 `aigo T60` 输入和输出端点。
- Windows 同时存在立体声和 Hands-Free 端点时，录音与播放固定使用
  Hands-Free HFP 端点。
- 使用 Pipecat `Smart Turn v3.2` 判断一句话是否真的说完。
- 固定静音时间只作为 fallback；连续停顿会结合用户历史自我调整。
- 用户下一句说“等一下、还没说完、我是说”时，会提高该用户的句尾阈值和等待时间。
- 播放回答时持续监听，可随时开口打断并立即停止 TTS。
- DeepSeek ASR 后执行语义提取，删除“嗯、呃、口误、重复思考声”，保留粤语、
  否定、数字、日期和不确定语气。
- DeepSeek TTS 流式播放，支持 `stella` 和 `tide`。
- 可选豆包 `seed-tts-2.0`：官方 2.0 音色、语速和自然语言语气控制。

### Agent Brain

`plugins/dsh-agent-brain` 是独立 DSH Bundle，不修改 DSH 源码：

- 三层长期记忆：当前上下文、`memory/YYYY-MM-DD.md` 天级记忆、`MEMORY.md`
  核心记忆。
- SQLite FTS5 关键词检索，配合 `BAAI/bge-small-zh-v1.5` 中文向量检索。
- Markdown 知识库、自动索引和 `knowledge_graph` 链接图。
- Deep Dream：按本地日期把天级记忆蒸馏到核心记忆和梦境日记。
- 受保护自进化：定期复盘真实 Session，只沉淀可复用技能、偏好、承诺、
  未完成事项和知识页。
- 每次自进化先完整备份；`self_evolution_undo` 可恢复，包括删除本轮新建文件。
- 手机回家/离家记录仅作为个人生活上下文和复盘证据，不解释为考勤、工时或工作证明。

常用 Agent 工具：

```text
agent_brain_status
memory_search
memory_get
memory_remember
knowledge_search
knowledge_get
knowledge_write
knowledge_graph
self_evolution_run
self_evolution_undo
memory_deep_dream
home_presence_status
home_presence_history
home_presence_refresh
memory_sync_status
memory_sync_now
```

### 多设备记忆

所有 Agent 空闲超过 5 分钟后，`dsh-memory-sync` 同步两类数据：

1. 官方 Memory MCP 知识图谱：实体、观察、关系增量操作。
2. Agent Brain Markdown：`MEMORY.md`、天级记忆、知识库、技能和进化记录。

云端不是整文件覆盖：

- 图谱按 `op_id` 幂等合并，删除使用 tombstone。
- Markdown 使用基于同步基线的三方行级合并。
- 两台设备修改不同段落时自动合并。
- 同一段发生冲突时保留双方内容并写入标准冲突标记。
- 数据库事务和外键按 namespace 隔离不同用户。

生产环境建议 PostgreSQL；SQLite 仅用于本地开发和单进程验证。

## 快速开始

### 1. 安装

```powershell
cd E:\dsharness\软件\dsh-voice
.\scripts\setup.ps1
```

安装脚本会建立：

- Python 主环境 `.venv`
- Pipecat/FastEmbed 独立环境 `.pipecat-venv`
- DSH npm 运行时 `.runtime`
- SDK Profile 中的 `dsh-presence`、`dsh-memory-sync`、`dsh-agent-brain`
- Smart Turn 和中文向量模型缓存

### 2. 配置

在 `.env` 中填写：

```dotenv
DEEPSEEK_API_KEY=sk-...
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_CHAT_BASE_URL=https://api.deepseek.com/anthropic
DEEPSEEK_MODEL=deepseek-flash
DSH_AGENT_BRAIN_DIR=data/agent-brain
```

豆包 TTS 配置和官方文档见 [豆包 TTS 配置](docs/doubao-tts.md)。

手机使用随机 Wi-Fi MAC 时，不关闭隐私功能，填写相对稳定的局域网 IP：

```dotenv
DSH_PHONE_MAC=
DSH_PHONE_IP=192.168.1.10
```

### 3. 验证

```powershell
.\scripts\run.ps1 doctor --audio
.\scripts\self-test.ps1
```

单独验证 Pipecat：

```powershell
.\.venv\Scripts\python scripts\verify-pipecat.py config.toml
```

### 4. 运行

```powershell
.\scripts\run.ps1 once
.\scripts\run.ps1 run
```

不使用麦克风、直接处理 WAV：

```powershell
.\scripts\run.ps1 once --wav .\sample.wav
```

## 云端

本地启动：

```powershell
$env:MEMORY_DATABASE_URL = "sqlite:///E:/dsharness/软件/dsh-voice/data/cloud/memory.sqlite"
$env:MEMORY_CLOUD_ADMIN_TOKEN = "local-admin-secret"
$env:MEMORY_SNAPSHOT_DIR = "E:/dsharness/软件/dsh-voice/data/cloud/snapshots"
.\.venv\Scripts\dsh-memory-cloud
```

创建用户 namespace 和设备 token：

```powershell
$env:MEMORY_DATABASE_URL = "sqlite:///E:/dsharness/软件/dsh-voice/data/cloud/memory.sqlite"
.\.venv\Scripts\dsh-memory-cloud-admin create-namespace local-user
.\.venv\Scripts\dsh-memory-cloud-admin create-device local-user home-pc
```

设备端 `.env`：

```dotenv
DSH_MEMORY_CLOUD_URL=http://127.0.0.1:8090
DSH_MEMORY_CLOUD_TOKEN=设备token
DSH_MEMORY_CLOUD_NAMESPACE=local-user
DSH_MEMORY_SYNC_DEVICE_ID=home-pc
DSH_MEMORY_SYNC_IDLE_MINUTES=5
```

## 数据布局

```text
data/
  agent-brain/
    MEMORY.md
    UNFINISHED.md
    memory/
    knowledge/
    skills/
    backups/
    index.sqlite
    evolution-state.sqlite
  dsh-home/              DSH Profile、Session、插件
  memory.jsonl           官方 Memory MCP 图谱
  memory-sync/state.sqlite
  presence/presence.sqlite
  speech/profile.sqlite
  sessions.json
  logs/
```

## 当前边界

- 当前本地网关使用一个 `user_id + device_id`，ESP32/HTTP 多设备接入层尚未替代
  蓝牙设备层。
- 云端 namespace 已支持多用户隔离；本地把同一用户路由到固定持久 DSH Session。
- Windows HFP 麦克风通常是 8 kHz，播放会按设备能力重采样。
- 云端无法直接观察家庭 Wi-Fi，生产部署需要家里常驻探测节点或路由器命令 Provider。
- 不要把未加认证的 Pipecat 服务或 DSH Preview 端口直接暴露到公网。

更多内容见 [架构](docs/architecture.md)、[故障排查](docs/troubleshooting.md)、
[变更日志](CHANGELOG.md)、[Agent Brain](plugins/dsh-agent-brain/README.md) 和
[Memory Sync](plugins/dsh-memory-sync/README.md)。
