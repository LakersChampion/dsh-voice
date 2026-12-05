# @dsh-voice/dsh-identity-fusion

外部 DSH Bundle，用于把移动设备事件和声纹事件关联成可审计的概率关系。

## 设计边界

- 只处理移动设备：手机、平板、手表、耳机等。
- 不保存原始音频，也不保存声纹 embedding。
- 声纹 embedding 和说话人识别由语音侧车服务负责；这个插件只接收 `speaker_id`、`device_id` 和事件元数据。
- LLM 只负责一个判断：某台移动设备和某个声纹是否可能属于同一人，并返回 0 到 1 的概率。
- 程序负责证据统计、时间平滑、阈值、绑定状态和数据库写入。

## 数据表

- `devices`：移动设备稳定 ID、标签、MAC/IP、指纹和最近出现时间。
- `voice_profiles`：声纹档案 ID 和显示名。
- `device_events`：连接、断开、出现事件。
- `voice_events`：声纹观察、会话开始、会话结束事件。
- `speaker_device_bindings`：声纹和设备之间的概率绑定。
- `ownership_assessments`：每次 LLM 判断的完整审计记录。
- `review_runs`：夜间任务执行记录。

当前 `dsh-presence` 的到家/离家转换会自动发送为移动设备
`connected`/`disconnected` 事件。语音网关会把 SenseVoice/sherpa-onnx 识别到
的声纹观察自动写入数据库；工具接口也可以用于其他设备侧车。

## 夜间复盘

所有 Agent 空闲时，插件按配置时间检查一次当天窗口：

1. 找出时间上共同出现的 candidate pairs。
2. 计算共同出现次数、到达时差、离开时差、跨天数和不同会话数。
3. 把聚合特征交给 LLM。
4. LLM 返回同一拥有者概率和证据代码。
5. 程序做概率平滑和状态迁移。

状态：

- `candidate`：观察到候选关系。
- `probable`：连续多个夜晚支持。
- `confirmed`：主人明确确认，一台移动设备只会保留一个 confirmed owner。
- `rejected`：连续反证或主人拒绝。

## 工具

- `identity_status`
- `identity_record_device_event`
- `identity_record_voice_event`
- `identity_bindings`
- `identity_run_review`
- `identity_confirm_binding`
- `identity_reject_binding`
- `identity_delete_device`

## 配置

```dotenv
DSH_IDENTITY_ENABLED=true
DSH_IDENTITY_DB=data/identity/identity.sqlite
DSH_IDENTITY_REVIEW_HOUR=2
DSH_IDENTITY_REVIEW_MINUTE=0
DSH_IDENTITY_WINDOW_DAYS=30
DSH_IDENTITY_COOCCURRENCE_SECONDS=600
DSH_IDENTITY_ARRIVAL_SECONDS=900
DSH_IDENTITY_DEPARTURE_SECONDS=900
DSH_IDENTITY_BIND_THRESHOLD=0.82
DSH_IDENTITY_REJECT_THRESHOLD=0.25
DSH_IDENTITY_SUPPORT_REVIEWS=3
DSH_IDENTITY_REJECT_REVIEWS=2
DSH_IDENTITY_PROBABILITY_SMOOTHING=0.65
DSH_IDENTITY_MAX_PAIRS=40
```

## 第一版限制

- Presence 的 Wi-Fi 事件和当前语音网关的声纹观察已自动转发；其他设备需要
  通过工具接口接入。
- 未实现声纹档案 TTL、访客临时档案和主人/客人状态机；这些属于下一层身份生命周期逻辑。
- `confirmed` 只能由 `identity_confirm_binding` 或后续安全绑定流程创建，LLM 不能直接确认。
