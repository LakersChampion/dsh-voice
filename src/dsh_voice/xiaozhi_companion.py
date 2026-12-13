"""Phone companion PWA for the Xiaozhi gateway: full-screen desk robot face."""

from __future__ import annotations


def render_companion_html() -> str:
    return """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover, user-scalable=no" />
<meta name="theme-color" content="#090b10" />
<meta name="mobile-web-app-capable" content="yes" />
<meta name="apple-mobile-web-app-capable" content="yes" />
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
<title>DSH 桌面小智</title>
<style>
  :root { --bg:#090b10; --panel:#121722; --line:#222c3d; --txt:#e8ecf5;
          --muted:#7d89a3; --acc:#6366f1; --ok:#34d399; --rgb:99,102,241; }
  * { margin:0; padding:0; box-sizing:border-box; -webkit-tap-highlight-color:transparent; }
  html,body { height:100%; overflow:hidden; background:var(--bg); color:var(--txt);
    font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif; }
  body { display:flex; flex-direction:column; }

  #stage { flex:1; display:flex; flex-direction:column; align-items:center;
    justify-content:center; position:relative; padding:16px;
    background:radial-gradient(circle at 50% 30%, rgba(var(--rgb),.18), transparent 65%); }

  #face { font-size:min(38vw,190px); line-height:1; user-select:none;
    filter:drop-shadow(0 0 26px rgba(var(--rgb),.5));
    transition:transform .2s ease; }
  #face.talk { animation:bounce .42s ease-in-out infinite alternate; }
  #face.listen { animation:pulse 1.1s ease-in-out infinite; }
  @keyframes bounce { to { transform:scale(1.09) translateY(-6px); } }
  @keyframes pulse { 0%,100% { transform:scale(1); } 50% { transform:scale(1.06); } }

  #emoTag { margin-top:10px; font-size:12px; color:#8b9ac0;
    font-family:ui-monospace,monospace; letter-spacing:.4px; }

  #subtitle { margin-top:18px; min-height:56px; max-height:96px; overflow-y:auto;
    width:100%; max-width:640px; font-size:17px; line-height:1.5; text-align:center;
    padding:10px 16px; border-radius:16px; background:rgba(255,255,255,.045); }

  #hud { position:absolute; top:10px; left:0; right:0; display:flex;
    justify-content:space-between; padding:0 16px; font-size:11px; color:var(--muted); }
  #connDot { display:inline-block; width:8px; height:8px; border-radius:50%;
    background:#5b6478; margin-right:5px; vertical-align:middle; }
  #connDot.on { background:var(--ok); box-shadow:0 0 10px var(--ok); }

  #controls { padding:12px 14px calc(14px + env(safe-area-inset-bottom));
    display:flex; gap:10px; background:rgba(10,13,20,.92); border-top:1px solid var(--line);
    backdrop-filter:blur(16px); align-items:center; }
  button { flex:1; border:1px solid #2b3550; background:#1a2133; color:var(--txt);
    padding:15px 8px; border-radius:15px; font-size:14px; font-weight:600;
    transition:all .14s ease; cursor:pointer; }
  button:active { transform:scale(.97); }
  button.primary { background:#4f46e5; border-color:#6366f1; }
  button.live { background:#dc2626; border-color:#f87171; color:#fff;
    animation:blink 1.1s infinite; }
  @keyframes blink { 0%,100% { opacity:1; } 50% { opacity:.7; } }
  button.ghost { flex:0 0 64px; background:transparent; }
  video,canvas { display:none; }
  .toast { position:fixed; bottom:96px; left:50%; transform:translateX(-50%);
    background:rgba(20,26,40,.96); border:1px solid var(--line); color:#cbd5e1;
    padding:9px 16px; border-radius:12px; font-size:12.5px; max-width:88%;
    opacity:0; transition:opacity .25s; pointer-events:none; z-index:99; }
  .toast.show { opacity:1; }
</style>
</head>
<body>
  <div id="hud">
    <span><span id="connDot"></span><span id="connText">未连接</span></span>
    <span id="batText">—</span>
  </div>

  <div id="stage">
    <div id="face">😶</div>
    <div id="emoTag">neutral · 待连接</div>
    <div id="subtitle">点下方「连接」后，就可以直接说话，或点「拍照」让它看看眼前的东西</div>
  </div>

  <div id="controls">
    <button id="btnTalk" class="primary" onclick="toggleTalk()">🎤 说话</button>
    <button id="btnCam" onclick="takePhoto()">📷 拍照</button>
    <button id="btnConn" class="primary" onclick="toggleConnect()">连接</button>
  </div>

  <div id="toast" class="toast"></div>
  <video id="camVideo" autoplay playsinline muted></video>
  <canvas id="camCanvas" width="640" height="480"></canvas>

<script>
const EMOJI = { neutral:'😶',happy:'🙂',laughing:'😆',funny:'😜',sad:'😢',angry:'😠',
  crying:'😭',loving:'🥰',embarrassed:'😳',surprised:'😮',shocked:'😱',thinking:'🤔',
  winking:'😉',cool:'😎',relaxed:'😌',delicious:'😋',kissy:'😘',confident:'😏',
  sleepy:'😴',silly:'🤪',confused:'😕' };

// Device identity is stable per phone browser.
function uid() {
  let v = localStorage.getItem('dsh_companion_uid');
  if (!v) { v = crypto.randomUUID(); localStorage.setItem('dsh_companion_uid', v); }
  return v;
}
const CLIENT_ID = uid();
// Origin-scoped token: if served from the gateway origin, reuse ?token= or stored one.
const urlTok = new URLSearchParams(location.search).get('token');
if (urlTok) localStorage.setItem('dsh_companion_token', urlTok);
const TOKEN = localStorage.getItem('dsh_companion_token') || '';

let ws = null, sid = '', audioCtx = null, gain = null;
let nextAt = 0, sources = [], micStream = null, micProc = null, talkOn = false, wakeLock = null;
const face = document.getElementById('face');
const subtitle = document.getElementById('subtitle');
const emoTag = document.getElementById('emoTag');

function toast(msg, ms = 2200) {
  const t = document.getElementById('toast');
  t.textContent = msg; t.classList.add('show');
  clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('show'), ms);
}

function setFace(emotion) {
  const k = EMOJI[emotion] ? emotion : 'neutral';
  face.textContent = EMOJI[k];
  emoTag.textContent = k + ' · ' + (ws && ws.readyState === 1 ? '在线' : '离线');
  document.documentElement.style.setProperty('--rgb',
    k === 'happy' || k === 'laughing' ? '52,211,153' :
    k === 'sad' || k === 'crying' ? '96,165,250' :
    k === 'angry' || k === 'alert' ? '248,113,113' :
    k === 'loving' ? '244,114,182' : '99,102,241');
}

function ensureAudio() {
  if (!audioCtx) {
    audioCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 24000 });
    gain = audioCtx.createGain(); gain.gain.value = 1.0; gain.connect(audioCtx.destination);
  }
  if (audioCtx.state === 'suspended') audioCtx.resume();
}

function stopAudio() {
  sources.forEach(s => { try { s.stop(); } catch (e) {} });
  sources = []; if (audioCtx) nextAt = audioCtx.currentTime;
  face.classList.remove('talk');
}

function playPcm(buf) {
  ensureAudio();
  const i16 = new Int16Array(buf); if (!i16.length) return;
  const f32 = new Float32Array(i16.length);
  for (let i = 0; i < i16.length; i++) f32[i] = i16[i] / 32768;
  const ab = audioCtx.createBuffer(1, f32.length, 24000);
  ab.getChannelData(0).set(f32);
  const src = audioCtx.createBufferSource(); src.buffer = ab; src.connect(gain);
  const at = Math.max(audioCtx.currentTime + .015, nextAt);
  src.start(at); nextAt = at + ab.duration; sources.push(src);
  face.classList.add('talk');
  src.onended = () => { sources = sources.filter(x => x !== src);
    if (!sources.length) face.classList.remove('talk'); };
}

async function connect(force) {
  // Idempotent: never open a second socket while one is CONNECTING or OPEN.
  if (!force && ws && (ws.readyState === 0 || ws.readyState === 1)) return;
  if (ws) { try { ws._manualClose = true; ws.close(); } catch (e) {} ws = null; }
  ensureAudio();
  const wsProto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const params = new URLSearchParams({ 'device-id': 'android-' + CLIENT_ID.slice(0, 8),
                                       'client-id': CLIENT_ID });
  if (TOKEN) params.set('token', TOKEN);
  ws = new WebSocket(wsProto + '//' + location.host + '/xiaozhi/v1/?' + params);
  ws.binaryType = 'arraybuffer';

  ws.onopen = () => {
    document.getElementById('btnConn').textContent = '断开';
    document.getElementById('connDot').classList.add('on');
    document.getElementById('connText').textContent = '在线';
    ws.send(JSON.stringify({ type:'hello', version:1, transport:'websocket',
      features:{ mcp:true, mcp_20260728:true },
      audio_params:{ format:'pcm', sample_rate:16000, channels:1, frame_duration:60 } }));
    requestWakeLock();
  };

  ws.onmessage = async (ev) => {
    if (ev.data instanceof ArrayBuffer) { playPcm(ev.data); return; }
    const m = JSON.parse(ev.data);
    if (m.type === 'hello') {
      sid = m.session_id || '';
      setFace('happy'); toast('已连接，直接说话就行');
    } else if (m.type === 'stt') {
      subtitle.textContent = '你：' + m.text;
    } else if (m.type === 'llm') {
      setFace(m.emotion || 'neutral');
    } else if (m.type === 'tts') {
      if (m.state === 'sentence_start' && m.text) subtitle.textContent = m.text;
    } else if (m.type === 'alert') {
      setFace(m.emotion || 'surprised');
      subtitle.textContent = '【' + (m.status||'提醒') + '】' + (m.message||'');
      if (navigator.vibrate) navigator.vibrate([180,80,180]);
    } else if (m.type === 'mcp') {
      await onMcp(m.payload || {});
    }
  };

  ws.onclose = () => {
    document.getElementById('btnConn').textContent = '连接';
    document.getElementById('connDot').classList.remove('on');
    document.getElementById('connText').textContent = '未连接';
    setFace('neutral'); stopTalk();
    // Auto-reconnect while the tab stays visible.
    if (document.visibilityState === 'visible' && !ws._manualClose) {
      clearTimeout(window._reconn);
      window._reconn = setTimeout(() => { if (!(ws && ws.readyState === 1)) connect(); }, 2500);
    }
  };

  ws.onerror = () => { toast('连接失败，检查网关是否在线'); };
}

// Explicit user toggle for the 连接/断开 button.
function toggleConnect() {
  if (ws && (ws.readyState === 0 || ws.readyState === 1)) {
    try { ws._manualClose = true; ws.close(); } catch (e) {}
    ws = null;
    document.getElementById('btnConn').textContent = '连接';
    document.getElementById('connDot').classList.remove('on');
    document.getElementById('connText').textContent = '未连接';
    setFace('neutral'); stopTalk();
    return;
  }
  connect(true);
}

// ---- Reverse MCP served by the phone itself -------------------------------
const PHONE_TOOLS = [
  { name:'self.device.vibrate', description:'Vibrate the phone.',
    inputSchema:{ type:'object', properties:{ ms:{type:'integer'} } } },
  { name:'self.device.flashlight', description:'Toggle the phone flashlight.',
    inputSchema:{ type:'object', properties:{ on:{type:'boolean'} }, required:['on'] } },
  { name:'self.camera.take_photo', description:'Take a photo with the phone camera.',
    inputSchema:{ type:'object', properties:{ question:{type:'string'} }, required:['question'] } },
  { name:'self.get_device_status', description:'Get phone status.',
    inputSchema:{ type:'object', properties:{} } }
];

async function onMcp(rpc) {
  const id = rpc.id, method = rpc.method, p = rpc.params || {};
  const reply = (result) => { if (ws && ws.readyState === 1)
    ws.send(JSON.stringify({ session_id: sid, type:'mcp',
      payload:{ jsonrpc:'2.0', id, result } })); };

  if (method === 'server/discover') { reply({ resultType:'complete',
    supportedVersions:['2026-07-28','2024-11-05'],
    capabilities:{ tools:{}, extensions:{ 'me.xiaozhi/vision':{} } },
    ttlMs:60000, cacheScope:'private' }); return; }

  if (method === 'initialize') { reply({ protocolVersion:'2024-11-05',
    capabilities:{ tools:{} }, serverInfo:{ name:'dsh-android-companion', version:'0.1.0' } }); return; }

  if (method === 'tools/list') { reply({ resultType:'complete', tools: PHONE_TOOLS,
    ttlMs:60000, cacheScope:'private' }); return; }

  if (method === 'tools/call') {
    let text = 'true';
    if (p.name === 'self.get_device_status') {
      text = JSON.stringify({ online:true, wakeLock: !!wakeLock,
        battery: document.getElementById('batText').textContent });
    } else if (p.name === 'self.device.vibrate') {
      const ms = p.arguments?.ms || 300;
      if (navigator.vibrate) navigator.vibrate(ms);
      text = '{"ok":true}';
    } else if (p.name === 'self.device.flashlight') {
      text = JSON.stringify({ ok:false, reason:'flashlight requires installed app' });
    } else if (p.name === 'self.camera.take_photo') {
      const shot = await capture();
      if (shot.error) {
        // Browser policy: camera needs a real user gesture + a site-level allow,
        // so a remote MCP call cannot silently open the lens.
        reply({ resultType:'complete',
          content:[{ type:'text', text:
            '摄像头被浏览器安全策略拦住（' + shot.error + '）。请用户在手机页面上点一下「拍照」按钮并允许相机权限，之后我可以再读取刚拍到的那张图。' }],
          isError:true });
        return;
      }
      const blob = shot.blob;
      const ext = ((p._meta||{})['io.modelcontextprotocol/clientCapabilities']||{})
        .extensions?.['me.xiaozhi/vision'] || {};
      // Always stay same-origin: a cross-origin vision URL (e.g. 127.0.0.1 vs localhost)
      // is blocked by CORS and would surface as a bare "Failed to fetch".
      const sameOrigin = location.origin + '/xiaozhi/vision/explain';
      const url = (ext.url && ext.url.startsWith(location.origin)) ? ext.url : sameOrigin;
      const fd = new FormData();
      fd.append('question', p.arguments?.question || '画面里有什么？');
      fd.append('file', blob, 'phone.jpg');
      const h = { 'Device-Id':'android-'+CLIENT_ID.slice(0,8), 'Client-Id':CLIENT_ID };
      if (ext.token) h['Authorization'] = 'Bearer ' + ext.token;
      try { const r = await fetch(url, { method:'POST', headers:h, body:fd });
        text = await r.text(); } catch (e) { text = '照片上传失败: ' + e.message; }
    }
    reply({ resultType:'complete', content:[{ type:'text', text }], isError:false });
  }
}

// ---- mic ------------------------------------------------------------------
async function startTalk() {
  if (!ws || ws.readyState !== 1) { toast('请先点「连接」'); return; }
  stopAudio(); stopAudio();
  ws.send(JSON.stringify({ session_id:sid, type:'listen', state:'start', mode:'manual' }));
  try {
    micStream = await navigator.mediaDevices.getUserMedia({ audio:{
      channelCount:1, echoCancellation:true, noiseSuppression:true, autoGainControl:true }});
  } catch (e) { toast('麦克风打不开：' + e.message); return; }
  const ctx = new (window.AudioContext||window.webkitAudioContext)({ sampleRate:16000 });
  const src = ctx.createMediaStreamSource(micStream);
  const proc = ctx.createScriptProcessor(1024, 1, 1);
  src.connect(proc); proc.connect(ctx.destination);
  proc.onaudioprocess = (e) => {
    if (!ws || ws.readyState !== 1) return;
    const inp = e.inputBuffer.getChannelData(0);
    const pcm = new Int16Array(inp.length);
    for (let i = 0; i < inp.length; i++) {
      const s = Math.max(-1, Math.min(1, inp[i]));
      pcm[i] = s < 0 ? s * 32768 : s * 32767;
    }
    ws.send(pcm.buffer);
  };
  micProc = { ctx, proc, src };
  face.classList.add('listen'); setFace('listening');
  document.getElementById('btnTalk').classList.add('live');
  document.getElementById('btnTalk').textContent = '🔴 松开发送';
}

function stopTalk() {
  if (micProc) { try { micProc.proc.disconnect(); micProc.src.disconnect();
    micProc.ctx.close(); } catch (e) {} micProc = null; }
  if (micStream) { micStream.getTracks().forEach(t => t.stop()); micStream = null; }
  face.classList.remove('listen');
  document.getElementById('btnTalk').classList.remove('live');
  document.getElementById('btnTalk').textContent = '🎤 说话';
}

async function toggleTalk() {
  if (talkOn) {
    talkOn = false; stopTalk();
    if (ws && ws.readyState === 1)
      ws.send(JSON.stringify({ session_id:sid, type:'listen', state:'stop' }));
  } else {
    talkOn = true; await startTalk();
  }
}

// ---- camera ---------------------------------------------------------------
async function getCamStream() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    throw Object.assign(new Error('insecure-context'), { name: 'InsecureContext' });
  }
  const attempts = [
    // A desk companion stands facing the user: prefer the front camera first.
    { video: { facingMode: { ideal: 'user' }, width: { ideal: 1280 } } },
    { video: { facingMode: 'user' } },
    { video: { facingMode: 'environment' } },
    { video: true }
  ];
  let last = null;
  for (const c of attempts) {
    try { return await navigator.mediaDevices.getUserMedia(c); }
    catch (e) { last = e; }
  }
  throw last || new Error('camera-failed');
}

async function capture() {
  const v = document.getElementById('camVideo');
  const c = document.getElementById('camCanvas');
  const ctx = c.getContext('2d');
  let err = null;
  try {
    const stream = await getCamStream();
    v.srcObject = stream;
    // Wait until the sensor actually delivers a frame; a fixed timeout yields black frames.
    await new Promise((resolve) => {
      let done = false;
      const finish = () => { if (!done) { done = true; resolve(); } };
      v.onloadedmetadata = () => {
        const p = v.play();
        if (p && p.then) p.then(finish).catch(finish); else finish();
      };
      if (v.readyState >= 2 && v.videoWidth > 0) finish();
      setTimeout(finish, 2500);
    });
    ctx.drawImage(v, 0, 0, c.width, c.height);
    stream.getTracks().forEach(t => t.stop());
  } catch (e) {
    const why = e && (e.name || e.message) || 'unknown';
    err = why;
    ctx.fillStyle = '#121722'; ctx.fillRect(0, 0, c.width, c.height);
    ctx.fillStyle = '#8b9ac0'; ctx.font = 'bold 22px sans-serif';
    ctx.fillText('摄像头不可用: ' + why, 30, c.height / 2 - 12);
    ctx.font = '16px sans-serif';
    ctx.fillText(location.origin.includes('localhost')
      ? '请检查浏览器站点权限里的「相机」'
      : '需 HTTPS 或 localhost 安全上下文', 30, c.height / 2 + 22);
  }
  return { blob: await new Promise(r => c.toBlob(r, 'image/jpeg', 0.85)), error: err || null };
}

async function takePhoto() {
  toast('正在拍照…');
  const shot = await capture();
  if (shot.error) {
    toast('摄像头不可用：' + shot.error + '（请在浏览器站点设置里允许「相机」）', 4200);
    subtitle.textContent = '摄像头被拦住了：' + shot.error + '。请在浏览器的站点权限里允许相机，然后我再拍。';
    return;
  }
  const fd = new FormData();
  fd.append('question', '请用一句自然的口语描述画面里有什么');
  fd.append('file', shot.blob, 'phone.jpg');
  const h = { 'Device-Id':'android-'+CLIENT_ID.slice(0,8), 'Client-Id':CLIENT_ID };
  if (TOKEN) h['Authorization'] = 'Bearer ' + TOKEN;
  try {
    const r = await fetch(location.origin + '/xiaozhi/vision/explain',
      { method:'POST', headers:h, body:fd });
    const j = await r.json();
    subtitle.textContent = j.response || j.text || '（没有返回内容）';
    setFace('surprised');
    if (navigator.vibrate) navigator.vibrate(120);
  } catch (e) { toast('视觉接口失败：' + e.message); }
}

// ---- wake lock / battery --------------------------------------------------
async function requestWakeLock() {
  try { if ('wakeLock' in navigator) { wakeLock = await navigator.wakeLock.request('screen');
    wakeLock.addEventListener('release', () => { wakeLock = null; }); } } catch (e) {}
}
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible' && ws && ws.readyState === 1) requestWakeLock();
});

if (navigator.getBattery) {
  navigator.getBattery().then(b => {
    const upd = () => document.getElementById('batText').textContent =
      Math.round(b.level * 100) + '%' + (b.charging ? ' ⚡' : '');
    upd(); b.addEventListener('levelchange', upd); b.addEventListener('chargingchange', upd);
  }).catch(() => {});
}

setFace('neutral');
// Desk companion should come online on its own.
if (TOKEN) setTimeout(() => connect(), 300);
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible' && !(ws && ws.readyState === 1)) connect();
});
</script>
</body>
</html>
"""
