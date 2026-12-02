# @dsh-voice/dsh-presence

DeepSeek Harness 外部插件：通过手机局域网身份记录家庭在场信息，为 Agent 提供
个人生活上下文。

插件不修改 DSH 源码。它注册：

- `home_presence_status`：当前在家/离家状态、今天首次离家、最近回家和当前离家区间。
- `home_presence_history`：最近 1 到 90 个本地自然日的离家区间和累计时长。
- `home_presence_refresh`：立即探测手机状态。
- 动态 `personal-context:phone-home` 请求上下文：让 Agent 了解当前生活状态。

## 语义

- 手机第一次确认连接到家庭 Wi-Fi：在家，结束当前离家区间。
- 手机连续消失超过 `absenceGraceSeconds`：确认离家，开始离家区间。
- 短暂掉线不产生事件。
- 首次启动只建立基线，不凭空生成离家记录。
- 探测失败不会当成离线。

## Provider

### `windows-neighbor`

默认值。通过 Windows `Get-NetNeighbor` 查询 MAC 或 IP，必要时 ping 已知 IP 后
重新查询。

要求：

- DSH 运行在家庭局域网内的 Windows 机器上。
- 使用 `macAddress` 时，手机需要对该 Wi-Fi 使用稳定 MAC。
- 手机使用随机/私有 MAC 时改用 `ipAddress`，不需要关闭隐私地址。
- IP 模式要求路由器在手机重连后尽量保持同一地址；若地址经常变化，应使用
  路由器 DHCP 设备名作为 `command` Provider。

需要注意：手机休眠时邻居表可能显示 `Stale`。默认不把 `Stale` 当成在线，
以避免离家后长时间不结束区间；如果实际环境过于保守，可设置
`staleCountsAsPresent: true`。

### `command`

适合路由器、OpenWrt、DHCP 日志或自定义探测脚本。

配置示例：

```yaml
provider: command
command:
  - C:/tools/router-probe.exe
  - 192.168.1.10
```

命令必须输出以下任意一种：

```text
present
absent
true
false
1
0
```

或 JSON：

```json
{"present": true, "ip": "192.168.1.10"}
```

非零退出码表示探测失败，不会记成离线。

## DSH 配置

推荐直接通过 Bundle 安装：

```powershell
$env:DSH_HOME = "E:\dsharness\软件\dsh-voice\data\dsh-home"
E:\dsharness\软件\dsh-voice\.runtime\node_modules\.bin\dsh.cmd `
  plugin --profile sdk add "file:E:\dsharness\软件\dsh-voice\plugins\dsh-presence"
```

也可以手动挂载同一份 patch：

```yaml
- insert:
    - id: dsh-presence
      name: '@dsh-voice/dsh-presence'
      config:
        macAddress: AA:BB:CC:DD:EE:FF
        # 或使用 ipAddress: 192.168.1.10
        databasePath: E:/dsharness/软件/dsh-voice/data/presence/presence.sqlite
        provider: windows-neighbor
        pollIntervalSeconds: 15
        absenceGraceSeconds: 180
        staleCountsAsPresent: false
        timeZone: Asia/Shanghai
```

## 数据

SQLite 保存：

- 每次确认的 `arrived_home` / `left_home` 转换。
- 自动生成的工作区间。
- 最近探测状态、最后在线时间和探测错误。

数据库默认位于 `$DSH_HOME/presence/presence.sqlite`。

## 云端部署

云服务器不能直接看到家庭 Wi-Fi。云端模式下需要：

1. 在家庭内保留一个常驻探测节点；或
2. 使用 `command` Provider 查询路由器/DHCP；然后
3. 把状态同步给云端插件实例。
