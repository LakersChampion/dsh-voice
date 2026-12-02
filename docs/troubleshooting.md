# Troubleshooting

## 耳机显示已配对，但录音报错

Windows 的“已配对”不等于“已连接”。先开机并连接耳机：

```powershell
Get-PnpDevice -Class AudioEndpoint -PresentOnly |
  Where-Object FriendlyName -like '*aigo*'
```

有输出通常表示 HFP 音频端点已激活。也可以运行：

```powershell
.\scripts\run.ps1 doctor --audio
```

如果提示 `remembered but disconnected`，这不是代码错误，而是耳机没有连上。

## WDM-KS 报 Blocking API not supported

本项目已改为回调式音频流。如果仍然看到旧错误，确认使用的是当前代码并重新
安装 editable 包：

```powershell
.\.venv\Scripts\python -m pip install --no-build-isolation -e ".[test]"
```

## DSH 被 Node 22 启动

`.env` 和 `config.toml` 都必须设置 `DSH_NODE_DIR`。网关会把该目录放到子进程
`PATH` 最前面，DSH 应报告 `0.2.3-alpha.3`。

```powershell
.\scripts\self-test.ps1
```

## DeepSeek ASR/TTS 返回 401

检查 `.env` 中的 `DEEPSEEK_API_KEY`。密钥只存在于服务器进程，不能下发给设备。

## DSH 对话返回 HTTP 404

DSH 的 `deepseek-official` 适配器使用 Anthropic Messages 协议。确认两个根地址
没有混用：

```dotenv
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_CHAT_BASE_URL=https://api.deepseek.com/anthropic
```

前者供 ASR/TTS 使用；后者由 DSH 追加 `/v1/messages`。

## 没有麦克风时如何测试

使用任意 16-bit 单声道 WAV：

```powershell
.\scripts\run.ps1 once --wav .\sample.wav
```

该路径仍会调用真实 DeepSeek ASR、真实 DSH Session 和 DeepSeek TTS。

## TTS 速度或音色

DeepSeek 当前只提供 `stella` 和 `tide`，不支持语速控制。修改 `.env`：

```dotenv
DSH_VOICE_VOICE=tide
```

## 回答时无法开口打断

默认已启用全双工打断。相关参数在 `config.toml`：

```toml
[audio]
barge_in_enabled = true
barge_in_threshold = 0.035
barge_in_speech_ms = 180
barge_in_grace_ms = 200
```

- 说话后仍不断播：略微降低 `barge_in_threshold`。
- 耳机播放时频繁误打断：提高 `barge_in_threshold`，或提高
  `barge_in_speech_ms`。
- 回答刚开始的爆破音容易误触发：提高 `barge_in_grace_ms`。

检测到打断后会立即清空尚未播放的音频，并继续录完用户正在说的那句话。

## 语音输入整理不符合预期

默认会先用本地规则清理明显填充词，再调用 `deepseek-flash` 提取实际请求。
配置位于 `config.toml`：

```toml
[transcript]
cleanup_enabled = true
semantic_refinement = true
min_refine_chars = 4
max_tokens = 512
request_timeout_seconds = 20
```

语义模型不可用时会自动退回到本地清理，不会阻断对话。若希望完全保留 ASR
原文，可将 `semantic_refinement = false` 和 `cleanup_enabled = false`。

## 回家/离家状态出现误判

先确认手机身份：

```powershell
.\scripts\run.ps1 presence-discover
```

现代手机默认启用随机 Wi-Fi MAC。使用 MAC 模式时，必须在手机当前的 Wi-Fi
设置里选择“固定”地址；如果不想关闭隐私地址，则改用：

```dotenv
DSH_PHONE_MAC=
DSH_PHONE_IP=192.168.1.10
```

IP 模式不关心 MAC 是否随机，但要求路由器稳定分配同一个局域网 IP。

Windows 邻居表依赖局域网内流量。手机深度休眠时可能短暂进入 `Stale`。
如果实际环境经常出现误判，建议把 Provider 切换成路由器/DHCP 查询命令。
配置方法见 [插件文档](../plugins/dsh-presence/README.md)。

## Pipecat 句尾服务没有启动

先单独验证：

```powershell
.\.venv\Scripts\python scripts\verify-pipecat.py config.toml
```

成功输出应包含：

```text
turn_model=pipecat-smart-turn-v3.2
embedding_model=BAAI/bge-small-zh-v1.5
embedding_dimensions=512
```

首次安装需要下载模型，可手动预热：

```powershell
.\.pipecat-venv\Scripts\python scripts\preload-pipecat-models.py
```

如果端口被旧进程占用：

```powershell
Get-NetTCPConnection -LocalPort 8765
```

关闭确认为 `pipecat_service.py` 的旧进程后再运行语音程序。

## 思考停顿仍会被过早截断

Pipecat 判断之外还有个人停顿画像：

```toml
[turn_detection]
complete_threshold = 0.55
max_wait_ms = 3500
personalization_enabled = true
```

被截断后紧接着说“等一下、还没说完、我是说”等纠错句，画像会提高阈值和最长等待。
也可以临时提高 `complete_threshold`。固定静音 `silence_ms` 现在只作为服务不可用
时的 fallback。

## Agent Brain 工具没有出现

```powershell
.\scripts\run.ps1 doctor
```

确认输出有：

```text
Agent brain:  ...\node_modules\@dsh-voice\dsh-agent-brain
Memory dir:   ...\data\agent-brain
```

再检查 Profile Dump：

```powershell
$env:DSH_HOME = "$PWD\data\dsh-home"
$env:DSH_AGENT_BRAIN_DIR = "$PWD\data\agent-brain"
.\.runtime\node_modules\.bin\dsh.cmd --profile sdk --dump-config |
  Select-String dsh-agent-brain
```

Agent Brain 首次启动会自动创建数据目录和 SQLite 父目录。如果向量服务在启动时还
没就绪，文件会先用关键词索引；服务恢复后，下次索引会自动补向量。

## Deep Dream 或自进化没有执行

- 自进化要求 Agent 空闲、达到最小轮次和空闲分钟数。
- Deep Dream 会按日期补跑，不要求进程恰好在 `23:55` 运行。
- 查看 `data/logs/dsh-voice.log` 中的 `dsh-agent-brain` 警告。
- 手动触发后可用返回的 `backup_id` 调用 `self_evolution_undo`。

## 多设备 Markdown 出现冲突标记

这表示两台设备修改了同一段落，服务端选择保留双方内容而不是静默覆盖。让 Agent
读取冲突文件并合并，删除 `<<<<<<<`、`=======`、`>>>>>>>` 标记后，下一次空闲同步
会把解决结果上传。

## 云端看不到家里的手机

云服务器不在家庭局域网内，这是网络拓扑限制。需要：

- 在家里运行一个常驻探测节点；或
- 让插件通过 `command` 查询路由器、OpenWrt 或 DHCP 日志。

## 多设备记忆没有同步

查看 Agent 工具结果或执行：

```powershell
.\scripts\run.ps1 once
```

然后询问 Agent：

```text
查看 memory_sync_status
```

如果 `enabled=false`，检查：

- `DSH_MEMORY_CLOUD_URL`
- `DSH_MEMORY_CLOUD_TOKEN`
- `DSH_MEMORY_CLOUD_NAMESPACE`
- `DSH_MEMORY_FILE_PATH`

云端生产环境应使用 PostgreSQL，不要用多个进程共享同一个 SQLite 文件。
