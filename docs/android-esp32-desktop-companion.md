# 零成本桌面伴侣：ESP32-S3 + 闲置安卓手机

> 目标：不买任何新硬件，用你已有的 **ESP32-S3（COM3）** + **闲置安卓手机**，组成一台桌面 AI 伴侣。
> 分工：**手机 = 脸 + 耳 + 嘴 + 眼**（屏幕表情 / 麦克风 / 喇叭 / 摄像头）；**ESP32-S3 = 实体机关 + 空间雷达**（物理按键 / RGB 状态灯）。

---

## 一、已完成并验证（ESP32-S3 侧）

| 项目 | 状态 | 证据 |
|---|---|---|
| 芯片探测 | ✅ | `ESP32-S3 (QFN56) rev v0.2`，8MB PSRAM，16MB flash，MAC `cc:68:c7:af:ed:4c` |
| 原固件整片备份 | ✅ | `data/backups/esp32s3-com3/coastwave-full-4mb-backup.bin`（4194304 字节） |
| 伴侣固件编译 | ✅ | 329KB / 15% flash，23KB RAM |
| 伴侣固件烧录 | ✅ | 哈希校验通过 |
| 串口自检 | ✅ | `hello` / `pong` / `led` / `rgb` 双向往返 |
| 网关注册 | ✅ | 设备 `esp32s3-cc68c7afed4c` 已入库（approved） |
| LED 远程控制 | ✅ | `POST /led` → 串口 → GPIO48 |

### 固件能力（`hardware/esp32s3-companion/esp32s3-companion.ino`）

- **NDJSON over UART0 @ 115200**（CH340 → COM3）
- **BOOT 按键（GPIO0）**：单击 / 双击 / 长按（800ms），带去抖与多击判定
- **RGB 灯（GPIO48，`rgbLedWrite`，无需外部库）**：
  `idle` 青色呼吸、`thinking` 紫、`speaking` 绿脉冲、`listening` 蓝脉冲、
  `alert` 红蓝闪、`muted` 暗红、`locked` 暗白、`custom` 任意 RGB
- **命令**：`{"type":"led","state":...}` / `{"type":"led","rgb":"#RRGGBB"}` /
  `{"type":"brightness","value":0..255}` / `{"type":"lock","on":true}` /
  `{"type":"ping"}`

### 桥接服务（`services/esp32s3_bridge.py`，127.0.0.1:8781）

- 自动打开 COM3，解析 NDJSON
- 启动/心跳时自动发 EN 复位脉冲采集 `hello`（自愈）
- 自动解析网关地址（WSL IP 兜底，绕开损坏的 8780 portproxy 自环）
- 设备注册 + 10s 心跳，保证控制台里 `last_seen` 持续刷新
- 按键映射：单击=唤醒反馈、双击=拍照请求、长按=**锁定 Windows 屏幕**
- HTTP 控制面：
  - `GET  /health`
  - `GET  /events` 最近按键事件
  - `POST /led` `{"state":"thinking"}` 或 `{"rgb":"#A020F0"}`
  - `POST /lock`

---

## 二、手机侧（需你点一下授权）

当前手机 `SKSVB20515016184` 在 ADB 里是 `offline`：USB 已枚举、WINUSB 驱动正常，
但**手机端没有接受「允许 USB 调试」**，所以 adbd 没有授权。

请在手机上完成这 3 步（只做一次）：

1. **解锁手机**，下拉通知栏，把 USB 连接方式从「仅充电」改为 **「传输文件 / MTP」**。
2. 设置 → 关于手机 → 连点「版本号」7 次（已开过可跳过）→
   设置 → 系统 → **开发者选项** → 打开 **「USB 调试」**。
3. 插拔一次数据线，屏幕上会弹 **「是否允许 USB 调试？」** →
   勾选「始终允许」→ 点 **允许**。
   （如果没弹窗：开发者选项 → **「撤销 USB 调试授权」** → 拔插数据线再试）

授权成功后执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\connect-android.ps1
```

脚本会：
1. 确认设备为 `device` 状态；
2. 确保网关中继（`127.0.0.1:8782` → WSL 网关）已启动；
3. 执行 `adb reverse tcp:8782 tcp:8782`；
4. 在手机上直接打开 `http://localhost:8782/xiaozhi/companion?token=<TOKEN>`。

> **为什么用 `localhost`**：浏览器只在**安全上下文**（HTTPS 或 `localhost`）下允许
> 麦克风和摄像头。`adb reverse` + `localhost` 让它零证书即可全功能工作。

### 手机端页面能力（`/xiaozhi/companion`）

- 全屏深色大表情（21 种 Xiaozhi 情绪）+ 逐句字幕
- 按住「说话」上行 PCM16 16kHz；下行 24kHz PCM 实时播放
- 相机一键拍照 → `/xiaozhi/vision/explain` 多模态问答
- 通过 Reverse-MCP 暴露：`self.device.vibrate`、`self.camera.take_photo`、
  `self.get_device_status`
- 屏幕常亮（Wake Lock）、电量显示

---

## 三、备份与回滚

原厂 `ESP32-CoastWave` 固件已整片备份：

```powershell
$esptool = "C:\Users\大帅比\AppData\Local\Arduino15\packages\esp32\tools\esptool_py\5.3.1\esptool.exe"
& $esptool --port COM3 --baud 921600 write-flash 0x0 "data\backups\esp32s3-com3\coastwave-full-4mb-backup.bin"
```

> 回滚前先停掉桥接服务（它占着 COM3）：
> `Get-Process python | Where-Object { $_.Path -like "*dsh-voice*" } | Stop-Process -Force`

---

## 四、编译/烧录备忘（中文路径坑）

- `arduino-cli` 必须用**真实**数据目录：`C:\Users\大帅比\AppData\Local\Arduino15`
  （`C:\Users\lbh\...` 是指向它的 junction，arduino-cli 拒绝跟随符号链接）。
- GNU `ld` 无法写中文路径，需要用 `subst` 映射成 ASCII 盘符：

```powershell
subst X: "C:\Users\大帅比\AppData\Local\Arduino15"
$env:ARDUINO_DIRECTORIES_DATA = 'X:\'
$cli = '.\.tools\arduino-cli\arduino-cli.exe'
$fqbn = 'esp32:esp32:esp32s3:FlashSize=16M,PSRAM=opi,PartitionScheme=fatflash'
$build = "$env:LOCALAPPDATA\Temp\esp32s3-build"
& $cli compile -b $fqbn --build-path $build .\hardware\esp32s3-companion
& $cli upload  -p COM3 -b $fqbn --input-dir $build .\hardware\esp32s3-companion
```

- sketch 主文件名必须与目录名一致（`esp32s3-companion.ino`）。
- 通用 `esp32s3` 板型没有 `default_16MB`，16MB 方案用 `fatflash`。
