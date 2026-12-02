# Changelog

本文件记录 DSH Voice 每个提交带来的用户可见变化、架构调整、测试和已知边界。

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。项目使用
Git 提交历史作为最终事实来源，版本号在正式发布时补充。

## 维护规则

每次提交都必须同步更新本文件：

1. 日常改动先写入 `[Unreleased]`。
2. 新增功能放 `Added`，行为或配置变化放 `Changed`，修复放 `Fixed`，
   删除或废弃放 `Removed` / `Deprecated`，安全问题放 `Security`。
3. 提交前运行测试和敏感信息扫描，并把关键验证结果写进对应提交说明。
4. 推送后提交哈希可通过 `git log --oneline` 查询。
5. 正式版本发布时，把 `[Unreleased]` 内容移动到带日期和版本号的章节。

提交说明模板：

```text
feat: 一句话说明功能

CHANGELOG:
- Added: ...
- Changed: ...
- Fixed: ...
Tests:
- ...
```

## [Unreleased]

### Added

- 建立 `CHANGELOG.md`，记录每次提交的功能、行为、测试和已知边界。

## [0.2.0] - 2026-12-02

提交：`f665881 feat: add Doubao Seed TTS 2.0 provider`

### Added

- 新增豆包 Seed TTS 2.0 Provider，支持 HTTP 单向流式 NDJSON、base64 PCM
  解码和 24 kHz 音频输出。
- 支持豆包官方音色 ID、`speech_rate` 和自然语言语气提示。
- 新增 `DOUBAO_TTS_ENABLED`、`DOUBAO_API_KEY`、`DOUBAO_RESOURCE_ID`、
  `DOUBAO_VOICE`、`DOUBAO_SPEECH_RATE`、`DOUBAO_EMOTION` 配置。
- 增加豆包 TTS 单元测试、真实播放验证脚本和 MOSS 风格候选音色试听脚本。
- 增加 `docs/doubao-tts.md`，整理官方控制台、API 和音色列表入口。

### Changed

- TTS Provider 可在 DeepSeek 与豆包 Seed TTS 2.0 之间切换。
- `DOUBAO_TTS_ENABLED=true` 且 `DOUBAO_API_KEY` 为空时，自动回退
  DeepSeek TTS，不阻断现有语音链路。
- `DOUBAO_EMOTION=auto` 时不发送固定语气提示，由豆包根据回复文本自动判断情绪。
- 选择豆包 TTS 时，Agent 推理仍使用 DeepSeek，只有语音合成切换到豆包。

### Fixed

- 修复多行 Agent 回复在实时转写窗口只显示第一行的问题，新增完整
  `conversation.log`。
- 修复打断监听线程跨线程使用 Speech Profile SQLite 的异常。
- 修复语音识别后语义整理错误截短完整句的问题，增加残句和前缀截断保护。
- 修复录音最长时长从等待阶段开始计算的问题；现在只在检测到开口后计时。
- 修复 Windows 同时存在立体声和 Hands-Free 端点时输出无声的问题。

### Tests

- Python 单元测试、豆包 Provider 测试、Ruff 和 PowerShell 语法检查通过。
- 使用真实豆包 API Key 播放 24 kHz PCM，验证返回
  `DOUBAO_TTS_PLAYBACK_COMPLETED=True`。

### Known limitations

- `seed-tts-2.0` 普通单向 TTS 没有独立 `pitch_rate` 参数。
- 自定义 MOSS 风格音色需要火山引擎“音色设计”或“声音复刻”资源，并返回
  `S_xxx` speaker_id。
- 当前实际运行音色由 `.env` 决定，不进入 Git。

## [0.1.0] - 2026-12-02

提交：`f3d4e79 feat: build DSH voice agent with memory and self-evolution`

### Added

- 建立基于 DeepSeek Harness 的持久语音 Agent 网关。
- 支持 Windows 蓝牙耳机输入输出、16 kHz PCM、VAD、预录缓冲、全双工 TTS
  打断和语义意图提取。
- 接入 Pipecat Smart Turn v3.2 和本地 ONNX 句尾模型，增加个人停顿画像。
- 增加 DeepSeek ASR/TTS 和 Anthropic-compatible Messages API 客户端。
- 增加 `dsh-agent-brain` 插件：上下文、天级记忆、核心 `MEMORY.md` 三层记忆，
  FTS5 关键词与中文向量混合检索。
- 增加 Markdown 知识库、知识索引、链接图、Deep Dream 和受保护自进化。
- 增加自进化完整备份、`backup_id` 和文件级撤销。
- 增加 `dsh-presence` 插件，将手机家庭网络变化作为个人上下文，而非考勤。
- 增加 `dsh-memory-sync` 插件，空闲后同步知识图谱和 Agent Brain Markdown。
- 云端支持幂等操作、tombstone、命名空间隔离和 Markdown 三方行级合并。
- 增加 FastAPI 云端、SQLite 本地模式、PostgreSQL 生产配置和 Docker 文件。
- 增加真实 DSH Session、插件 Bundle、云端 HTTP 和多设备同步测试。

### Changed

- DSH 源码保持独立，语音能力通过外部 Bundle/Plugin 扩展。
- Agent 启动提前到语音网关启动阶段，使 Presence、记忆同步和自进化持续运行。
- Windows 音频固定优先使用 Hands-Free HFP 端点。

### Security

- `.env`、`config.toml`、数据库、日志、录音、虚拟环境、模型和
  `node_modules` 不进入 Git。
- 提交前执行 API Key、Token、私钥和运行数据扫描。

### Known limitations

- ESP32/HTTP 多设备接入层尚未替代当前 Windows 蓝牙设备层。
- 本地默认单用户身份路由；云端 namespace 已隔离多用户记忆。
- 生产 PostgreSQL、Docker 和真实云服务器仍需单独部署验证。
- 当前 ASR 使用整段 WAV，不是流式增量识别。
