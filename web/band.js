// 配音字幕帶：真正的配音室會讓台詞從右往左跑，碰到紅線就開口。字的寬度就是該講多久。
import { h } from './dom.js';

export function band(clip, mine = null) {
  const lanes = [];
  const lines = clip.lines.map((l) => {
    let lane = lanes.findIndex((end) => end <= l.start + 0.05);
    if (lane < 0) lane = lanes.push(0) - 1;
    lanes[lane] = l.end;
    return { ...l, lane };
  });
  const cps = lines.map((l) => [...l.text].length / (l.end - l.start)).sort((a, b) => a - b);
  const pps = Math.min(230, Math.max(90, (cps[Math.floor(cps.length * 0.7)] || 4) * 25));
  const role = Object.fromEntries(clip.roles.map((r) => [r.id, r]));
  const strip = h('div', { class: 'band-strip' });
  const items = lines.map((l) => {
    const own = !mine || mine.includes(l.role), text = h('span', {}, l.text);
    const el = h('div', { class: `band-line${own ? '' : ' other'}`, style: { left: `${l.start * pps}px`, width: `${(l.end - l.start) * pps}px`, top: `${l.lane * 58}px`, '--c': role[l.role]?.color } },
      h('i', {}, role[l.role]?.name), h('b', {}, text));
    return { l, el, text };
  });
  strip.append(...items.map((x) => x.el));
  const root = h('div', { class: 'band', 'aria-hidden': 'true', style: { height: `${Math.max(1, lanes.length) * 58 + 16}px` } }, strip, h('div', { class: 'band-sync' }));
  const fit = () => items.forEach(({ el, text }) => { const w = text.offsetWidth; if (w) text.style.transform = `scaleX(${Math.min(1.7, (el.clientWidth - 12) / w)})`; });
  requestAnimationFrame(fit);
  document.fonts?.ready.then(fit);
  root.at = (t) => {
    strip.style.transform = `translate3d(${-t * pps}px,0,0)`;
    for (const { l, el } of items) el.classList.toggle('now', t >= l.start && t < l.end);
  };
  root.at(0);
  return root;
}
