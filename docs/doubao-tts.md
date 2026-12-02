# 豆包 Seed TTS 2.0

## 官方地址

- [语音合成大模型 2.0](https://www.volcengine.com/docs/6561/2860506)
- [单向流式语音合成 HTTP](https://www.volcengine.com/docs/6561/2528925)
- [双向流式语音合成 WebSocket](https://www.volcengine.com/docs/6561/2532486)
- [2.0 音色列表](https://www.volcengine.com/docs/6561/1257544)
- [火山引擎语音控制台](https://console.volcengine.com/speech/app)

## 填在哪里

编辑项目根目录：

```text
E:\dsharness\软件\dsh-voice\.env
```

新版控制台使用 API Key：

```dotenv
DOUBAO_TTS_ENABLED=true
DOUBAO_API_KEY=你的API_Key
DOUBAO_RESOURCE_ID=seed-tts-2.0
DOUBAO_VOICE=zh_female_vv_uranus_bigtts
DOUBAO_SPEECH_RATE=0
DOUBAO_EMOTION=auto
DOUBAO_REQUEST_TIMEOUT_SECONDS=60
```

Key 为空或 `DOUBAO_TTS_ENABLED=false` 时，系统继续使用 DeepSeek TTS。

## 音色

常用自然对话音色：

```text
zh_female_vv_uranus_bigtts          Vivi 2.0
zh_female_xiaohe_uranus_bigtts      小何 2.0
zh_male_m191_uranus_bigtts          云舟 2.0
zh_male_taocheng_uranus_bigtts      小天 2.0
zh_male_wennuanahu_uranus_bigtts    温暖阿虎 2.0
zh_female_linjianvhai_uranus_bigtts 邻家女孩 2.0
```

音色需要先在火山引擎控制台完成授权。官方音色目录会变化，以控制台实际可用列表为准。

### MOSS 风格候选

当前可用的机械/冷静方向音色：

```text
ICL_uranus_zh_male_lengjunshangsi_tob  冷峻上司 2.0
zh_male_gaolengchenwen_uranus_bigtts   高冷沉稳 2.0
zh_male_shenyeboke_uranus_bigtts       深夜播客 2.0
zh_male_cixingjieshuonan_uranus_bigtts 磁性解说男声 2.0
zh_male_yizhipiannan_uranus_bigtts     译制片男 2.0
```

一种接近 MOSS 的配置：

```dotenv
DOUBAO_VOICE=ICL_uranus_zh_male_lengjunshangsi_tob
DOUBAO_SPEECH_RATE=-8
DOUBAO_EMOTION=像科幻电影里的超级计算机，冷静克制，低沉平稳，几乎无情绪，停顿精确，轻微电子机械感，不要播音腔
```

试听全部候选：

```powershell
.\.venv\Scripts\python scripts\preview-doubao-voices.py
```

## 语速

```dotenv
DOUBAO_SPEECH_RATE=0
```

- `-50`：最慢
- `0`：正常
- `100`：最快

## 语气

`DOUBAO_EMOTION=auto` 时不发送语气提示，由豆包根据回复文字自动判断情绪和语气。

也可以固定一种全局语气，例如：

```dotenv
DOUBAO_EMOTION=像真人朋友自然聊天，停顿自然，不要像播音员，句尾不要机械上扬
```

非空且不是 `auto` 时，它只是一条全局风格提示，不代表只能表达一种情绪。模型仍会根
据文本内容调整情绪；如果不希望全局提示干扰自动判断，保持 `auto`。

也可以按场景改成：

```text
温暖、耐心，语速稍慢
轻松、有笑意，但不要夸张
专业、克制，类似播客主持人
```

普通 `seed-tts-2.0` 单向 TTS 没有独立的 pitch_rate 参数。音调主要由音色、语气提示和文本共同决定。

## 验证

填写后先运行：

```powershell
.\scripts\run.ps1 doctor
```

应显示：

```text
TTS provider: Doubao Seed TTS 2.0 (seed-tts-2.0, 你的音色)
```

播放一条真实豆包语音：

```powershell
.\.venv\Scripts\python scripts\verify-doubao-tts.py
```

最后重启语音 Agent：

```powershell
.\scripts\run.ps1 run
```
