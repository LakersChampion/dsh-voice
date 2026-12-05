# ESP32 语音网关

ESP32 不直接访问 DSH 源码，也不依赖 Windows 蓝牙音频。它通过 Wi-Fi 调用 Linux
上的 HTTP 网关。

## 当前协议

```text
ESP32 麦克风
  -> 16 kHz mono PCM16 WAV
  -> POST /v1/utterance
  -> Authorization: Bearer <DSH_ESP32_TOKEN>
  -> X-Device-Id: esp32-living-room
  -> Linux 执行 SenseVoice + speaker ID + DSH + TTS
  -> JSON 返回文字和 24 kHz PCM16 base64
  -> ESP32 解码 PCM 后写入 I2S 扬声器
```

请求：

```http
POST /v1/utterance HTTP/1.1
Host: 192.168.1.50:8780
Authorization: Bearer change-this-device-token
X-Device-Id: esp32-living-room
Content-Type: audio/wav

<WAV bytes>
```

响应：

```json
{
  "device_id": "esp32-living-room",
  "transcript": "打开客厅灯",
  "response": "好的，已经打开。",
  "audio_format": "pcm_s16le",
  "audio_sample_rate": 24000,
  "audio_channels": 1,
  "audio_pcm_b64": "....",
  "speaker_id": "spk-xxxxxxxx",
  "speech": {
    "language": "zh",
    "emotion": "neutral",
    "speaker_id": "spk-xxxxxxxx"
  }
}
```

ESP32 需要：

1. 连接 Wi-Fi。
2. 录音为 16 kHz、单声道、16-bit PCM WAV。
3. 将 WAV POST 到 `/v1/utterance`。
4. 解码响应中的 base64 PCM。
5. 以 24 kHz mono PCM16 输出到 I2S 扬声器。

## Linux 安装

在 Linux 项目目录执行：

```bash
bash scripts/setup-linux.sh
```

安装脚本会准备：

- Python 3 虚拟环境
- Node 24.22.3
- DSH npm runtime
- SenseVoice/FunASR 环境
- sherpa-onnx 声纹模型
- Linux 配置模板

然后编辑 `.env`：

```dotenv
DEEPSEEK_API_KEY=...
DOUBAO_API_KEY=...          # 可选，使用豆包 TTS 时填写
DSH_ESP32_TOKEN=生成一个长随机字符串
```

启动：

```bash
bash scripts/run-esp32-gateway.sh
```

默认监听 `0.0.0.0:8780`，实际设备建议只开放局域网端口，或者通过 Caddy/Nginx
提供 HTTPS 后再暴露到公网。

## ESP32 固件

当前仓库提供的是设备无关的服务端协议，不绑定具体麦克风、功放和引脚。拿到实际
开发板后需要确认：

- ESP32-S3 / ESP32-WROOM / 其他型号
- 麦克风型号（INMP441、ES7210 等）
- 扬声器功放型号（MAX98357A、ES8311 等）
- I2S 引脚
- 是否需要本地唤醒词

服务端已经兼容这些协议；固件按具体硬件生成。第一版是“一次说一句话，一次返回
语音”的 HTTP 模式，不包含 ESP32 端的实时 WebSocket 打断；ESP32 固件稳定后可以
升级为全双工 WebSocket。
