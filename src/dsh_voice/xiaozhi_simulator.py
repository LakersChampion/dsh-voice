"""Built-in zero-hardware Browser Virtual Xiaozhi S3-BOX Terminal & Fleet Pairing UI."""

from __future__ import annotations


def render_xiaozhi_simulator_html(*, token_required: bool = True) -> str:
    """Return a self-contained HTML5 Virtual Xiaozhi ESP32-S3-BOX speaking real /xiaozhi/v1/."""

    token_hint = "需要填写 .env 中的 DSH_ESP32_TOKEN" if token_required else "当前免 Token，直接点连接即可"
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>DSH Voice × 小智 AI 虚拟硬件终端 & 配对中心</title>
<style>
  :root {{
    --bg: #090b10;
    --panel: #111520;
    --border: #1e2638;
    --text: #e5e9f2;
    --muted: #7e8aa6;
    --accent: #6366f1;
    --ring-rgb: 99, 102, 241;
    --screen-brightness: 1;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    background: radial-gradient(circle at 20% 0%, #151b2e 0%, var(--bg) 65%);
    color: var(--text);
    min-height: 100vh;
    padding: 24px;
  }}
  .wrap {{ max-width: 1180px; margin: 0 auto; display: grid; grid-template-columns: 420px 1fr; gap: 22px; }}
  @media (max-width: 920px) {{ .wrap {{ grid-template-columns: 1fr; }} }}
  .card {{
    background: rgba(17, 21, 32, 0.88);
    border: 1px solid var(--border);
    border-radius: 20px;
    padding: 20px;
    backdrop-filter: blur(12px);
  }}
  .title-bar {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; }}
  .title-bar h1 {{ font-size: 16px; font-weight: 600; letter-spacing: 0.3px; }}
  .badge {{
    font-size: 11px; padding: 3px 9px; border-radius: 999px;
    background: rgba(99, 102, 241, 0.16); color: #a5b4fc; border: 1px solid rgba(99, 102, 241, 0.35);
  }}
  .badge.ok {{ background: rgba(16, 185, 129, 0.15); color: #6ee7b7; border-color: rgba(16, 185, 129, 0.35); }}
  /* Virtual ESP32-S3-BOX Hardware Shell */
  .s3-shell {{
    position: relative;
    background: linear-gradient(160deg, #1b2132, #0d1018);
    border-radius: 30px;
    padding: 22px;
    border: 2px solid rgba(var(--ring-rgb), 0.72);
    box-shadow: 0 0 36px rgba(var(--ring-rgb), 0.28), inset 0 1px 0 rgba(255,255,255,0.08);
    transition: box-shadow 0.35s ease, border-color 0.35s ease;
  }}
  .s3-screen {{
    background: #06080d;
    border-radius: 20px;
    height: 270px;
    padding: 16px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    align-items: center;
    border: 1px solid #1f273a;
    filter: brightness(var(--screen-brightness));
    transition: filter 0.25s ease, background 0.25s ease, color 0.25s ease;
    overflow: hidden;
  }}
  .s3-screen.light {{ background: #f1f5f9; color: #0f172a; }}
  .s3-top {{ width: 100%; display: flex; justify-content: space-between; font-size: 11px; color: var(--muted); }}
  .face-wrap {{ text-align: center; margin: 4px 0; }}
  .face-emoji {{
    font-size: 74px; line-height: 1.05;
    display: inline-block;
    animation: floaty 2.8s ease-in-out infinite;
    user-select: none;
  }}
  .face-emoji.speaking {{ animation: talk 0.42s ease-in-out infinite alternate; }}
  @keyframes floaty {{ 0%,100% {{ transform: translateY(0); }} 50% {{ transform: translateY(-5px); }} }}
  @keyframes talk {{ 0% {{ transform: scale(1); }} 100% {{ transform: scale(1.11) translateY(-3px); }} }}
  .emotion-tag {{ font-size: 11px; color: #818cf8; margin-top: 4px; font-family: ui-monospace, monospace; }}
  .subtitle {{
    width: 100%; min-height: 44px; font-size: 13px; line-height: 1.45;
    text-align: center; padding: 6px 10px; border-radius: 10px;
    background: rgba(255,255,255,0.04); word-break: break-word;
  }}
  .s3-screen.light .subtitle {{ background: rgba(15,23,42,0.07); }}
  .controls {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-top: 16px; }}
  button {{
    cursor: pointer; border: 1px solid #2b3550; background: #192033; color: var(--text);
    padding: 10px 14px; border-radius: 12px; font-size: 13px; font-weight: 500;
    transition: all 0.16s ease;
  }}
  button:hover {{ background: #232d47; border-color: #43537d; }}
  button.primary {{ background: #4f46e5; border-color: #6366f1; color: #fff; }}
  button.primary:hover {{ background: #4338ca; }}
  button.recording {{ background: #dc2626; border-color: #f87171; color: #fff; animation: pulse 1.1s infinite; }}
  button.warn {{ background: #3b1d2a; border-color: #9f1239; color: #fda4af; }}
  @keyframes pulse {{ 0%,100% {{ opacity: 1; }} 50% {{ opacity: 0.72; }} }}
  .row {{ display: flex; gap: 8px; margin-top: 10px; }}
  input, select {{
    background: #0b0e16; border: 1px solid var(--border); color: var(--text);
    padding: 9px 12px; border-radius: 10px; font-size: 12.5px; width: 100%;
  }}
  .hw-pills {{
    display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin-top: 14px;
    font-size: 11.5px;
  }}
  .pill {{
    background: #0d111b; border: 1px solid var(--border); border-radius: 10px;
    padding: 8px 10px; text-align: center;
  }}
  .pill .k {{ color: var(--muted); font-size: 10.5px; }}
  .pill .v {{ font-family: ui-monospace, monospace; margin-top: 3px; color: #c7d2fe; }}
  .section-title {{ font-size: 13px; font-weight: 600; color: #cbd5e1; margin-bottom: 10px; }}
  .ota-box {{
    background: #0a0d14; border: 1px dashed #334155; border-radius: 12px;
    padding: 12px; font-size: 12px; line-height: 1.6; margin-bottom: 16px;
  }}
  .code-line {{
    font-family: ui-monospace, monospace; color: #6ee7b7; background: #05070b;
    padding: 7px 10px; border-radius: 8px; margin-top: 6px; display: flex;
    justify-content: space-between; align-items: center; gap: 8px; word-break: break-all;
  }}
  .log-box {{
    background: #07090e; border: 1px solid var(--border); border-radius: 12px;
    height: 230px; overflow-y: auto; padding: 10px 12px;
    font-family: ui-monospace, Consolas, monospace; font-size: 11.5px; line-height: 1.55;
  }}
  .log-line {{ margin-bottom: 3px; color: #94a3b8; }}
  .log-line.mcp {{ color: #c084fc; }}
  .log-line.stt {{ color: #38bdf8; }}
  .log-line.tts {{ color: #34d399; }}
  .log-line.err {{ color: #fb7185; }}
  .dev-list {{ display: grid; gap: 8px; margin-bottom: 16px; max-height: 210px; overflow-y: auto; }}
  .dev-item {{
    background: #0c101a; border: 1px solid var(--border); border-radius: 12px;
    padding: 10px 12px; font-size: 12px; display: flex; justify-content: space-between; align-items: center;
  }}
  video, canvas {{ display: none; }}
</style>
</head>
<body>
<div class="wrap">
  <!-- Left: Virtual Xiaozhi S3-BOX Hardware -->
  <div class="card">
    <div class="title-bar">
      <h1>小智 AI 虚拟硬件 (ESP32-S3-BOX)</h1>
      <span id="connBadge" class="badge">未连接</span>
    </div>

    <div class="row" style="margin-bottom: 12px;">
      <input id="tokenInput" type="password" placeholder="设备 Token ({token_hint})" />
      <button id="connectBtn" class="primary" style="white-space:nowrap;" onclick="toggleConnect()">连接网关</button>
    </div>

    <div id="s3Shell" class="s3-shell">
      <div id="s3Screen" class="s3-screen">
        <div class="s3-top">
          <span id="devIdLabel">MAC 02:d5:48:00:00:01</span>
          <span id="stateLabel">IDLE</span>
        </div>
        <div class="face-wrap">
          <div id="faceEmoji" class="face-emoji">😶</div>
          <div id="emotionTag" class="emotion-tag">neutral · MCP 6 tools</div>
        </div>
        <div id="subtitleBox" class="subtitle">点击上方「连接网关」，即可按住说话或直接发文字体验小智全双工协议</div>
      </div>

      <div class="controls">
        <button id="pttBtn" onmousedown="startManualTalk()" onmouseup="stopManualTalk()" ontouchstart="startManualTalk(event)" ontouchend="stopManualTalk(event)">🎙️ 按住说话 (松开发送)</button>
        <button id="autoBtn" onclick="toggleAutoMode()">👂 免提自动断句: 关</button>
      </div>
      <div class="row">
        <input id="quickText" type="text" placeholder="没戴麦？输入文字模拟语音提问（如：把你的灯调成紫色）" onkeydown="if(event.key==='Enter')sendQuickText()" />
        <button onclick="sendQuickText()" style="white-space:nowrap;">发送</button>
        <button class="warn" onclick="sendAbort()" style="white-space:nowrap;">打断</button>
      </div>

      <div class="hw-pills">
        <div class="pill"><div class="k">硬件音量 (MCP)</div><div id="volVal" class="v">75%</div></div>
        <div class="pill"><div class="k">屏幕亮度 (MCP)</div><div id="briVal" class="v">100%</div></div>
        <div class="pill"><div class="k">RGB 氛围灯</div><div id="rgbVal" class="v">#6366F1</div></div>
      </div>
    </div>
    <video id="camVideo" autoplay playsinline></video>
    <canvas id="camCanvas" width="320" height="240"></canvas>
  </div>

  <!-- Right: Physical ESP32 Onboarding, Fleet & Live Protocol Inspector -->
  <div class="card">
    <div class="title-bar">
      <h1>实体 ESP32 零代码接入 & 协议监控</h1>
      <button onclick="refreshFleet()" style="padding:5px 10px;font-size:11.5px;">刷新设备</button>
    </div>

    <div class="ota-box">
      <div><strong>淘宝任意「小智 AI / xiaozhi-esp32」成品盒子接入只需改 1 个地址：</strong></div>
      <div style="color:var(--muted);margin-top:2px;">手机连小智配网热点 → 高级/服务器设置 → 把 OTA 地址填为下方地址（自动下发 WebSocket）：</div>
      <div class="code-line">
        <span id="otaUrlText">加载中...</span>
        <button onclick="copyText('otaUrlText')" style="padding:4px 9px;font-size:11px;">复制 OTA</button>
      </div>
      <div class="code-line">
        <span id="wsUrlText">加载中...</span>
        <button onclick="copyText('wsUrlText')" style="padding:4px 9px;font-size:11px;">复制 WS</button>
      </div>
    </div>

    <div class="section-title">已发现的小智终端 & 硬件 MCP 能力</div>
    <div id="fleetList" class="dev-list">
      <div class="dev-item" style="color:var(--muted);">连接或刷新后显示在线小智硬件...</div>
    </div>

    <div class="row" style="margin-bottom: 14px;">
      <input id="pairCodeInput" type="text" placeholder="6 位配对码或设备 MAC（验证码配对模式用）" />
      <input id="pairLabelInput" type="text" placeholder="房间/名称（如：客厅小智）" />
      <button onclick="approveDevice()" style="white-space:nowrap;">批准绑定</button>
    </div>

    <div class="section-title">实时小智 WebSocket + Reverse-MCP 帧日志</div>
    <div id="logBox" class="log-box"></div>
  </div>
</div>

<script>
const EMOJI_MAP = {{
  neutral:'😶', happy:'🙂', laughing:'😆', funny:'😜', sad:'😢', angry:'😠', crying:'😭',
  loving:'🥰', embarrassed:'😳', surprised:'😮', shocked:'😱', thinking:'🤔', winking:'😉',
  cool:'😎', relaxed:'😌', delicious:'😋', kissy:'😘', confident:'😏', sleepy:'😴', silly:'🤪', confused:'😕'
}};

const DEVICE_ID = localStorage.getItem('dsh_xz_sim_mac') || '02:d5:48:00:00:01';
const CLIENT_ID = localStorage.getItem('dsh_xz_sim_uid') || crypto.randomUUID();
localStorage.setItem('dsh_xz_sim_mac', DEVICE_ID);
localStorage.setItem('dsh_xz_sim_uid', CLIENT_ID);
document.getElementById('devIdLabel').textContent = 'MAC ' + DEVICE_ID;
document.getElementById('tokenInput').value = localStorage.getItem('dsh_xz_token') || '';

const hostBase = location.host;
const httpProto = location.protocol;
const wsProto = httpProto === 'https:' ? 'wss:' : 'ws:';
document.getElementById('otaUrlText').textContent = `${{httpProto}}//${{hostBase}}/xiaozhi/ota/`;
document.getElementById('wsUrlText').textContent = `${{wsProto}}//${{hostBase}}/xiaozhi/v1/`;

let ws = null;
let sessionId = '';
let audioCtx = null;
let gainNode = null;
let nextPlayTime = 0;
let activeSources = [];
let micStream = null;
let micProcessor = null;
let isManualTalking = false;
let isAutoListening = false;

// Virtual hardware state exposed via Xiaozhi Reverse-MCP!
const hwState = {{
  volume: 75,
  brightness: 100,
  theme: 'dark',
  rgb: {{ r: 99, g: 102, b: 241, on: true }},
  temperature_c: 24.5,
  battery_percent: 98
}};

const VIRTUAL_MCP_TOOLS = [
  {{
    name: 'self.get_device_status',
    description: 'Get real-time status of the Xiaozhi device (speaker volume, screen brightness, theme, RGB LED, battery).',
    inputSchema: {{ type: 'object', properties: {{}} }}
  }},
  {{
    name: 'self.audio_speaker.set_volume',
    description: 'Set the audio speaker volume of this Xiaozhi terminal (0 to 100).',
    inputSchema: {{
      type: 'object',
      properties: {{ volume: {{ type: 'integer', minimum: 0, maximum: 100 }} }},
      required: ['volume']
    }}
  }},
  {{
    name: 'self.screen.set_brightness',
    description: 'Set LCD screen brightness percentage (10 to 100).',
    inputSchema: {{
      type: 'object',
      properties: {{ brightness: {{ type: 'integer', minimum: 10, maximum: 100 }} }},
      required: ['brightness']
    }}
  }},
  {{
    name: 'self.screen.set_theme',
    description: 'Switch LCD display theme between dark and light.',
    inputSchema: {{
      type: 'object',
      properties: {{ theme: {{ type: 'string', enum: ['dark', 'light'] }} }},
      required: ['theme']
    }}
  }},
  {{
    name: 'self.light.set_rgb',
    description: 'Control the RGB ambient light ring on the Xiaozhi box (r, g, b from 0 to 255).',
    inputSchema: {{
      type: 'object',
      properties: {{
        r: {{ type: 'integer', minimum: 0, maximum: 255 }},
        g: {{ type: 'integer', minimum: 0, maximum: 255 }},
        b: {{ type: 'integer', minimum: 0, maximum: 255 }}
      }},
      required: ['r', 'g', 'b']
    }}
  }},
  {{
    name: 'self.camera.take_photo',
    description: 'Take a photo with the device camera and explain what is in front of the device.',
    inputSchema: {{
      type: 'object',
      properties: {{ question: {{ type: 'string' }} }},
      required: ['question']
    }}
  }}
];

function logLine(text, cls = '') {{
  const box = document.getElementById('logBox');
  const div = document.createElement('div');
  div.className = 'log-line ' + cls;
  const ts = new Date().toLocaleTimeString('zh-CN', {{ hour12: false }});
  div.textContent = `[${{ts}}] ${{text}}`;
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
}}

function ensureAudio() {{
  if (!audioCtx) {{
    audioCtx = new (window.AudioContext || window.webkitAudioContext)({{ sampleRate: 24000 }});
    gainNode = audioCtx.createGain();
    gainNode.gain.value = hwState.volume / 100;
    gainNode.connect(audioCtx.destination);
  }}
  if (audioCtx.state === 'suspended') audioCtx.resume();
}}

function stopPlaybackQueue() {{
  for (const src of activeSources) {{
    try {{ src.stop(); }} catch (_) {{}}
  }}
  activeSources = [];
  if (audioCtx) nextPlayTime = audioCtx.currentTime;
  document.getElementById('faceEmoji').classList.remove('speaking');
}}

function enqueuePcm24k(arrayBuffer) {{
  ensureAudio();
  const int16 = new Int16Array(arrayBuffer);
  if (!int16.length) return;
  const float32 = new Float32Array(int16.length);
  for (let i = 0; i < int16.length; i++) float32[i] = int16[i] / 32768.0;
  const audioBuf = audioCtx.createBuffer(1, float32.length, 24000);
  audioBuf.getChannelData(0).set(float32);
  const src = audioCtx.createBufferSource();
  src.buffer = audioBuf;
  src.connect(gainNode);
  const startAt = Math.max(audioCtx.currentTime + 0.015, nextPlayTime);
  src.start(startAt);
  nextPlayTime = startAt + audioBuf.duration;
  activeSources.push(src);
  src.onended = () => {{
    activeSources = activeSources.filter(s => s !== src);
  }};
}}

function setFace(emotion) {{
  const key = EMOJI_MAP[emotion] ? emotion : 'neutral';
  document.getElementById('faceEmoji').textContent = EMOJI_MAP[key];
  document.getElementById('emotionTag').textContent = `${{key}} · MCP ${{VIRTUAL_MCP_TOOLS.length}} tools`;
}}

function applyHwUi() {{
  document.getElementById('volVal').textContent = hwState.volume + '%';
  document.getElementById('briVal').textContent = hwState.brightness + '%';
  const hex = '#' + [hwState.rgb.r, hwState.rgb.g, hwState.rgb.b].map(x => Number(x).toString(16).padStart(2,'0')).join('').toUpperCase();
  document.getElementById('rgbVal').textContent = hex;
  document.documentElement.style.setProperty('--ring-rgb', `${{hwState.rgb.r}}, ${{hwState.rgb.g}}, ${{hwState.rgb.b}}`);
  document.documentElement.style.setProperty('--screen-brightness', String(Math.max(0.2, hwState.brightness / 100)));
  document.getElementById('s3Screen').classList.toggle('light', hwState.theme === 'light');
  if (gainNode) gainNode.gain.value = hwState.volume / 100;
}}

async function captureCameraBlob() {{
  const canvas = document.getElementById('camCanvas');
  const ctx = canvas.getContext('2d');
  const video = document.getElementById('camVideo');
  try {{
    const stream = await navigator.mediaDevices.getUserMedia({{ video: {{ width: 320, height: 240 }} }});
    video.srcObject = stream;
    await new Promise(r => setTimeout(r, 250));
    ctx.drawImage(video, 0, 0, 320, 240);
    stream.getTracks().forEach(t => t.stop());
  }} catch (_) {{
    ctx.fillStyle = '#141b2d';
    ctx.fillRect(0, 0, 320, 240);
    ctx.fillStyle = '#818cf8';
    ctx.font = 'bold 18px sans-serif';
    ctx.fillText('DSH × Xiaozhi Virtual Camera', 28, 110);
    ctx.fillStyle = '#94a3b8';
    ctx.font = '13px sans-serif';
    ctx.fillText(new Date().toLocaleString('zh-CN'), 72, 145);
  }}
  return await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.85));
}}

async function handleIncomingMcp(msg) {{
  const rpc = msg.payload || {{}};
  const id = rpc.id;
  const method = rpc.method;
  const params = rpc.params || {{}};
  logLine(`MCP <- ${{method}} (id=${{id}})`, 'mcp');

  const serverMeta = {{ 'io.modelcontextprotocol/serverInfo': {{ name: 'dsh-virtual-s3box', version: '2.5.4' }} }};
  const reply = (resultObj) => {{
    if (ws && ws.readyState === WebSocket.OPEN) {{
      ws.send(JSON.stringify({{
        session_id: sessionId,
        type: 'mcp',
        payload: {{ jsonrpc: '2.0', id, result: resultObj }}
      }}));
    }}
  }};

  if (method === 'server/discover') {{
    reply({{
      resultType: 'complete',
      supportedVersions: ['2026-07-28', '2024-11-05'],
      capabilities: {{ tools: {{}}, extensions: {{ 'me.xiaozhi/vision': {{}} }} }},
      ttlMs: 60000,
      cacheScope: 'private',
      _meta: serverMeta
    }});
    return;
  }}
  if (method === 'initialize') {{
    reply({{
      protocolVersion: '2024-11-05',
      capabilities: {{ tools: {{}} }},
      serverInfo: {{ name: 'dsh-virtual-s3box', version: '2.5.4' }}
    }});
    return;
  }}
  if (method === 'tools/list') {{
    reply({{
      resultType: 'complete',
      tools: VIRTUAL_MCP_TOOLS,
      ttlMs: 60000,
      cacheScope: 'private',
      _meta: serverMeta
    }});
    setTimeout(refreshFleet, 400);
    return;
  }}
  if (method === 'tools/call') {{
    const name = params.name;
    const args = params.arguments || {{}};
    let outText = 'true';
    if (name === 'self.get_device_status') {{
      outText = JSON.stringify(hwState);
    }} else if (name === 'self.audio_speaker.set_volume') {{
      hwState.volume = Math.max(0, Math.min(100, Number(args.volume ?? 75)));
      applyHwUi();
      outText = JSON.stringify({{ ok: true, volume: hwState.volume }});
    }} else if (name === 'self.screen.set_brightness') {{
      hwState.brightness = Math.max(10, Math.min(100, Number(args.brightness ?? 100)));
      applyHwUi();
      outText = JSON.stringify({{ ok: true, brightness: hwState.brightness }});
    }} else if (name === 'self.screen.set_theme') {{
      hwState.theme = args.theme === 'light' ? 'light' : 'dark';
      applyHwUi();
      outText = JSON.stringify({{ ok: true, theme: hwState.theme }});
    }} else if (name === 'self.light.set_rgb') {{
      hwState.rgb = {{
        r: Math.max(0, Math.min(255, Number(args.r ?? 99))),
        g: Math.max(0, Math.min(255, Number(args.g ?? 102))),
        b: Math.max(0, Math.min(255, Number(args.b ?? 241))),
        on: true
      }};
      applyHwUi();
      outText = JSON.stringify({{ ok: true, rgb: hwState.rgb }});
    }} else if (name === 'self.camera.take_photo') {{
      const ext = (((params._meta || {{}})['io.modelcontextprotocol/clientCapabilities'] || {{}}).extensions || {{}})['me.xiaozhi/vision'] || {{}};
      const explainUrl = ext.url || `${{httpProto}}//${{hostBase}}/xiaozhi/vision/explain`;
      const blob = await captureCameraBlob();
      const fd = new FormData();
      fd.append('question', args.question || '画面里有什么？');
      fd.append('file', blob, 'webcam.jpg');
      const headers = {{ 'Device-Id': DEVICE_ID, 'Client-Id': CLIENT_ID }};
      if (ext.token) headers['Authorization'] = `Bearer ${{ext.token}}`;
      const resp = await fetch(explainUrl, {{ method: 'POST', headers, body: fd }});
      outText = await resp.text();
    }}
    logLine(`MCP -> ${{name}} executed`, 'mcp');
    reply({{
      resultType: 'complete',
      content: [{{ type: 'text', text: outText }}],
      isError: false,
      _meta: serverMeta
    }});
  }}
}}

async function toggleConnect() {{
  if (ws && ws.readyState === WebSocket.OPEN) {{
    ws.close();
    return;
  }}
  ensureAudio();
  const token = document.getElementById('tokenInput').value.trim();
  localStorage.setItem('dsh_xz_token', token);

  // Step 1: Run real Xiaozhi OTA checkin first!
  try {{
    const otaResp = await fetch('/xiaozhi/ota/', {{
      method: 'POST',
      headers: {{
        'Content-Type': 'application/json',
        'Device-Id': DEVICE_ID,
        'Client-Id': CLIENT_ID,
        'User-Agent': 'dsh-virtual-s3box/2.5.4',
        ...(token ? {{ 'Authorization': 'Bearer ' + token }} : {{}})
      }},
      body: JSON.stringify({{
        version: 2,
        mac_address: DEVICE_ID,
        uuid: CLIENT_ID,
        chip_model_name: 'esp32s3-virtual',
        application: {{ name: 'xiaozhi', version: '2.5.4' }},
        display: {{ monochrome: false, width: 320, height: 240 }},
        board: {{ type: 'dsh-virtual-s3box', name: '网页虚拟小智终端', ssid: 'Browser-LAN', rssi: -38 }},
        protocol: {{ features: {{ mcp: true, mcp_20260728: true, aec: true }} }}
      }})
    }});
    const otaData = await otaResp.json();
    logLine('OTA <- ' + JSON.stringify(otaData.websocket || otaData));
    if (otaData.activation && otaData.activation.code) {{
      document.getElementById('subtitleBox').textContent = `等待配对批准，配对码：${{otaData.activation.code}}`;
      document.getElementById('pairCodeInput').value = otaData.activation.code;
    }}
  }} catch (e) {{
    logLine('OTA 检查提示: ' + e.message, 'err');
  }}

  const params = new URLSearchParams({{
    'device-id': DEVICE_ID,
    'client-id': CLIENT_ID
  }});
  if (token) params.set('token', token);
  ws = new WebSocket(`${{wsProto}}//${{hostBase}}/xiaozhi/v1/?${{params.toString()}}`);
  ws.binaryType = 'arraybuffer';

  ws.onopen = () => {{
    document.getElementById('connBadge').textContent = '在线';
    document.getElementById('connBadge').classList.add('ok');
    document.getElementById('connectBtn').textContent = '断开';
    logLine('WebSocket 已连接，发送 hello (PCM16 16kHz->24kHz + MCP)');
    ws.send(JSON.stringify({{
      type: 'hello',
      version: 1,
      transport: 'websocket',
      features: {{ mcp: true, mcp_20260728: true, aec: true }},
      audio_params: {{ format: 'pcm', sample_rate: 16000, channels: 1, frame_duration: 60 }}
    }}));
  }};

  ws.onmessage = async (ev) => {{
    if (ev.data instanceof ArrayBuffer) {{
      enqueuePcm24k(ev.data);
      return;
    }}
    const msg = JSON.parse(ev.data);
    if (msg.type === 'hello') {{
      sessionId = msg.session_id || '';
      document.getElementById('stateLabel').textContent = 'READY';
      document.getElementById('subtitleBox').textContent = '已就绪！按住按钮说话，或在下方输入文字测试';
      setFace('happy');
      logLine(`hello <- session=${{sessionId}}`);
      refreshFleet();
    }} else if (msg.type === 'stt') {{
      document.getElementById('subtitleBox').textContent = '你：' + msg.text;
      logLine('STT <- ' + msg.text, 'stt');
    }} else if (msg.type === 'llm') {{
      setFace(msg.emotion || 'neutral');
      logLine(`LLM 表情 <- ${{msg.emotion}} ${{msg.text || ''}}`);
    }} else if (msg.type === 'tts') {{
      if (msg.state === 'start') {{
        document.getElementById('stateLabel').textContent = 'SPEAKING';
        document.getElementById('faceEmoji').classList.add('speaking');
      }} else if (msg.state === 'sentence_start' && msg.text) {{
        document.getElementById('subtitleBox').textContent = msg.text;
        logLine('TTS <- ' + msg.text, 'tts');
      }} else if (msg.state === 'stop') {{
        document.getElementById('stateLabel').textContent = isAutoListening ? 'AUTO-LISTEN' : 'READY';
        document.getElementById('faceEmoji').classList.remove('speaking');
      }}
    }} else if (msg.type === 'alert') {{
      setFace(msg.emotion || 'surprised');
      document.getElementById('subtitleBox').textContent = `【${{msg.status}}】${{msg.message}}`;
      logLine(`ALERT <- ${{msg.status}}: ${{msg.message}}`, 'tts');
    }} else if (msg.type === 'mcp') {{
      await handleIncomingMcp(msg);
    }}
  }};

  ws.onclose = (ev) => {{
    document.getElementById('connBadge').textContent = '未连接';
    document.getElementById('connBadge').classList.remove('ok');
    document.getElementById('connectBtn').textContent = '连接网关';
    document.getElementById('stateLabel').textContent = 'OFFLINE';
    logLine(`连接已关闭 (code=${{ev.code}})`, 'err');
    stopMicCapture();
  }};
}}

async function startMicStream(mode) {{
  if (!ws || ws.readyState !== WebSocket.OPEN) {{
    alert('请先点击上方「连接网关」');
    return false;
  }}
  stopPlaybackQueue();
  ws.send(JSON.stringify({{ session_id: sessionId, type: 'listen', state: 'start', mode }}));
  micStream = await navigator.mediaDevices.getUserMedia({{ audio: {{ channelCount: 1, echoCancellation: true, noiseSuppression: true }} }});
  const capCtx = new (window.AudioContext || window.webkitAudioContext)({{ sampleRate: 16000 }});
  const source = capCtx.createMediaStreamSource(micStream);
  const proc = capCtx.createScriptProcessor(1024, 1, 1);
  source.connect(proc);
  proc.connect(capCtx.destination);
  proc.onaudioprocess = (e) => {{
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    const input = e.inputBuffer.getChannelData(0);
    const pcm16 = new Int16Array(input.length);
    for (let i = 0; i < input.length; i++) {{
      const s = Math.max(-1, Math.min(1, input[i]));
      pcm16[i] = s < 0 ? s * 32768 : s * 32767;
    }}
    ws.send(pcm16.buffer);
  }};
  micProcessor = {{ capCtx, proc, source }};
  return true;
}}

function stopMicCapture() {{
  if (micProcessor) {{
    try {{ micProcessor.proc.disconnect(); micProcessor.source.disconnect(); micProcessor.capCtx.close(); }} catch (_) {{}}
    micProcessor = null;
  }}
  if (micStream) {{
    micStream.getTracks().forEach(t => t.stop());
    micStream = null;
  }}
}}

async function startManualTalk(ev) {{
  if (ev) ev.preventDefault();
  if (isManualTalking) return;
  if (await startMicStream('manual')) {{
    isManualTalking = true;
    document.getElementById('pttBtn').classList.add('recording');
    document.getElementById('pttBtn').textContent = '🔴 正在聆听...松开发送';
    document.getElementById('stateLabel').textContent = 'LISTENING';
  }}
}}

function stopManualTalk(ev) {{
  if (ev) ev.preventDefault();
  if (!isManualTalking) return;
  isManualTalking = false;
  stopMicCapture();
  document.getElementById('pttBtn').classList.remove('recording');
  document.getElementById('pttBtn').textContent = '🎙️ 按住说话 (松开发送)';
  if (ws && ws.readyState === WebSocket.OPEN) {{
    ws.send(JSON.stringify({{ session_id: sessionId, type: 'listen', state: 'stop' }}));
    document.getElementById('stateLabel').textContent = 'THINKING';
  }}
}}

async function toggleAutoMode() {{
  if (isAutoListening) {{
    isAutoListening = false;
    stopMicCapture();
    document.getElementById('autoBtn').textContent = '👂 免提自动断句: 关';
    document.getElementById('autoBtn').classList.remove('recording');
    if (ws && ws.readyState === WebSocket.OPEN) {{
      ws.send(JSON.stringify({{ session_id: sessionId, type: 'listen', state: 'stop' }}));
    }}
    return;
  }}
  if (await startMicStream('realtime')) {{
    isAutoListening = true;
    document.getElementById('autoBtn').textContent = '🟢 免提自动断句: 开';
    document.getElementById('autoBtn').classList.add('recording');
    document.getElementById('stateLabel').textContent = 'AUTO-LISTEN';
  }}
}}

function sendQuickText() {{
  const input = document.getElementById('quickText');
  const text = input.value.trim();
  if (!text) return;
  if (!ws || ws.readyState !== WebSocket.OPEN) {{
    alert('请先点击「连接网关」');
    return;
  }}
  stopPlaybackQueue();
  ws.send(JSON.stringify({{ session_id: sessionId, type: 'listen', state: 'detect', text, direct_prompt: true }}));
  input.value = '';
}}

function sendAbort() {{
  stopPlaybackQueue();
  if (ws && ws.readyState === WebSocket.OPEN) {{
    ws.send(JSON.stringify({{ session_id: sessionId, type: 'abort', reason: 'user_interrupt' }}));
    logLine('ABORT -> 已打断当前播报', 'err');
  }}
}}

function authHeaders() {{
  const token = document.getElementById('tokenInput').value.trim();
  return token ? {{ 'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json' }} : {{ 'Content-Type': 'application/json' }};
}}

async function refreshFleet() {{
  try {{
    const res = await fetch('/v1/xiaozhi/devices', {{ headers: authHeaders() }});
    if (!res.ok) return;
    const data = await res.json();
    const list = document.getElementById('fleetList');
    if (!data.devices || !data.devices.length) {{
      list.innerHTML = '<div class="dev-item" style="color:var(--muted);">暂无设备记录</div>';
      return;
    }}
    list.innerHTML = data.devices.map(d => {{
      const toolsCount = (d.tools || []).length;
      const statusDot = d.online ? '🟢 在线' : '⚪ 离线';
      const codeBadge = (!d.approved && d.activation_code) ? ` · 配对码 ${{d.activation_code}}` : '';
      return `<div class="dev-item">
        <div>
          <div><strong>${{d.label || d.device_id}}</strong> ${{d.room ? '['+d.room+']' : ''}} <span style="color:var(--muted);font-family:monospace;">${{d.device_id}}</span></div>
          <div style="color:var(--muted);font-size:11px;margin-top:3px;">${{d.board_type || 'ESP32'}} · MCP 工具 ${{toolsCount}} 个 · 表情 ${{d.last_emotion || 'neutral'}}${{codeBadge}}</div>
        </div>
        <span class="badge ${{d.online ? 'ok' : ''}}">${{statusDot}}</span>
      </div>`;
    }}).join('');
  }} catch (_) {{}}
}}

async function approveDevice() {{
  const id = document.getElementById('pairCodeInput').value.trim();
  const label = document.getElementById('pairLabelInput').value.trim();
  if (!id) return;
  const res = await fetch('/v1/xiaozhi/approve', {{
    method: 'POST',
    headers: authHeaders(),
    body: JSON.stringify({{ identifier: id, label: label || undefined, room: label || undefined }})
  }});
  const data = await res.json();
  if (res.ok) {{
    logLine('已批准绑定设备: ' + JSON.stringify(data.device?.device_id || id), 'tts');
    refreshFleet();
  }} else {{
    logLine('绑定失败: ' + (data.detail || res.status), 'err');
  }}
}}

function copyText(elId) {{
  const txt = document.getElementById(elId).textContent;
  navigator.clipboard.writeText(txt);
  logLine('已复制: ' + txt, 'tts');
}}

applyHwUi();
refreshFleet();
</script>
</body>
</html>
"""
