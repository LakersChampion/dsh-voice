# DSH Voice 语音智能体

面向个人外接设备的语音 Agent。设备层目前使用 Windows 蓝牙耳机，Agent 运行时
使用不修改源码的 DeepSeek Harness（DSH）插件组合。

```text
蓝牙耳机麦克风
  -> Pipecat Smart Turn + 个人停顿画像
  -> SenseVoice ASR + 情绪/语种/音频事件 + sherpa-onnx 声纹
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
- SenseVoice 负责普通话、粤语、英语、日语和韩语识别，并输出情绪、语种和
  音频事件标签；DeepSeek ASR 保留为失败回退。
- 同一段 SenseVoice 音频会交给本地 sherpa-onnx 声纹模型，返回 `speaker_id`、
  声纹相似度和临时档案保留期；未知声纹会自动建立临时档案。
- ASR 后继续执行语义提取，删除“嗯、呃、口误、重复思考声”，保留粤语、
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

### 移动设备身份融合

`plugins/dsh-identity-fusion` 独立记录移动设备事件和声纹事件：

- 现有 `dsh-presence` 的手机到家/离家转换会自动写入设备连接/断开事件。
- 支持记录手机、平板、手表和耳机等移动设备。
- 语音服务返回的 `speaker_id` 会切换到独立 DSH Session，并让 Agent Brain 使用
  `data/agent-brain/users/<speaker_id>/`，避免不同声纹共用长期记忆。
- 每天夜间批量计算设备与声纹的共同出现、到达时差、离开时差和跨天模式。
- LLM 只返回 `speaker_id + device_id` 的同一拥有者概率，程序负责平滑和写表。
- 绑定状态为 `candidate`、`probable`、`confirmed` 或 `rejected`。
- 一台移动设备只允许一个手动确认的主人；其他候选保留为概率关系。
- 支持审计、人工确认、拒绝和设备数据删除。

语音网关会把每次识别到的声纹观察自动写入身份融合数据库；插件本身不保存
原始音频或声纹 embedding。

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
- SenseVoice/FunASR 独立环境 `.sensevoice-venv`
- DSH npm 运行时 `.runtime`
- SDK Profile 中的 `dsh-presence`、`dsh-memory-sync`、`dsh-agent-brain`
- 身份融合插件 `dsh-identity-fusion`，记录移动设备事件和声纹事件，夜间用 LLM
  估计设备归属概率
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

默认语音输入使用本机 SenseVoice；模型缓存放在纯英文路径，避免 Windows
SentencePiece 读取中文路径失败：

```dotenv
DSH_SPEECH_INPUT_PROVIDER=sensevoice
DSH_SENSEVOICE_SERVICE_URL=http://127.0.0.1:8766
DSH_SENSEVOICE_MODEL=iic/SenseVoiceSmall
DSH_SENSEVOICE_MODEL_CACHE=E:/dsharness/models
DSH_SENSEVOICE_LANGUAGE=auto
DSH_SENSEVOICE_DEVICE=cpu
DSH_SENSEVOICE_FALLBACK_TO_DEEPSEEK=true
DSH_SENSEVOICE_SPEAKER_ENABLED=true
DSH_SENSEVOICE_SPEAKER_MODEL=E:/dsharness/models/wespeaker_zh_cnceleb_resnet34.onnx
DSH_SENSEVOICE_SPEAKER_DB=data/speakers/profiles.sqlite
DSH_SENSEVOICE_SPEAKER_THRESHOLD=0.6
DSH_SENSEVOICE_SPEAKER_INITIAL_TTL_DAYS=3
```

情绪只作为辅助上下文传给 DSH，例如 `angry`、`sad`、`happy`、`neutral`，
不会被当成事实或安全认证。音频事件包括掌声、笑声、哭声、咳嗽、背景音乐等。
SenseVoice 服务未启动或识别失败时，下一轮自动回退 DeepSeek ASR。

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

### 5. 24 小时后台运行

需要让语音 Agent 在关闭终端后继续运行，并在一轮语音处理失败后自动恢复：

```powershell
.\scripts\start-background.ps1
```

后台模式会启动一个 watchdog。Agent 进程异常退出时，watchdog 会在 5 秒后重新
拉起；单轮 ASR、DSH 或 TTS 失败时，主进程记录错误后继续监听，不会因为一次
临时故障退出。日志位于 `data/logs/`：

- `dsh-voice.log`：结构化运行日志和轮转日志
- `dsh-voice.out.log` / `dsh-voice.err.log`：最近一次子进程输出
- `watchdog.log`：启动、退出和重启记录

停止后台服务：

```powershell
.\scripts\stop-background.ps1
```

安装 Windows 登录后自动启动：

```powershell
.\scripts\install-startup.ps1
```

移除登录自启动：

```powershell
.\scripts\uninstall-startup.ps1
```

常驻电脑使用交流电时，建议关闭自动睡眠。本机已将交流电睡眠超时设为“不睡眠”，
电池模式仍使用系统原来的省电策略。

### 6. 小智 AI (`xiaozhi-esp32`) 全双工硬件网关与网页虚拟终端

网关现已原生完整兼容开源 **[78/xiaozhi-esp32（小智 AI）](https://github.com/78/xiaozhi-esp32)** 全系成品 ESP32-S3 硬件生态（无需刷改固件代码，配网把 OTA 地址指向 `http://<电脑局域网IP>:8780/xiaozhi/ota/` 即可即插即用），同时向下兼容 `POST /v1/utterance`：

```text
小智 ESP32-S3 成品盒子 / 网页虚拟终端 (/xiaozhi/simulator)
  <-> WS /xiaozhi/v1/ (Opus 16kHz 上行 / 24kHz 逐句流式下行 + 毫秒级打断 + BinaryProtocol v1/v2/v3)
  <-> Pipecat Smart Turn 语义断句 + SenseVoice 情绪识别 + sherpa-onnx 声纹多用户隔离
  <-> DSH 持久 Session + Agent Brain 三层记忆 + 21 种 LCD 屏幕表情共情联动
  <-> Reverse-MCP (@dsh-voice/dsh-xiaozhi)：语音反控硬件音量/亮度/RGB 灯/舵机/摄像头拍照视觉
```

无需购买硬件即可直接在浏览器体验虚拟小智 S3-BOX：`http://127.0.0.1:8780/xiaozhi/simulator`。
硬件选购清单、1 分钟零代码接入与完整协议说明见 [小智 AI 与 ESP32 网关指南](docs/esp32-gateway.md)。

### 7. 控制台（Java + Vue）

只读的本地控制台，把网关自己写下的数据、服务健康状态和日志汇到一页。后端是
Spring Boot，前端是 Vue 3 + Tailwind + ECharts，不经过 Python：

```powershell
.\scripts\console.ps1          # 首次会自动构建，然后打开 http://127.0.0.1:8791
.\scripts\console.ps1 -Open    # 顺便打开浏览器
.\scripts\console.ps1 -Build   # 强制重新构建前端与后端
```

界面分五页：

- **概览**：声纹档案数、设备数、断句样本数、自进化轮次；四个服务的存活与延迟；
  每个 SQLite 是否可读；最近事件（同类自动折叠）；最近对话。
- **语音链路**：声纹档案与相似度、移动设备的在线时长与连接次数、近 14 天在外时长
  柱状图、断句静音分布与生效阈值（配置与自学习取较大者）。
- **自进化**：每一轮复盘都带可撤销备份。左侧时间轴按时间列出所有轮次，右侧展开
  这一轮 **具体改了哪几行**（行级 diff、红绿高亮），另有「进化笔记」「梦境」「记忆
  现状」三个视图，可以看到 MEMORY.md、UNFINISHED.md 和待复盘会话。
- **时间线**：声纹、设备连上/离开、到家/离家、对话、断句合成一条可筛选的事件流。
- **日志**：`data/logs/` 下各日志的尾部，自动跟随。

接口（JSON，可直接接手机端或看板）：

```text
GET /api/overview    服务、数据文件、各表计数
GET /api/speakers    声纹档案与观察
GET /api/devices     设备、连接事件、在线时长
GET /api/presence    到家/离家、每日在外时长
GET /api/endpointing 断句样本、分布与生效阈值
GET /api/evolution   自进化轮次、每轮文件变更与行级 diff、笔记、梦境
GET /api/timeline    统一事件流（?kinds=voice,turn_user…）
GET /api/turns       最近对话
GET /api/logs/{name} 日志尾部
```

只读保证：所有 SQLite 连接都用 `mode=ro` 打开，控制台不会写入业务数据库，也不会
改动音频、记忆或配置。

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
- SenseVoice 情绪标签是模型判断，不等同于用户真实心理状态；短句、噪声和
  蓝牙麦克风会降低识别可靠性。
- 云端无法直接观察家庭 Wi-Fi，生产部署需要家里常驻探测节点或路由器命令 Provider。
- 不要把未加认证的 Pipecat 服务或 DSH Preview 端口直接暴露到公网。
- 登录自启动依赖 Windows 登录会话；电脑重启后需要登录一次，之后 watchdog 会
  自动启动并保持。电脑休眠、断网或 API 长时间不可用时，仍然无法保证语音服务
  可被访问。

更多内容见 [架构](docs/architecture.md)、[故障排查](docs/troubleshooting.md)、
[变更日志](CHANGELOG.md)、[Agent Brain](plugins/dsh-agent-brain/README.md) 和
[Memory Sync](plugins/dsh-memory-sync/README.md)。
