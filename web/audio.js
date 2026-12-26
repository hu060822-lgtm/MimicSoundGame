// 時間、播放與錄音。所有東西都以 AudioContext 的時鐘為準，影片畫面跟著它走。
let ctx;
export function audio() {
  if (!ctx) ctx = new (window.AudioContext || window.webkitAudioContext)({ latencyHint: 'interactive' });
  return ctx;
}
// 瀏覽器要求聲音必須由點擊啟動，所以每次點擊都順便喚醒
addEventListener('pointerdown', () => { if (audio().state !== 'running') audio().resume(); }, { capture: true });
addEventListener('keydown', () => { if (audio().state !== 'running') audio().resume(); }, { capture: true });

const buffers = new Map();
export function loadSound(url, headers) {
  if (!buffers.has(url)) {
    if (buffers.size > 12) buffers.delete(buffers.keys().next().value);
    const p = fetch(url, { headers }).then((r) => { if (!r.ok) throw new Error(r.status); return r.arrayBuffer(); }).then((b) => audio().decodeAudioData(b));
    p.catch(() => buffers.delete(url));
    buffers.set(url, p);
  }
  return buffers.get(url);
}

// 在 ctx 時間 at 從第 from 秒開始播。回傳 { stop, time }
export function play({ video, sounds = [], at = audio().currentTime + 0.12, from = 0, to = Infinity, onTime, onEnd }) {
  const c = audio();
  const gain = c.createGain();
  gain.connect(c.destination);
  const nodes = sounds.map((b) => {
    const n = c.createBufferSource();
    n.buffer = b; n.connect(gain);
    const late = Math.max(0, c.currentTime - at);
    if (from + late < b.duration) n.start(Math.max(at, c.currentTime), from + late);
    return n;
  });
  let raf, alive = true, lastSeek = 0;
  video.muted = true;
  video.pause();
  video.currentTime = from;
  const time = () => c.currentTime - at + from;
  const tick = () => {
    if (!alive) return;
    const t = time();
    onTime?.(Math.max(from, t), t < from ? from - t : 0);
    if (t >= to) { stop(); onEnd?.(); return; }
    if (t >= from) {
      if (video.paused && !video.ended && t < video.duration - 0.05) video.play().catch(() => {});
      const drift = video.currentTime - t;
      if (Math.abs(drift) > 0.18 && !video.seeking && performance.now() - lastSeek > 700) { video.currentTime = Math.min(t + 0.04, video.duration || t); lastSeek = performance.now(); }
      video.playbackRate = Math.abs(drift) > 0.03 && Math.abs(drift) <= 0.18 ? (drift > 0 ? 0.94 : 1.06) : 1;
    }
    raf = requestAnimationFrame(tick);
  };
  const stop = () => {
    if (!alive) return;
    alive = false;
    cancelAnimationFrame(raf);
    nodes.forEach((n) => { try { n.stop(); } catch {} });
    gain.disconnect();
    video.pause(); video.playbackRate = 1;
  };
  raf = requestAnimationFrame(tick);
  return { stop, time };
}

const WORKLET = `registerProcessor('tap', class extends AudioWorkletProcessor {
  constructor() { super(); this.buf = new Float32Array(2048); this.n = 0; }
  process([input]) {
    const x = input[0];
    if (!this.n) this.t = currentTime;
    if (x) this.buf.set(x, this.n); else this.buf.fill(0, this.n, this.n + 128);
    this.n += 128;
    if (this.n === 2048) { this.port.postMessage([this.t, this.buf.slice()]); this.n = 0; }
    return true;
  }
});`;
let workletReady;

// 開麥克風。headphones=true 時會關掉回音消除，聲音比較自然。
export async function openMic(headphones) {
  if (!navigator.mediaDevices?.getUserMedia) throw new Error('insecure');
  const c = audio();
  await c.resume();
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: !headphones, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
  workletReady ??= c.audioWorklet.addModule(URL.createObjectURL(new Blob([WORKLET], { type: 'text/javascript' })));
  await workletReady;
  const src = c.createMediaStreamSource(stream), node = new AudioWorkletNode(c, 'tap', { numberOfOutputs: 1, channelCount: 1, channelCountMode: 'explicit' });
  const silent = c.createGain();
  silent.gain.value = 0;
  src.connect(node); node.connect(silent); silent.connect(c.destination);
  const latency = stream.getAudioTracks()[0].getSettings().latency || 0;
  let level = 0, job;
  node.port.onmessage = ({ data: [t, x] }) => {
    let s = 0;
    for (const v of x) s += v * v;
    level = Math.max(level * 0.8, Math.min(1, Math.sqrt(s / x.length) * 5));
    if (!job) return;
    // 依時間戳記放進正確的位置，影片第 0 秒就是錄音第 0 秒
    const off = Math.round((t - latency - job.at) * c.sampleRate);
    for (let i = Math.max(0, -off); i < x.length && off + i < job.out.length; i++) job.out[off + i] = x[i];
    if (off + x.length >= job.out.length) { const j = job; job = null; j.resolve(j.out); }
  };
  return {
    level: () => level,
    record: (at, seconds) => new Promise((resolve) => { job = { at, resolve, out: new Float32Array(Math.ceil(seconds * c.sampleRate)) }; }),
    close: () => { job = null; node.port.onmessage = null; stream.getTracks().forEach((t) => t.stop()); src.disconnect(); node.disconnect(); silent.disconnect(); },
  };
}

export function toBuffer(samples) {
  const b = audio().createBuffer(1, samples.length, audio().sampleRate);
  b.copyToChannel(samples, 0);
  return b;
}

export async function toWav(samples) {
  const RATE = 24000, off = new OfflineAudioContext(1, Math.ceil(samples.length / audio().sampleRate * RATE), RATE), n = off.createBufferSource();
  n.buffer = toBuffer(samples); n.connect(off.destination); n.start();
  const x = (await off.startRendering()).getChannelData(0), v = new DataView(new ArrayBuffer(44 + x.length * 2));
  const str = (o, s) => [...s].forEach((ch, i) => v.setUint8(o + i, ch.charCodeAt(0)));
  str(0, 'RIFF'); v.setUint32(4, 36 + x.length * 2, true); str(8, 'WAVEfmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, RATE, true); v.setUint32(28, RATE * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true); str(36, 'data'); v.setUint32(40, x.length * 2, true);
  for (let i = 0; i < x.length; i++) v.setInt16(44 + i * 2, Math.max(-1, Math.min(1, x[i])) * 32767, true);
  return new Blob([v], { type: 'audio/wav' });
}
