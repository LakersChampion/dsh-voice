# @dsh-voice/dsh-xiaozhi

DeepSeek Harness (DSH) 硬件桥接插件，把所有接入网关的 **小智 AI (`78/xiaozhi-esp32`)** 硬件终端能力暴露为隔离安全的 Agent 原生工具（无需开放 shell 或文件系统权限）：

- `xiaozhi_devices`：查询在线与历史小智硬件终端、房间标签、待批准的 6 位配对码、以及设备端通过 Reverse-MCP 上报的硬件工具列表。
- `xiaozhi_call_tool`：调用任意小智硬件端 MCP 工具（如 `self.audio_speaker.set_volume` 调音量、`self.screen.set_brightness` 调屏幕亮度、`self.light.set_rgb` 控灯、自定义 GPIO/舵机/HomeAssistant 工具等）。
- `xiaozhi_take_photo`：触发带摄像头的小智 ESP32-S3 拍照（`self.camera.take_photo`）并通过多模态接口解释画面内容。
- `xiaozhi_notify`：向指定房间的小智屏幕主动推送 21 种动态表情、弹窗通知和 TTS 语音播报。
- `xiaozhi_approve_device`：通过语音直接批准小智屏幕上的 6 位配对验证码并命名房间。
