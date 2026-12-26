import { h } from './dom.js';
import { band } from './band.js';
import { audio, loadSound, openMic, play, toBuffer, toWav } from './audio.js';

const app = document.getElementById('app'), overlay = document.getElementById('overlay'), toastEl = document.getElementById('toast');
const store = { get: (k) => { try { return localStorage.getItem(k); } catch { return null; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch {} } };
const token = store.get('token') || Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, '0')).join('');
store.set('token', token);

let S, me, ws, view, code, retry = 0, closed = false, offset = 0, bestRtt = Infinity;
const send = (type, more = {}) => ws?.readyState === 1 && ws.send(JSON.stringify({ type, ...more }));
const serverNow = () => Date.now() / 1000 + offset;
const ctxAt = (server) => audio().currentTime + (server - serverNow());
const isHost = () => S.host === me;
const player = (id) => S.players.find((p) => p.id === id);
const nameOf = (id) => player(id)?.name ?? '離開的人';
const clip = () => S.clips.find((c) => c.id === S.clip);
const media = (c, file) => `/media/${S.code}/${c.id}/${file}`;
const myRoles = () => Object.keys(S.claims).filter((r) => S.claims[r] === me);
const rolesOf = (id) => clip().roles.filter((r) => S.claims[r.id] === id);
const mmss = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

let toastTimer;
function toast(text) {
  toastEl.textContent = text; toastEl.classList.add('on');
  clearTimeout(toastTimer); toastTimer = setTimeout(() => toastEl.classList.remove('on'), 4200);
}
async function api(path, options = {}) {
  const r = await fetch(`/api/rooms${path}`, { method: 'POST', ...options, headers: { 'X-Token': token, ...options.headers } }).catch(() => null);
  if (!r) throw new Error('連不到伺服器，檢查一下網路。');
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}

// ---------- 首頁 ----------

const SAMPLE = { duration: 16, roles: [{ id: 'a', name: '你', color: '#d9a640' }, { id: 'b', name: '朋友', color: '#7fa8dc' }, { id: 'c', name: '另一個朋友', color: '#d4566a' }], lines: [
  { role: 'a', start: 0.6, end: 3, text: '丟一段影片進來' }, { role: 'b', start: 3.4, end: 6, text: '遊戲會把人聲拿掉' }, { role: 'c', start: 6.4, end: 9, text: '一人搶一個角色' },
  { role: 'a', start: 9.4, end: 12.2, text: '誰也聽不到誰，一起錄' }, { role: 'b', start: 12.6, end: 15.2, text: '然後全房間公開處刑' }] };

function home(prefill = '') {
  closed = true; ws?.close(); view?.unmount?.(); view = null; S = null; overlay.replaceChildren();
  const name = h('input', { id: 'name', maxlength: '12', autocomplete: 'nickname', value: store.get('name') || '' });
  const join = h('input', { id: 'code', maxlength: '4', autocomplete: 'off', autocapitalize: 'characters', value: prefill, oninput: () => { join.value = join.value.toUpperCase().replace(/[^A-Z]/g, ''); } });
  const named = () => { if (name.value.trim()) { store.set('name', name.value.trim()); return true; } toast('先取個名字，大家才知道是誰在亂配。'); name.focus(); return false; };
  const enter = async (e) => { e.preventDefault(); if (!named()) return; if (join.value.length !== 4) { toast('房號是 4 個英文字母。'); join.focus(); return; }
    try { await api(`/${join.value}`, { method: 'GET' }); connect(join.value); } catch (x) { toast(x.message); } };
  const create = async () => { if (!named()) return; try { connect((await api('')).code); } catch (x) { toast(x.message); } };
  const demo = band(SAMPLE);
  app.replaceChildren(h('main', { class: 'home' },
    h('img', { class: 'light', src: '/static/ornament/rose.svg', alt: '' }), h('div', { class: 'window' }, h('img', { src: '/static/ornament/rose.svg', alt: '' }), h('h1', {}, '亂配')), demo,
    h('form', { class: 'home-form', onsubmit: enter },
      h('div', { class: 'field' }, h('label', { for: 'name' }, '你的名字'), name),
      prefill ? null : h('button', { type: 'button', class: 'primary big', onclick: create }, '開一個房間'),
      h('div', { class: 'field code-field' }, h('label', { for: 'code' }, prefill ? '房號' : '或輸入朋友的房號'), h('div', { class: 'row' }, join, h('button', { class: prefill ? 'primary' : '' }, '加入房間'))))));
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches, t0 = performance.now();
  (function run() { if (!demo.isConnected) return; demo.at(still ? 0.6 : ((performance.now() - t0) / 1000) % 17 - 0.6); if (!still) requestAnimationFrame(run); })();
}

// ---------- 連線 ----------

function connect(c) {
  code = c; closed = false; bestRtt = Infinity;
  history.replaceState(null, '', `/r/${c}`);
  const sock = ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/${c}?token=${token}`);
  let pinger;
  const ping = () => sock.readyState === 1 && sock.send(JSON.stringify({ type: 'ping', t: Date.now() / 1000 }));
  sock.onopen = () => { retry = 0; sock.send(JSON.stringify({ name: store.get('name') })); for (let i = 0; i < 5; i++) setTimeout(ping, i * 150); pinger = setInterval(ping, 10000); };
  sock.onmessage = ({ data }) => {
    const m = JSON.parse(data), now = Date.now() / 1000;
    if (m.type === 'pong') { const rtt = now - m.t; if (rtt <= bestRtt * 1.2) { bestRtt = Math.min(rtt, bestRtt); offset = m.now + rtt / 2 - now; } }
    else if (m.type === 'you') me = m.id;
    else if (m.type === 'state') { if (bestRtt === Infinity) offset = m.now - now; S = m; render(); }
    else if (m.type === 'taps') { if (S.duel) S.duel.taps = m.taps; view?.duel?.taps(); }
    else if (m.type === 'react') floatEmoji(m.emoji, m.who);
    else if (m.type === 'error') toast(m.text);
    else if (m.type === 'fatal') { home(); toast(m.text); }
  };
  sock.onclose = async () => {
    clearInterval(pinger);
    if (closed || ws !== sock) return;
    toast('斷線了，正在重新連線。');
    const r = await fetch(`/api/rooms/${c}`).catch(() => null);
    if (r?.status === 404) { history.replaceState(null, '', '/'); home(); toast('這個房間已經關閉了。'); return; }
    setTimeout(() => ws === sock && !closed && connect(c), Math.min(8000, 600 * 2 ** retry++));
  };
}

// ---------- 外框 ----------

async function share() {
  const url = `${location.origin}/r/${S.code}`;
  try { if (navigator.share) await navigator.share({ title: '亂配', text: `來配音，房號 ${S.code}`, url }); else { await navigator.clipboard.writeText(url); toast('連結已複製，貼給朋友就能加入。'); } }
  catch (e) { if (e.name !== 'AbortError') toast(`把這個網址傳給朋友：${url}`); }
}
function people() {
  return h('ul', { class: 'people' }, S.players.map((p) => h('li', { class: p.connected ? '' : 'off' }, p.name, p.id === S.host && h('small', {}, '房主'), p.score > 0 && h('small', { class: 'score' }, `${p.score} 勝`))));
}

const VIEWS = {};
function render() {
  const key = S.phase + (S.phase === 'lobby' ? '' : S.round);
  if (!view || view.key !== key || !app.querySelector('.room')) {
    view?.unmount?.();
    const main = h('main', { class: `room ${S.phase}` }), bar = h('header', { class: 'top' });
    app.replaceChildren(bar, main);
    view = VIEWS[S.phase](main);
    Object.assign(view, { key, bar });
    scrollTo(0, 0);
  }
  view.bar.replaceChildren(h('button', { class: 'code', onclick: share, 'aria-label': `房號 ${S.code}，分享給朋友` }, h('span', {}, S.code), '邀請朋友'), people());
  view.update();
  duelOverlay();
}

// 影片＋字幕帶。所有階段共用
const ornaments = () => ['tl', 'tr', 'bl', 'br', 'crest'].map((c) => h('i', { class: `orn ${c}`, 'aria-hidden': 'true' }));
function stage(mine, curtained) {
  const c = clip();
  const video = h('video', { playsinline: true, muted: true, preload: 'auto', src: media(c, 'video.mp4'), poster: media(c, 'poster.jpg') });
  const strip = band(c, mine), count = h('div', { class: 'count' }), tag = h('div', { class: 'osd' }), fly = h('div', { class: 'fly' }), curtain = curtained && h('div', { class: 'curtain', 'aria-hidden': 'true' }, h('i'), h('i'));
  const screen = h('div', { class: 'screen', style: { 'aspect-ratio': `${c.width}/${c.height}` } }, video, curtain, tag, count, fly);
  const el = h('section', { class: 'stage' }, h('div', { class: 'frame', style: { '--ar': c.width / c.height } }, screen, ornaments()), strip);
  let running;
  const st = {
    el, video, tag, screen,
    async start({ sounds = [], ...o }) {
      st.stop();
      const mineRun = running = { stop() { this.dead = true; } };
      const loaded = await Promise.all(sounds).catch(() => { toast('聲音載入失敗，重新整理試試。'); return []; });
      if (mineRun.dead) return;
      running = play({ to: c.duration, ...o, video, sounds: loaded, at: typeof o.at === 'function' ? o.at() : o.at,
        onTime: (t, wait) => { strip.at(wait ? t - wait : t); const n = wait > 0.12 ? String(Math.min(3, Math.ceil(wait))) : ''; if (count.textContent !== n) count.textContent = n; if (curtain && wait < 1.6) curtain.classList.add('open'); o.onTime?.(t); } });
    },
    stop() { running?.stop(); running = null; count.textContent = ''; },
    seek(t) { st.stop(); video.currentTime = t; strip.at(t); },
  };
  return st;
}

// ---------- 大廳 ----------

let importOpen = false;
function importer() {
  const start = h('input', { id: 'from', inputmode: 'numeric', placeholder: '0:00', autocomplete: 'off' }), len = h('input', { id: 'len', type: 'number', min: '3', max: '90', value: '60', inputmode: 'numeric' });
  const people = h('select', { id: 'people' }, h('option', { value: '' }, '讓遊戲自己猜'), [1, 2, 3, 4, 5, 6].map((n) => h('option', { value: n }, `${n} 個人`)));
  const url = h('input', { id: 'yt', type: 'url', inputmode: 'url', autocomplete: 'off' }), prog = h('div', { class: 'upload', hidden: true });
  const range = () => {
    const p = start.value.trim().split(':').map(Number);
    if (p.some((x) => !(x >= 0))) throw new Error('開始時間請寫成 1:23 或秒數。');
    return { start: p.reduce((a, b) => a * 60 + b, 0), length: Math.min(90, Math.max(3, +len.value || 60)), people: people.value };
  };
  const file = h('input', { type: 'file', accept: 'video/*', id: 'file', class: 'sr', onchange: () => {
    const f = file.files[0]; file.value = '';
    if (!f) return;
    if (f.size > 300 * 1024 * 1024) return toast('檔案太大，上限 300 MB。');
    let r; try { r = range(); } catch (e) { return toast(e.message); }
    const x = new XMLHttpRequest();
    x.open('POST', `/api/rooms/${S.code}/import?${new URLSearchParams({ name: f.name, ...r })}`);
    x.setRequestHeader('X-Token', token);
    prog.hidden = false; prog.textContent = '上傳中 0%';
    x.upload.onprogress = (e) => { prog.textContent = `上傳中 ${Math.round(e.loaded / e.total * 100)}%`; prog.style.setProperty('--p', e.loaded / e.total); };
    x.onloadend = () => { prog.hidden = true; if (x.status !== 200) toast(x.status === 413 ? '檔案太大。公開網址一次最多收 100 MB，先把影片剪短再上傳。' : x.responseText || '上傳中斷，請再試一次。'); };
    x.send(f);
  } });
  const link = async (e) => { e.preventDefault(); if (!url.value.trim()) { toast('先貼上 YouTube 連結。'); return url.focus(); }
    try { await api(`/${S.code}/import-link`, { body: JSON.stringify({ url: url.value, ...range() }), headers: { 'Content-Type': 'application/json' } }); url.value = ''; } catch (x) { toast(x.message); } };
  return h('section', { class: 'importer' },
    h('div', { class: 'field people' }, h('label', { for: 'people' }, '影片裡有幾個人講話？選了會分得更準'), people),
    file, h('label', { for: 'file', class: 'button primary big', tabindex: '0', role: 'button', onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); file.click(); } } }, '從手機或電腦選影片'), prog,
    h('form', { onsubmit: link }, h('label', { for: 'yt' }, 'YouTube 或 Shorts 連結'), h('div', { class: 'row' }, url, h('button', {}, '匯入連結'))),
    h('details', { open: importOpen, ontoggle: (e) => { importOpen = e.target.open; } }, h('summary', {}, '只取影片的其中一段'),
      h('div', { class: 'row range' }, h('div', { class: 'field' }, h('label', { for: 'from' }, '從幾分幾秒開始'), start), h('div', { class: 'field' }, h('label', { for: 'len' }, '取幾秒（最多 90）'), len))));
}

VIEWS.lobby = (main) => {
  const left = h('div', { class: 'col' }), list = h('ul', { class: 'clips' }), foot = h('section', { class: 'go' }), right = h('div', { class: 'col side' }, importer(), list, foot);
  let st, shown, editing = null, sig;
  main.append(left, right);
  const canEdit = (c) => c.owner === me || isHost();
  const preview = (file) => st.start({ sounds: [loadSound(media(clip(), file))] });
  const paint = () => {
    const c = clip();
    const next = c ? JSON.stringify([c.id, c.lines, c.roles, c.title, canEdit(c)]) : '';
    if (editing) { if (c && editing.id === c.id) editing.sync(c); if (S.clips.some((x) => x.id === editing.id)) return; editing = null; }
    if (next === sig && shown) return;
    sig = next; shown = true; st?.stop(); st = null;
    if (!c) { left.replaceChildren(h('div', { class: 'closed' }, h('h2', {}, '還沒有影片'), h('p', {}, '匯入一段 90 秒以內、有人講話的影片。遊戲會讀字幕、聽台詞、分好角色，你們選角時它再把人聲拿掉。'))); return; }
    st = stage();
    left.replaceChildren(st.el, h('section', { class: 'about' }, h('h2', {}, c.title),
      h('p', {}, `${mmss(c.duration)}，${c.roles.length} 個角色，${c.lines.length} 句台詞。`, c.lines.length === 0 ? '沒有抓到台詞，可以自己加，或直接自由發揮。' : ''),
      h('div', { class: 'row wrap' }, h('button', { onclick: () => preview('original.mp3') }, '看原片'), h('button', { onclick: () => clip().backing < 1 ? toast('還在拿掉人聲，等一下再聽。') : preview('backing.mp3') }, '看消音版'), h('button', { onclick: () => st.stop() }, '停止'),
        canEdit(c) && h('button', { onclick: () => { st.stop(); editing = editor(c, left, () => { editing = null; shown = false; paint(); }); } }, '校對台詞與角色'))));
  };
  return {
    update() {
      list.replaceChildren(...S.clips.map((c) => h('li', { class: `${c.id === S.clip ? 'on' : ''} ${c.status}` },
        h('button', { class: 'pick', disabled: c.status !== 'ready' || !isHost(), 'aria-pressed': String(c.id === S.clip), onclick: () => { editing = null; shown = false; send('pick', { clip: c.id }); } },
          c.status === 'ready' ? h('img', { src: media(c, 'poster.jpg'), alt: '' }) : h('span', { class: 'thumb' }),
          h('span', {}, h('strong', {}, c.title), h('small', {}, c.status === 'ready' ? `${nameOf(c.owner)} 匯入，${c.roles.length} 個角色${c.backing < 1 ? `，去人聲 ${Math.round(c.backing * 100)}%` : ''}` : c.status === 'failed' ? c.error : c.progress))),
        c.status === 'analyzing' ? h('div', { class: 'meter', style: { '--p': c.ratio } }) : (c.owner === me || isHost()) && h('button', { class: 'quiet', 'aria-label': `刪除 ${c.title}`, onclick: () => send('drop', { clip: c.id }) }, '刪除'))));
      const mode = (id, title, text) => h('label', { class: `mode ${S.mode === id ? 'on' : ''}` }, h('input', { type: 'radio', name: 'mode', checked: S.mode === id, disabled: !isHost(), onchange: () => send('mode', { mode: id }) }), h('strong', {}, title), h('span', {}, text));
      foot.replaceChildren(h('fieldset', {}, h('legend', {}, '錄音方式'), mode('blind', '全員盲錄', '大家同時錄，首映前誰也聽不到誰。'), mode('turns', '輪流錄音', '一個一個來，後面的人可以接前面的話。')),
        isHost() ? h('button', { class: 'primary big', disabled: !clip(), onclick: () => send('cast') }, '開始選角') : h('p', { class: 'wait' }, `等 ${nameOf(S.host)} 開始。你也可以匯入影片。`),
        S.gallery.length ? gallery() : '');
      paint();
    },
    unmount() { st?.stop(); editing?.close(); },
  };
};
function gallery() {
  return h('section', { class: 'gallery' }, h('h3', {}, '這個房間的作品'), h('ul', {}, S.gallery.map((g) => h('li', {}, h('a', { href: `${g.video}?download`, download: `亂配-${g.round}.mp4` }, `下載第 ${g.round} 回合：${g.title}`)))));
}

// ---------- 校對 ----------

function editor(c, root, done) {
  const st = stage(); let roles = structuredClone(c.roles), lines = structuredClone(c.lines), now = 0, last = JSON.stringify([c.roles, c.lines]), stopAt;
  const rolesEl = h('div', { class: 'edit-roles' }), linesEl = h('ol', { class: 'edit-lines' }), title = h('input', { id: 'title', maxlength: '40', value: c.title });
  const orig = () => loadSound(media(c, 'original.mp3'));
  const hear = (l) => st.start({ sounds: [orig()], from: Math.max(0, l.start - 0.15), to: Math.min(c.duration, l.end + 0.15), onTime: (t) => { now = t; } });
  const num = (l, k, label) => h('input', { type: 'number', step: '0.1', min: '0', max: String(c.duration), value: l[k].toFixed(1), 'aria-label': label, onchange: (e) => { l[k] = Math.min(c.duration, Math.max(0, +e.target.value || 0)); if (l.end < l.start + 0.2) l.end = l.start + 0.2; } });
  const paintLines = () => linesEl.replaceChildren(...lines.map((l) => {
    const color = () => roles.find((r) => r.id === l.role)?.color;
    const li = h('li', { style: { '--c': color() } },
      h('button', { class: 'hear', 'aria-label': `聽這一句：${l.text}`, onclick: () => hear(l) }, '聽'),
      h('select', { 'aria-label': '誰講的', onchange: (e) => { l.role = e.target.value; li.style.setProperty('--c', color()); } }, roles.map((r) => h('option', { value: r.id, selected: r.id === l.role }, r.name))),
      h('textarea', { rows: '1', maxlength: '80', 'aria-label': '台詞', oninput: (e) => { l.text = e.target.value.replace(/\n/g, ''); } }, l.text),
      h('div', { class: 'times' }, num(l, 'start', '開始秒數'), '到', num(l, 'end', '結束秒數'), '秒', h('button', { class: 'quiet', onclick: () => { lines = lines.filter((x) => x !== l); paintLines(); } }, '刪除這句')));
    return li;
  }));
  const paintRoles = () => rolesEl.replaceChildren(...roles.map((r) => h('label', { class: 'edit-role', style: { '--c': r.color } }, h('span', { class: 'sr' }, '角色名字'), h('input', { maxlength: '10', value: r.name, onchange: (e) => { r.name = e.target.value.trim() || r.name; paintLines(); } }))));
  const save = () => send('edit', { clip: c.id, roles, lines, title: title.value });
  const recount = (n) => { save(); send('recount', { clip: c.id, count: n }); };
  const paint = () => { paintRoles(); paintLines(); count.replaceChildren('角色數量', h('button', { 'aria-label': '少一個角色', disabled: roles.length <= 1, onclick: () => recount(roles.length - 1) }, '−'), h('output', {}, String(roles.length)), h('button', { 'aria-label': '多一個角色', disabled: roles.length >= Math.min(6, lines.length), onclick: () => recount(roles.length + 1) }, '＋')); };
  const count = h('div', { class: 'stepper' });
  const add = () => { const t = Math.min(c.duration - 0.5, now); lines.push({ id: `n${Date.now().toString(36)}`, role: roles[0].id, start: t, end: Math.min(c.duration, t + 2), text: '新的一句' }); lines.sort((a, b) => a.start - b.start); paintLines(); };
  root.replaceChildren(st.el, h('section', { class: 'editor' },
    h('div', { class: 'row wrap' }, h('button', { onclick: () => st.start({ sounds: [orig()], from: now >= c.duration - 0.3 ? 0 : now, onTime: (t) => { now = t; } }) }, '播放'), h('button', { onclick: () => st.stop() }, '暫停'), h('button', { onclick: () => { now = 0; st.seek(0); } }, '回到開頭')),
    h('div', { class: 'field' }, h('label', { for: 'title' }, '片名'), title),
    h('h3', {}, '角色'), h('p', { class: 'hint' }, '遊戲靠聲音分角色。人數不對就調整，會重新分配所有台詞。'), count, rolesEl,
    h('h3', {}, '台詞'), linesEl, h('button', { onclick: add }, '在目前的畫面加一句'),
    h('div', { class: 'row sticky' }, h('button', { class: 'primary', onclick: () => { save(); st.stop(); done(); } }, '儲存台詞'), h('button', { onclick: () => { st.stop(); done(); } }, '不改了'))));
  paint(); scrollTo(0, 0);
  return { id: c.id, close: () => st.stop(), sync(n) { const s = JSON.stringify([n.roles, n.lines]); if (s === last) return; last = s; roles = structuredClone(n.roles); lines = structuredClone(n.lines); paint(); } };
}

// ---------- 選角 ----------

VIEWS.casting = (main) => {
  const st = stage(), list = h('ul', { class: 'cast' }), foot = h('section', { class: 'go' });
  main.append(h('div', { class: 'col' }, st.el, h('div', { class: 'row wrap' }, h('button', { onclick: () => st.start({ sounds: [loadSound(media(clip(), 'original.mp3'))] }) }, '看原片'), h('button', { onclick: () => st.stop() }, '停止'))),
    h('div', { class: 'col side' }, h('h2', {}, '你要配誰？'), h('p', { class: 'hint' }, '點有人的角色會開打，贏的人留下。'), list, foot));
  return {
    update() {
      list.replaceChildren(...clip().roles.map((r) => {
        const who = S.claims[r.id], lock = S.locked.includes(r.id), mine = who === me, ls = clip().lines.filter((l) => l.role === r.id);
        return h('li', { style: { '--c': r.color }, class: who ? 'taken' : '' }, h('div', {}, h('strong', {}, r.name), h('span', {}, ls.length ? `${ls.length} 句，第一句「${ls[0].text}」` : '沒有台詞，自由發揮'), who && h('em', {}, mine ? '你' : nameOf(who), lock ? '（決鬥贏來的）' : '')),
          !(lock && !mine) && h('button', { class: who ? '' : 'primary', disabled: !!S.duel || (lock && mine), onclick: () => { audio(); send('claim', { role: r.id }); } }, mine ? (lock ? '守住了' : '放棄') : who ? `跟 ${nameOf(who)} 搶` : '我要配'));
      }));
      const left = clip().roles.filter((r) => !S.claims[r.id]).length;
      foot.replaceChildren(left ? h('p', { class: 'hint' }, `還有 ${left} 個角色沒人選，開錄時會自動分配。`) : '',
        isHost() ? h('button', { class: 'primary big', disabled: !!S.duel || clip().backing < 1, onclick: () => send('record') }, clip().backing < 1 ? `正在拿掉人聲 ${Math.round(clip().backing * 100)}%` : S.mode === 'blind' ? '進錄音室，全員盲錄' : '進錄音室，輪流錄') : h('p', { class: 'wait' }, `選好了就等 ${nameOf(S.host)} 開錄。`),
        isHost() && h('button', { class: 'quiet', onclick: () => send('next') }, '回大廳換影片') || '');
    },
    unmount() { st.stop(); },
  };
};

// ---------- 角色對決 ----------

let duelKey = null;
function duelOverlay() {
  const d = S.duel;
  if (!d) { if (duelKey) { overlay.replaceChildren(); duelKey = null; } view.duel = null; return; }
  const key = `${d.role}${d.start}`;
  if (duelKey !== key) {
    duelKey = key;
    const role = clip().roles.find((r) => r.id === d.role), fighter = me === d.a || me === d.b;
    const bar = h('div', { class: 'tug' }, h('i')), head = h('p', { class: 'duel-count', 'aria-live': 'polite' }), a = h('b'), b = h('b');
    let pending = 0, mine = 0;
    const hit = (e) => { e.preventDefault(); if (e.repeat) return; const t = serverNow(); if (S.duel?.winner || t < d.start || t > d.end) return; pending++; mine++; btn.classList.remove('hit'); void btn.offsetWidth; btn.classList.add('hit'); };
    const btn = h('button', { class: 'smash', onpointerdown: hit, onkeydown: (e) => (e.key === ' ' || e.key === 'Enter') && hit(e) }, '狂按！');
    overlay.replaceChildren(h('div', { class: 'duel', role: 'dialog', 'aria-modal': 'true', 'aria-label': '角色對決', style: { '--c': role.color } }, h('h2', {}, `搶「${role.name}」`), head,
      h('div', { class: 'versus' }, h('span', {}, nameOf(d.a), a), bar, h('span', {}, nameOf(d.b), b)), fighter ? btn : h('p', {}, '你是觀眾，負責叫囂。')));
    btn.focus?.();
    const live = {
      taps() { const x = S.duel?.taps; if (!x) return; a.textContent = x[d.a]; b.textContent = x[d.b]; bar.style.setProperty('--p', (x[d.a] + 4) / (x[d.a] + x[d.b] + 8)); },
      key,
    };
    view.duel = live; live.taps();
    const loop = setInterval(() => {
      if (duelKey !== key) return clearInterval(loop);
      if (pending) { send('tap', { n: Math.min(10, pending) }); pending = 0; }
      const t = serverNow(), w = S.duel?.winner;
      head.textContent = w ? (S.duel.coin ? `平手，抽籤決定：${nameOf(w)}` : `${nameOf(w)} 拿下這個角色`) : t < d.start ? `準備 ${Math.min(3, Math.ceil(d.start - t))}` : t < d.end ? `剩 ${Math.ceil(d.end - t)} 秒` : '算分中';
      btn.disabled = !!w || t < d.start || t > d.end;
    }, 90);
  } else if (view.duel) view.duel.taps();
}

// ---------- 錄音 ----------

VIEWS.recording = (main) => {
  const c = clip(), mine = myRoles(), st = stage(mine.length ? mine : null), panel = h('div', { class: 'col side booth' });
  main.append(h('div', { class: 'col' }, st.el), panel);
  let mic, phones = store.get('phones') === '1', rolled = null, draft = null, status = 'idle', sig, wake, meterRaf;
  const say = (roles) => roles.map((r) => r.name).join('、');
  const previous = () => S.mode === 'turns' ? S.rec.done.map((id) => loadSound(`/api/rooms/${S.code}/take/${id}?r=${S.round}`, { 'X-Token': token })) : [];
  const backing = () => loadSound(media(c, 'backing.mp3'));
  const micOn = async () => {
    if (mic) return true;
    try { mic = await openMic(phones); } catch (e) {
      toast(e.message === 'insecure' ? '瀏覽器只允許在 https 網址使用麥克風。' : e.name === 'NotFoundError' ? '找不到麥克風，插上之後再試一次。' : '麥克風被擋住了。到瀏覽器的網站設定允許麥克風，再按一次。');
      return false;
    }
    try { wake = await navigator.wakeLock?.request('screen'); } catch {}
    return true;
  };
  const micOff = () => { mic?.close(); mic = null; wake?.release?.(); wake = null; };
  const ready = async () => { st.stop(); if (await micOn()) { draft = null; status = 'idle'; sig = null; send('ready'); } };
  const upload = async (samples) => {
    status = 'sending'; sig = null; paint();
    const body = await toWav(samples);
    for (let i = 0; ; i++) {
      try { await api(`/${S.code}/take`, { body }); status = 'sent'; micOff(); break; }
      catch (e) { if (i >= 2 || S.phase !== 'recording') { toast(e.message); status = 'failed'; break; } await new Promise((r) => setTimeout(r, 1200)); }
    }
    sig = null; if (S.phase === 'recording') paint();
  };
  const roll = async () => {
    const at = ctxAt(S.rec.roll), active = S.mode === 'blind' ? mine.length && !S.rec.skipped.includes(me) : currentTurn() === me;
    st.tag.textContent = active ? '錄音中' : ''; st.screen.classList.toggle('rec', !!active);
    const recording = active && mic ? mic.record(at, c.duration) : null;
    status = active ? 'rolling' : 'idle';
    st.start({ at: () => at, sounds: active && phones ? [backing(), ...previous()] : [] });
    if (!recording) return;
    const samples = await recording;
    if (S.phase !== 'recording') return;
    st.tag.textContent = ''; st.screen.classList.remove('rec');
    if (S.mode === 'blind') upload(samples); else { draft = samples; status = 'draft'; sig = null; paint(); }
  };
  const currentTurn = () => S.rec.order.find((x) => !S.rec.done.includes(x) && !S.rec.skipped.includes(x));
  const meter = h('div', { class: 'meter mic' });
  const drawMeter = () => { meter.style.setProperty('--p', mic ? mic.level() : 0); meterRaf = requestAnimationFrame(drawMeter); };
  drawMeter();
  const phonesBox = () => h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: phones, onchange: (e) => { phones = e.target.checked; store.set('phones', phones ? '1' : '0'); } }), h('span', {}, '我有戴耳機', h('small', {}, S.mode === 'turns' ? '錄音時會播背景音和前面的人的聲音。' : '錄音時會播背景音。沒戴就靜音，免得錄進去。')));
  const paint = () => {
    const r = S.rec, turn = currentTurn(), my = mine.length && !r.skipped.includes(me);
    const s = JSON.stringify([r, status, phones, S.host, S.players]);
    if (s === sig) return; sig = s;
    const others = h('ul', { class: 'crew' }, r.order.map((id) => h('li', { class: r.done.includes(id) ? 'done' : '' }, h('strong', {}, nameOf(id)), h('span', {}, say(rolesOf(id))),
      h('em', {}, r.skipped.includes(id) ? '跳過' : r.done.includes(id) ? '錄好了' : S.mode === 'turns' ? (id === turn ? (r.roll ? '錄音中' : '輪到他') : '排隊') : r.roll ? '錄音中' : r.ready.includes(id) ? '準備好了' : '還沒準備'),
      isHost() && id !== me && !r.done.includes(id) && !r.skipped.includes(id) && (S.mode === 'blind' ? !r.roll : id === turn) && h('button', { class: 'quiet', onclick: () => send('skip', { player: id }) }, '跳過他'))));
    let body;
    const giveUp = h('button', { class: 'quiet', onclick: () => { micOff(); send('skip', { player: me }); } }, '我不錄了，當觀眾');
    if (!my) body = [h('h2', {}, S.mode === 'turns' && turn ? `${nameOf(turn)} 正在配音` : '大家正在配音'), h('p', { class: 'hint' }, '你這回合是觀眾。首映時再狂按表情。')];
    else if (r.done.includes(me) || status === 'sent') body = [h('h2', {}, '錄好了'), h('p', { class: 'hint' }, '等其他人錄完就首映。')];
    else if (S.mode === 'turns' && turn !== me) body = [h('h2', {}, `${nameOf(turn)} 正在配音`), h('p', { class: 'hint' }, `你配${say(rolesOf(me))}，等一下輪到你。你看得到畫面，聽不到他講什麼。`)];
    else if (status === 'rolling') body = [h('h2', {}, '台詞碰到紅線就開口'), meter];
    else if (status === 'sending') body = [h('h2', {}, '正在送出錄音')];
    else if (status === 'failed') body = [h('h2', {}, '錄音沒有送出'), giveUp];
    else if (status === 'draft') body = [h('h2', {}, '這次可以嗎？'), h('div', { class: 'row wrap' }, h('button', { onclick: () => st.start({ sounds: [backing(), ...previous(), toBuffer(draft)] }) }, '聽聽看'), h('button', { onclick: ready }, '重錄')), h('button', { class: 'primary big', onclick: () => { st.stop(); upload(draft); } }, '送出這一段')];
    else if (S.mode === 'blind' && r.ready.includes(me)) body = [h('h2', {}, '麥克風開好了'), meter, h('p', { class: 'hint' }, '講句話，看看上面那條會不會動。全員準備好就自動開始。')];
    else body = [h('h2', {}, `你配${say(rolesOf(me))}`), h('p', { class: 'hint' }, '彩色的是你的台詞，字越寬講越久。可以照念，也可以亂講。'), h('button', { onclick: () => st.start({ sounds: [backing(), ...previous()] }) }, '先跑一次畫面'), phonesBox(), h('button', { class: 'primary big', onclick: ready }, S.mode === 'blind' ? '開麥克風，我準備好了' : '開麥克風，開始錄'), giveUp];
    panel.replaceChildren(h('div', { class: 'now' }, body), others, isHost() ? h('button', { class: 'quiet', onclick: () => send('next') }, '取消這回合，回大廳') : '');
  };
  return {
    update() {
      const r = S.rec;
      if (r.roll && r.roll !== rolled) {
        rolled = r.roll;
        if (S.mode === 'blind' && mine.length && !mic && !r.skipped.includes(me) && !r.done.includes(me)) toast('錄音開始時你的麥克風沒開，這回合錄不到你。');
        if (serverNow() < r.roll + c.duration) roll();
      } else if (!r.roll && rolled && status !== 'draft' && status !== 'sending') { st.stop(); st.seek(0); rolled = null; }
      paint();
    },
    unmount() { cancelAnimationFrame(meterRaf); st.stop(); micOff(); },
  };
};

VIEWS.mixing = (main) => { main.append(h('div', { class: 'closed' }, h('h2', {}, '正在把大家的聲音塞進影片'), h('p', {}, '幾秒鐘就好。')))
  ; return { update() {} }; };

// ---------- 首映、投票、結果 ----------

function floatEmoji(emoji, who) {
  const box = document.querySelector('.fly');
  if (!box || box.childElementCount > 60) return;
  const e = h('span', { style: { left: `${6 + Math.random() * 84}%`, '--x': `${Math.random() * 60 - 30}px`, '--s': 0.8 + Math.random() * 0.7 } }, emoji, h('small', {}, nameOf(who)));
  e.addEventListener('animationend', () => e.remove());
  box.append(e);
}

function show(main, curtained) {
  const s = S.show, st = stage(null, curtained), panel = h('div', { class: 'col side' });
  const pad = h('div', { class: 'emoji', role: 'group', 'aria-label': '送出反應' }, S.emoji.map((e) => h('button', { 'aria-label': e, onpointerdown: () => send('react', { emoji: e }), onkeydown: (k) => (k.key === 'Enter' || k.key === ' ') && send('react', { emoji: e }) }, e)));
  main.append(h('div', { class: 'col' }, st.el, pad), panel);
  const sound = loadSound(s.audio);
  let started = null;
  return { st, panel, sync() {
    if (S.show?.start && S.show.start !== started) {
      started = S.show.start;
      if (serverNow() < started + clip().duration - 0.5) {
        st.start({ sounds: [sound], at: () => ctxAt(started) });
        if (audio().state !== 'running') toast('點一下畫面就有聲音。');
      }
    }
  }, sound };
}

VIEWS.screening = (main) => {
  const v = show(main, true);
  const buffered = new Promise((r) => { const x = v.st.video; if (x.readyState >= 3) r(); else { x.addEventListener('canplay', r, { once: true }); setTimeout(r, 7000); } });
  Promise.all([v.sound, buffered]).then(() => send('loaded'), () => { toast('成品載入失敗，重新整理試試。'); send('loaded'); });
  return { update() {
    v.panel.replaceChildren(h('h2', {}, S.show.start ? '首映' : '等大家坐好'), h('ul', { class: 'crew' }, S.rec.order.filter((id) => S.rec.done.includes(id)).map((id) => h('li', {}, h('strong', {}, nameOf(id)), h('span', {}, rolesOf(id).map((r) => r.name).join('、'))))));
    v.sync();
  }, unmount() { v.st.stop(); } };
};

function after(main, body) {
  const v = show(main);
  return { update() { v.panel.replaceChildren(...body().flat().filter(Boolean)); v.sync(); }, unmount() { v.st.stop(); } };
}
const replayButton = () => isHost() && h('button', { onclick: () => send('replay') }, '全房再看一次');

VIEWS.voting = (main) => {
  let picked;
  return after(main, () => {
    const cast = S.rec.done, can = cast.some((x) => x !== me), did = S.voted.includes(me);
    return [h('h2', {}, '誰是這回合的 MVP？'), h('ul', { class: 'ballot' }, cast.map((id) => h('li', {}, h('button', { disabled: id === me, 'aria-pressed': String(picked === id && did), class: picked === id && did ? 'on' : '', onclick: () => { picked = id; send('vote', { player: id }); } }, h('strong', {}, nameOf(id)), h('span', {}, id === me ? '你自己，不能投' : rolesOf(id).map((r) => r.name).join('、')))))),
      h('p', { class: 'hint' }, did || !can ? `已投 ${S.voted.length} 票，等其他人。` : '投完就開票。'), replayButton(), isHost() && h('button', { class: 'quiet', onclick: () => send('close_votes') }, '不等了，直接開票')];
  });
};

VIEWS.result = (main) => after(main, () => {
  const solo = S.rec.done.length < 2, votes = Object.entries(S.tally).sort((a, b) => b[1] - a[1]);
  return [solo || !S.mvp.length ? h('h2', {}, solo ? '一人分飾全場' : '沒有人投票，MVP 從缺') : h('div', { class: 'mvp' }, h('span', {}, '本回合 MVP'), h('h2', {}, S.mvp.map(nameOf).join('、'))),
    !solo && h('ul', { class: 'tally' }, votes.map(([id, n]) => h('li', { style: { '--p': n / Math.max(1, votes[0][1]) } }, h('strong', {}, nameOf(id)), h('span', {}, `${n} 票`)))),
    h('a', { class: 'button primary big', href: `${S.show.video}?download`, download: `亂配-${S.round}.mp4` }, '下載成品影片'),
    replayButton(), isHost() ? h('button', { onclick: () => send('next') }, '下一回合') : h('p', { class: 'wait' }, `等 ${nameOf(S.host)} 開下一回合。`)];
});

// ---------- 開始 ----------

const linked = location.pathname.match(/^\/r\/([A-Za-z]{4})/)?.[1]?.toUpperCase();
home(linked);
if (linked && store.get('name') && store.get('room') === linked) connect(linked);
addEventListener('pagehide', () => { if (S) store.set('room', S.code); });
