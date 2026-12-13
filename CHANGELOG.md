# DSH Voice 功能与变更记录

这份文档先说明当前项目能做什么，再记录每个提交实际改了什么。最新功能以本文件
顶部为准，具体提交以 Git 历史为准。

## 当前支持的功能

### 1. 语音输入、断句和打断

- Windows 蓝牙耳机（Hands-Free/HFP）输入和播放，支持边说边听。
- Pipecat Smart Turn v3.2 语义断句，固定静音时间作为兜底。
- 个人停顿画像：记录“我还没说完”等纠正样本，用于改善后续断句。
- 播放回复时可以开口打断，新输入会停止当前播放并进入下一轮对话。
- DeepSeek ASR 将整段语音转成文字；转写后会清理“嗯、那个、就是”等口头填充、
  重复词和明显的语音识别口误，尽量提取用户真正想表达的意图。
- 终端同时保留原始转写和整理后的用户输入；完整对话还会写入
  `conversation.log`。
- 回复较长时按段合成和播放，避免一次请求过长。

### 2. 对话 Agent

- 基于 DeepSeek Harness（DSH）的真实持久 Session，不是每次请求重新创建角色。
- 支持 Session 恢复、上下文压缩和 DSH 工具调用；联网能力取决于 DSH Profile
  中启用的工具。
- 语音服务启动时同时启动 Agent Brain、Presence 和 Memory Sync，插件可以持续
  收集上下文，不必等用户显式说“记住”。
- 本地默认使用一个配置用户身份；SessionStore 已按 `user_id` 保存会话映射，
  为后续 ESP32 多设备接入保留接口。
- DSH 源码保持独立，语音、记忆和业务能力通过外部 Bundle/Plugin 扩展。

### 3. 长期记忆

- 三层记忆：
  1. 当前 DSH Session 上下文；
  2. `memory/YYYY-MM-DD.md` 天级重要事件和偏好；
  3. `MEMORY.md` 每次模型请求都注入的核心长期记忆。
- SQLite FTS5 关键词检索加中文本地向量检索，使用加权排名融合。
- 支持主动保存和检索重要事实、偏好、承诺和长期背景。
- `UNFINISHED.md` 保存下一步可执行的未完成事项。
- Deep Dream 按日期整理和蒸馏记忆，支持漏跑日期补跑。
- 记忆、知识页、技能和未完成事项都有完整备份，可用 `backup_id` 撤销。

### 4. 知识库

- Markdown 知识页、`knowledge/index.md`、`knowledge/log.md` 和链接图。
- Agent 可以搜索、读取、写入知识页，并生成知识图谱节点和边。
- 知识库与长期记忆使用同一套本地混合索引。

### 5. 自主复盘和受控自进化

- Agent 在真实对话轮次结束、全部 Agent 空闲后触发复盘。
- 复盘内容包含核心记忆、天级记忆、未完成事项、Presence 证据和近期对话。
- 模型只能返回受限 JSON，可沉淀：
  - 用户偏好和沟通方式；
  - 承诺与待办；
  - 知识页；
  - 个人技能；
  - 需要长期保留的事实。
- 应用变更前自动备份，写入失败会恢复；`self_evolution_undo` 可以撤销一轮进化。
- 这里的“自主进化”是受控地更新记忆、知识、未完成事项和技能，不是自动改写
  DSH 核心代码，也不是未经约束地修改程序本身。

### 6. 个人上下文：家庭 Wi-Fi

- `dsh-presence` 外部插件通过手机的家庭局域网身份记录 `arrived_home` 和
  `left_home` 转换。
- 默认使用 Windows 邻居表探测；手机使用随机 MAC 时可以配置 `ipAddress`，
  也可以使用路由器/DHCP 的 `command` Provider。
- 首次启动只建立基线，不会凭空生成离家记录；短暂掉线不会立即产生事件。
- 记录会作为理解生活节奏的个人上下文交给 Agent，可用于回忆和复盘。
- 它不是考勤、工时、绩效或工作证明，也不会把“离家”直接解释成“去上班”。

### 7. 多设备记忆同步

- `dsh-memory-sync` 等所有 Agent 空闲超过 5 分钟后检查是否需要同步。
- 同步两类数据：
  - `memory.jsonl` 官方 Memory MCP 知识图谱；
  - Agent Brain 的 `MEMORY.md`、天级记忆、知识库和技能 Markdown。
- 图谱使用语义 diff、幂等操作和 tombstone，避免重复实体和误删。
- Markdown 使用基线感知的三方行级合并：
  - 两边修改不同段落时自动合并；
  - 两边修改同一段落时保留双方内容并写入冲突标记；
  - 删除也基于基线，旧设备不能误删新版本。
- 本地写入前检查文件是否在请求期间再次变化，避免覆盖正在进行的自进化。
- 云端支持 namespace、device token、SQLite 开发模式和 PostgreSQL 生产配置。

### 8. 本地运行和验证

- 提供 Agent Brain、Presence、Memory Sync 三个外部 DSH Bundle/Plugin。
- 提供 FastAPI 记忆云服务、Docker 配置和 SQLite/PostgreSQL 数据库配置。
- 提供安装、Doctor、自检、Pipecat 模型预加载、真实 DSH 链路、真实豆包 TTS
  播放和多设备同步验证脚本。
- `.env`、`config.toml`、数据库、日志、录音、虚拟环境和模型文件均已排除在 Git
  提交之外。

### 9. 控制台（Java + Vue）

- `console/backend` 是 Spring Boot 只读服务，`console/frontend` 是 Vue 3 + Tailwind +
  ECharts 单页应用，默认 `http://127.0.0.1:8791`。
- 五个视图：概览、语音链路、自进化、时间线、日志。
- **自进化视图**：按时间轴列出每一轮复盘，展开可看到该轮**具体改了哪几行**
  （行级 diff、红绿高亮），以及进化笔记、梦境日记、MEMORY.md / UNFINISHED.md
  当前内容和待复盘会话。
- 所有 SQLite 连接以 `mode=ro` 打开，控制台不写业务数据库。
- 提供 JSON API，便于接手机端或看板。

## 当前限制

- DeepSeek ASR 回退通道当前是整段 WAV 转写，不是流式增量转写（主通道为本地 SenseVoice + WebSocket 流式 Opus 帧）。
- 豆包 `seed-tts-2.0` 普通单向接口没有独立 `pitch_rate`；音调主要由音色、
  文本和自然语言语气提示决定。
- 自定义豆包音色需要先在火山引擎控制台开通音色设计或声音复刻，并取得
  `S_xxx` speaker ID；项目本身不能绕过控制台授权。
- 小智摄像头拍照识别（`self.camera.take_photo`）需在 `.env` 配置 `DSH_VISION_BASE_URL` / `DSH_VISION_MODEL` 多模态模型地址后启用云端/本地视觉问答。

## 提交记录

下面只写每个提交对用户和系统实际产生了什么变化。

### 2026-12-13 - 深度融合小智 AI (`78/xiaozhi-esp32`) 全双工硬件生态

- **官方协议零代码直连**：网关新增 `/xiaozhi/ota/`、`/xiaozhi/ota/activate`、`WS /xiaozhi/v1/` 和 `/xiaozhi/vision/explain`，支持市面上 70+ 款小智 ESP32-S3 成品硬件只改一个 OTA 地址即插即用，同时完整保留 `/v1/utterance` 兼容接口。
- **原生 `libopus` + 全协议帧支持**：新增 `xiaozhi_codec.py`，支持 Opus 16kHz 上行 / 24kHz 逐句流式下行、BinaryProtocol v1/v2/v3 网络字节序解封包、PCM16 协商、实时 `abort` 打断，以及 `auto`/`realtime` 模式下的服务端 VAD + Pipecat Smart Turn v3.2 语义断句。
- **21 种屏幕表情共情联动**：新增 `xiaozhi_emotions.py`，融合 SenseVoice 识别到的用户语音情绪/笑声/叹气与助手回复语义，实时驱动小智 LCD 屏幕 21 种动态表情。
- **Reverse-MCP 硬件反控与 `@dsh-voice/dsh-xiaozhi` 插件**：网关自适应支持小智新版 `2026-07-28` 与旧版 `2024-11-05` 设备端 MCP 协议；新增隔离安全的 DSH 插件，提供 `xiaozhi_devices`、`xiaozhi_call_tool`、`xiaozhi_take_photo`、`xiaozhi_notify`、`xiaozhi_approve_device` 五个原生硬件工具。
- **声纹路由与身份融合打通**：小智终端语音统一经过 `sherpa-onnx` 声纹识别（主人共享三层长期记忆，访客隔离独立会话），设备连接/断开/OTA 遥测自动写入 `identity.sqlite` 并在 Java+Vue 控制台展示。
- **免硬件网页虚拟小智终端**：网关内置 `GET /xiaozhi/simulator`，在浏览器完整模拟带 21 种表情、RGB 氛围灯环、音量/亮度 MCP 控制和摄像头拍照的虚拟 ESP32-S3-BOX。

### 2026-12-05 - 控制台改用 Java + Vue

- 新增 `console/`：Spring Boot 3 后端 + Vue 3 / Vite / Tailwind / ECharts 前端。
  启动入口 `.\scripts\console.ps1`，默认 `http://127.0.0.1:8791`。
- 新增「自进化」视图：每轮备份的变化以行级 diff 呈现，配进化笔记、梦境日记、
  记忆现状和待复盘会话，能直接看出这一轮跑了什么、改了什么。
- 概览页同类事件自动折叠，服务探测并发执行；数据源仍全部只读（`mode=ro`）。
- 移除上一版 Python 监控（`services/monitor.py`、`scripts/monitor.ps1` 等）。
- 修复：断句 P50 概率显示为 0（浮点被截成整数）；生效阈值改为展示
  「配置与自学习取较大者」，不再只显示库里的旧值。

### 2026-12-05 - SenseVoice 语音输入

- 语音输入默认改用本地 SenseVoiceSmall，支持普通话、粤语、英语、日语和韩语。
- ASR 结果增加情绪、语种和音频事件，作为结构化上下文传给 DSH。
- SenseVoice 服务失败时自动回退 DeepSeek ASR。
- 新增独立 `.sensevoice-venv`、本地模型缓存和 `8766` 健康检查服务。
- 解决 Windows 中文路径下 SentencePiece 加载模型失败的问题。

### 2026-12-05 - 移动设备身份融合插件

- 新增 `dsh-identity-fusion` 外部 DSH 插件。
- 记录移动设备连接、断开、出现事件和声纹观察事件。
- 支持夜间 LLM 批量评估 `speaker_id + device_id` 同一拥有者概率。
- 支持概率平滑、候选/可能/确认/拒绝绑定状态和审计记录。
- 支持手动确认移动设备唯一主人、拒绝绑定和设备数据删除。
- 自动接收现有 Presence 插件的手机到家/离家事件。
- SenseVoice 服务新增 sherpa-onnx 声纹识别、临时声纹档案和自适应保留期。
- 语音网关自动把声纹观察写入身份融合数据库。
- 每个 `speaker_id` 使用独立的 DSH runtime、Session 和 Agent Brain 目录。

### 2026-12-05 - Linux 和 ESP32 接入

- 新增 ESP32 HTTP 语音网关 `/v1/utterance`，支持 WAV 输入和 PCM16 语音返回。
- 新增 Linux 原生安装、启动脚本和 Linux 配置模板。
- 新增 ESP32 协议文档和设备认证 token。
- 在 Ubuntu 24.04 WSL 完成 PostgreSQL、memory-cloud、SenseVoice、四个本地 DSH
  profile bundle 和真实 DSH 会话的端到端验证。
- 修复 Linux 下 `node_dir/bin` PATH、venv Python 软链接解析和 profile 插件
  安装问题。
- 家庭 namespace 的 device token 现在可以访问自己的声纹子 namespace，避免
  `local-user:spk-...` 同步返回 401。
- 增加 Windows 登录自启动、WSL 端口代理和 TCP 8780 防火墙规则，ESP32 可通过
  Windows 局域网地址访问语音网关。

### 2026-12-03 - 后台稳定性修复

- 修复单轮 DSH 返回空回复时整个语音进程退出的问题；现在记录错误后继续监听。
- ASR、DSH、TTS 等单轮服务错误不再直接终止常驻进程。
- DSH 运行时异常后自动丢弃失效实例，下一轮对话从持久化 Session 恢复。
- 新增后台 watchdog：语音进程异常退出后 5 秒自动拉起。
- 新增后台启动和停止脚本，支持关闭终端后继续待机。
- 新增 Windows 登录自启动任务，并关闭交流电模式下的自动睡眠。

### 2026-12-02 - `617250d`

`docs: add project changelog`

- 新增项目变更日志。
- README 增加变更日志入口。

### 2026-12-02 - `f665881`

`feat: add Doubao Seed TTS 2.0 provider`

- 接入豆包 Seed TTS 2.0，并保留 DeepSeek TTS 作为回退。
- 支持豆包官方音色、语速和自然语言语气。
- 支持 `S_xxx` 自定义音色以及 `seed-icl-2.0` 资源。
- 增加真实播放验证和候选音色试听脚本。
- 修复多行回复截断、打断线程 SQLite 异常、录音计时和 Hands-Free 输出问题。
- 增加残句和前缀截断保护。

### 2026-12-02 - `f3d4e79`

`feat: build DSH voice agent with memory and self-evolution`

- 完成首版可运行 DSH 语音 Agent。
- 接入 DeepSeek ASR/TTS、持久 DSH Session 和 Pipecat Smart Turn。
- 完成三层记忆、知识库、Deep Dream、自进化和备份撤销。
- 完成 Presence 家庭网络上下文和多设备记忆同步。
- 完成真实 DSH、插件、音频和云端同步测试。

## 后续记录方式

每次提交直接在本节顶部写清楚：

- 用户现在多了什么能力；
- 行为或配置发生了什么变化；
- 修复了哪个实际问题；
- 做了哪些真实验证；
- 还有哪些限制没有解决。

不再用 `Added / Changed / Fixed` 作为主要阅读结构。
