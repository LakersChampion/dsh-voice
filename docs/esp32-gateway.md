# 小智 AI (`xiaozhi-esp32`) 全双工硬件网关与零代码接入指南

`dsh-voice` 网关现已**原生完整兼容开源项目 [78/xiaozhi-esp32（小智 AI）](https://github.com/78/xiaozhi-esp32) v1 / v2.5+ 全系固件协议**，同时向下保留原有的 `POST /v1/utterance` HTTP WAV 接口。

你**不需要写一行 C++ / ESP-IDF 嵌入式代码**，也不需要自己焊电路或调引脚：市面上 **70+ 款现成的小智 AI ESP32-S3 成品桌面盒子/开发板/桌面机器人**（淘宝 ¥35–¥99），通电连 Wi-Fi 填一个地址就能直接连进你的 `dsh-voice` 大脑——享受 **SenseVoice 情绪感知 + `sherpa-onnx` 声纹多用户隔离 + DSH 三层长期记忆与自进化 + 21 种屏幕动态表情 + 反向 MCP 硬件控制 + 摄像头拍照多模态视觉**。

甚至**不用买硬件**，现在直接浏览器打开内置虚拟终端就能立刻体验全链路：

```text
http://127.0.0.1:8780/xiaozhi/simulator
```

---

## 一、小智 AI × DSH Voice 融合架构

```text
小智 ESP32-S3 成品硬件 / 网页虚拟终端 / py-xiaozhi
  ├─ 1. OTA 自动发现 (/xiaozhi/ota/)       -> 自动下发 WebSocket 地址、Token 与可选 6 位配对码
  ├─ 2. 全双工音频流 (WS /xiaozhi/v1/)     -> Opus 16kHz 上行 / 24kHz 下行（兼容 BinaryProtocol v1/v2/v3 及 PCM16）
  │     ├─ Pipecat Smart Turn v3.2 语义断句 + 个人停顿画像（支持 auto / realtime 免提连续对话 & manual 按键说话）
  │     ├─ SenseVoice 多语种识别 + 声学情绪/笑声/叹气检测 + sherpa-onnx 本地声纹识别 (speaker_id)
  │     ├─ DSH 持久 Session（主人共享三层长期记忆 MEMORY.md；访客自动按声纹隔离独立会话）
  │     ├─ 21 种 LCD 屏幕表情共情联动（thinking / laughing / delicious / loving / cool / sleepy ...）
  │     └─ 逐句流式 TTS 字幕 + Opus 音频帧下发 + 唤醒词/按键毫秒级打断 (abort)
  ├─ 3. Reverse-MCP 硬件反向控制 (type:"mcp") -> 双版本自适应 (2026-07-28 + 2024-11-05 自动回退)
  │     └─ @dsh-voice/dsh-xiaozhi 插件暴露给 DSH Agent：语音直接调硬件音量、屏幕亮度/主题、RGB 灯光、GPIO/舵机/IoT
  ├─ 4. 摄像头多模态视觉 (/xiaozhi/vision/explain) -> 支持 self.camera.take_photo 拍照上传识别
  └─ 5. 身份融合联动 (identity.sqlite)     -> 设备上下线、MAC/IP/RSSI 与声纹共现自动写入 Identity Fusion 与 Java+Vue 控制台
```

---

## 二、傻瓜式零代码硬件选购与 1 分钟接入

### 1. 买什么硬件？（无需任何开发经验）

在淘宝/京东直接搜 **「小智 AI ESP32」**，以下成品全部即买即用（出厂已刷好 `xiaozhi-esp32` 固件）：

- **性价比首选（¥45–¥79）**：虾哥小智盒子 / 立创实战派 ESP32-S3（带彩屏动态表情 + 麦克风 + 喇叭 + 硬件唤醒词「你好小智」）
- **带摄像头视觉款（¥79–¥129）**：ESP32-S3-CAM 小智视觉版 / M5Stack CoreS3 / ESP32-S3-BOX-3（可对它说「看看我手里拿的是什么」）
- **桌面宠物/机器人款**：微雪圆屏小智、小智双足/轮式桌面机器人（自带舵机动作 MCP 工具，DSH 可直接语音控制它跳舞/前进）

### 2. 怎么连上你的电脑？（只改 1 个地址）

1. 查看你电脑的局域网 IP（例如 `192.168.1.100`），网关已在 `8780` 端口运行。
2. 给小智盒子通电，手机连接小智发出的配网热点（通常叫 `Xiaozhi-xxxx`），自动弹出配网页面。
3. 输入家里 Wi-Fi 密码，在 **OTA 地址 / 服务器地址** 一栏填入：
   ```text
   http://<你的电脑局域网IP>:8780/xiaozhi/ota/
   ```
   （例如 `http://192.168.1.100:8780/xiaozhi/ota/`）
4. 保存重启！小智开机访问 OTA 接口后，网关会自动把 `ws://<你的电脑局域网IP>:8780/xiaozhi/v1/` 和认证 Token 下发写入小智闪存，直接上线对话！

> **可选 6 位验证码安全配对模式**：默认 `DSH_XIAOZHI_PAIRING_MODE=auto`（局域网即插即用）。如果暴露到公网，可在 `.env` 设为 `DSH_XIAOZHI_PAIRING_MODE=code`，新设备屏幕会播报 6 位配对码，你只需在网页端点批准，或直接对耳机说「帮我批准小智配对码 123456，名字叫客厅小智」即可完成绑定。

---

## 三、没买硬件也能立刻玩：内置网页虚拟小智终端

启动网关后直接在浏览器打开：

```text
http://127.0.0.1:8780/xiaozhi/simulator
```

内置了一台完整运行真实 `/xiaozhi/ota/` + `/xiaozhi/v1/` + `Reverse-MCP` 协议的虚拟 **ESP32-S3-BOX**：

- 实时渲染小智 **21 种动态表情** 与卡拉 OK 逐句字幕；
- 支持 **按住说话**、**免提自动断句**、**文字模拟语音提问** 与 **实时打断**；
- 内置 6 个真实反向 MCP 虚拟硬件工具（音量、屏幕亮度、深浅主题、RGB 氛围灯环、电脑摄像头拍照视觉），你可以直接对它说：
  - *「把你的氛围灯调成赛博朋克紫色，音量调到 60」*
  - *「屏幕调暗一点」*
  - *「拍张照看看我面前有什么」*

---

## 四、DSH Agent 原生硬件工具（`@dsh-voice/dsh-xiaozhi`）

无需开放 `bash` / `pwsh` 权限，语音 Agent（无论是通过电脑蓝牙耳机还是任意房间的小智盒子对话）原生拥有 5 个工具：

| 工具名 | 作用 |
|---|---|
| `xiaozhi_devices` | 查看在线/历史小智硬件终端、房间名、待批准配对码、以及每台设备上报的硬件 MCP 工具 |
| `xiaozhi_call_tool` | 调用指定小智设备上的任意硬件 MCP 工具（音量、亮度、RGB 灯、舵机、HomeAssistant 等） |
| `xiaozhi_take_photo` | 触发小智 ESP32-S3 摄像头拍照（`self.camera.take_photo`）并执行多模态画面问答 |
| `xiaozhi_notify` | 向指定房间的小智主动推送 21 种表情、屏幕弹窗提醒与 TTS 语音播报 |
| `xiaozhi_approve_device` | 语音批准 6 位配对码并设置房间名称 |

---

## 五、服务端完整接口清单（默认端口 `8780`）

| 协议 / 路径 | 用途 |
|---|---|
| `GET /health` | 网关健康检查、Opus 编解码器状态、在线小智设备数 |
| `GET / POST /xiaozhi/ota/` | 小智官方 OTA 引导配置发现接口（自动下发 WebSocket URL、Token、服务器时间与配对码） |
| `POST /xiaozhi/ota/activate` | 小智 6 位配对码轮询激活接口（`202` 等待批准 / `200` 激活成功） |
| `WS /xiaozhi/v1/` | 小智全双工语音与控制通道（Opus 16k/24k & PCM16、BinaryProtocol v1/v2/v3、Reverse-MCP `2026-07-28` & `2024-11-05`） |
| `POST /xiaozhi/vision/explain` | 小智摄像头 `multipart/form-data` 拍照多模态分析接口 |
| `GET /xiaozhi/simulator` | 免硬件网页版虚拟小智 S3-BOX 终端与设备配对中心 |
| `GET /v1/xiaozhi/status` | 网关运行状态摘要 |
| `GET /v1/xiaozhi/devices` | 设备列表、在线状态与缓存的硬件 MCP 工具目录 |
| `POST /v1/xiaozhi/approve` | 批准 6 位配对码或 MAC 并命名房间 |
| `POST /v1/xiaozhi/devices/{id}/mcp/call` | 远程调用小智硬件端 MCP 工具 |
| `POST /v1/xiaozhi/devices/{id}/notify` | 主动推送表情、屏幕通知与 TTS 播报 |
| `POST /v1/utterance` | 向下兼容的精简 HTTP WAV 单轮语音接口 |

---

## 六、可选配置项（`.env`）

```dotenv
# 设备鉴权 Token（OTA 接口会自动下发给受信任的小智设备）
DSH_ESP32_TOKEN=生成一个长随机字符串
DSH_ESP32_HOST=0.0.0.0
DSH_ESP32_PORT=8780

# 配对模式：auto（局域网即插即用）或 code（屏幕播报 6 位验证码批准后接入）
DSH_XIAOZHI_PAIRING_MODE=auto

# 可选：反代或公网域名覆盖（留空则根据设备请求的 Host 自动推导）
DSH_XIAOZHI_PUBLIC_WS_URL=
DSH_XIAOZHI_PUBLIC_HTTP_URL=

# 可选：为带摄像头的小智配置任意 OpenAI 兼容多模态视觉模型（Qwen-VL / Doubao-Vision / GPT-4o / Ollama VLM）
DSH_VISION_BASE_URL=
DSH_VISION_API_KEY=
DSH_VISION_MODEL=
```

Linux / WSL 部署步骤保持不变（`setup-linux.sh` 会自动安装 `libopus0` 原生编解码库与 `@dsh-voice/dsh-xiaozhi` 插件）：

```bash
bash scripts/setup-linux.sh
bash scripts/run-linux-stack.sh
```
