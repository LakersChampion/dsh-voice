# 架构

## 总链路

```text
AudioRecorder
  -> PipecatTurnDetector
       -> /turn: Smart Turn v3.2
       -> speech/profile.sqlite: 个人停顿画像
  -> SenseVoiceSpeechClient.transcribe
       -> emotion / language / audio events
       -> failure: DeepSeek ASR fallback
  -> TranscriptRefiner
  -> DshAgentBridge
       -> Python DSH SDK
       -> sdk Profile
       -> speaker_id -> 独立 user harness + 持久 Session
  -> DSH Agent Loop
       -> Agent Brain
       -> Presence
       -> Memory Sync
       -> 官方 DSH 工具
  -> DeepSeek TTS
  -> AudioPlayer
```

设备层只负责音频、ASR/TTS、身份路由和失败恢复。对话状态、模型循环、工具执行、
上下文压缩和插件协作都由 DSH 持有。

## 身份路由和身份融合

```text
SenseVoice ASR + sherpa-onnx speaker embedding
  -> speaker_id / speaker_similarity
  -> DshAgentBridge 选择独立 user harness
  -> Agent Brain: data/agent-brain/users/<speaker_id>/
  -> DSH SessionStore: 每个 speaker_id 一个持久 Session

Presence Wi-Fi transition
  -> dsh-presence 发送 connected/disconnected
  -> dsh-identity-fusion 写入 device_events

Voice observation
  -> IdentityVoiceEventStore 写入 voice_events
  -> 夜间 LLM 评估 speaker_id + device_id 同一拥有者概率
  -> 确定性状态机更新 speaker_device_bindings
```

身份融合插件只保存 profile ID、设备事件、概率和审计数据，不保存原始音频；
声纹 embedding 保存在本地 speaker-profile SQLite 中。

## 插件边界

DSH 源码仓库保持干净。本地 Bundle 通过 Profile 的
`dsh.profile.bundles` 和各自 `cordis.patch.yml` 挂载：

- `@dsh-voice/dsh-presence`
- `@dsh-voice/dsh-memory-sync`
- `@dsh-voice/dsh-agent-brain`
- `@dsh-voice/dsh-identity-fusion`

`DshAgentBridge` 在启动 DSH 前把插件配置写入子进程环境变量：

- `DSH_PRESENCE_*`
- `DSH_AGENT_BRAIN_*`
- `DSH_MEMORY_CLOUD_*`
- `DEEPSEEK_CHAT_BASE_URL`
- `DEEPSEEK_MODEL`

## Agent Brain

Agent Brain 有三层存储：

1. 当前 DSH Session 上下文。
2. `memory/YYYY-MM-DD.md` 天级事件和偏好。
3. `MEMORY.md` 每次会话都注入的核心长期记忆。

`index.sqlite` 保存 Markdown 分块、FTS5 索引和向量。中文向量由本地 Pipecat
sidecar 的 FastEmbed 模型生成，不把私人记忆发给第三方 embedding API。

自进化流程：

```text
session/event(turn/end)
  -> 累计轮次
  -> Agent 全部空闲且达到阈值
  -> 读取 Session 真实事件
  -> DeepSeek 返回受限 JSON
  -> 完整备份
  -> 更新核心/天级记忆、未完成事项、知识页、个人技能
  -> 重建混合索引
  -> 记录 backup_id
```

LLM 输出经过数组长度、文本长度、知识路径和技能名约束。失败时使用备份回滚。

Deep Dream 在目标时点之后按日期补跑。它和自进化复盘在同一串行扫描中执行，并
使用相同的备份与撤销机制。

## 个人上下文

Presence 插件只记录手机是否在家庭局域网，以及回家/离家转换。它不做考勤推断。
Agent Brain 会在自进化提示中提供最近转换记录，作为理解生活节奏的证据。

## 多设备同步

同步必须同时满足：

- DSH 中存在活跃 Agent；
- 所有 Agent 状态都不是 `running`；
- 整个 Agent Brain 已空闲超过配置阈值，默认 5 分钟。

图谱同步：

```text
memory.jsonl
  -> 语义 diff
  -> entity/observation/relation 操作
  -> op_id 幂等事务
  -> 云端图快照
  -> 本地原子写回
```

Markdown 同步：

```text
Agent Brain .md files
  -> 与上次同步基线比较
  -> 上传 path/base/content
  -> 云端三方行级合并
  -> 返回完整共享文档快照
  -> 空闲时原子写回
```

不同段落的并发修改会合并；同一段落冲突时保留 cloud/local 双方内容并产生标准
冲突标记。删除也必须基于已知基线，避免旧设备复活或误删新内容。

## 用户隔离

本地语音进程默认身份仍是配置中的主人；检测到其他 `speaker_id` 时，DSH Bridge
会创建独立的 DSH runtime、Session 和 Agent Brain 目录。云端 namespace 已支持
多用户隔离：

- 每个 device token 只能访问绑定 namespace；
- 所有 revision、op_id、文档路径和快照都在 namespace 内；
- 本地 SessionStore 已按 `user_id` 保存持久 Session 映射。

未来 ESP32 接入层可以把设备认证后的 `user_id/device_id` 传给同一个
`DshAgentBridge`，而不用改变 Agent Brain 或云端数据结构。
