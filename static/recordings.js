const $ = id => document.getElementById(id);
const SIGNAL_LABELS = { knee_angle: 'Knee angle', elbow_angle: 'Elbow angle', hip_angle: 'Hip angle' };
const CUE_SHOW_S = 2.5;

let rec = null;  // the open recording's detail
let playhead = 0;  // seconds
let playing = false;
let lastTick = 0;
let hoverT = null;

// Routing: #<name> opens a recording, anything else shows the list

window.addEventListener('hashchange', route);
route();

function route() {
  const name = decodeURIComponent(location.hash.slice(1));
  pause();
  if (name) {
    $('list-view').hidden = true;
    $('detail-view').hidden = false;
    openRecording(name);
  } else {
    $('detail-view').hidden = true;
    $('list-view').hidden = false;
    rec = null;
    loadList();
  }
}

// List

function loadList() {
  const root = $('recording-list');
  const cancelSlow = whenSlow(() => {
    root.innerHTML = '<p class="sub"><span class="spinner"></span>Loading recordings…</p>';
  });
  fetch('/api/recordings').then(r => r.json()).then(list => {
    cancelSlow();
    root.replaceChildren();
    if (!list.length) {
      const p = document.createElement('p');
      p.className = 'sub';
      p.textContent = 'No recordings yet. Press Record during a set to save one.';
      root.append(p);
    }
    for (const item of list) root.append(recordingCard(item));
  }, () => {
    cancelSlow();
    root.innerHTML = '<p class="sub">Couldn\'t load recordings.</p>';
  });
}

function recordingCard(item) {
  const a = document.createElement('a');
  a.className = 'card';
  a.href = `#${encodeURIComponent(item.name)}`;
  const h = document.createElement('h2');
  h.textContent = `${item.label} · ${formatStarted(item.started)}`;
  const p = document.createElement('p');
  const s = item.summary;
  const parts = [`${item.duration.toFixed(0)} s`, `${s.reps} reps (${s.good_reps} good)`];
  if (s.not_counted) parts.push(`${s.not_counted} not counted`);
  p.textContent = parts.join(' · ');
  a.append(h, p);
  if (s.issues.length) {
    const chips = document.createElement('div');
    chips.className = 'chips';
    for (const issue of s.issues) {
      const chip = document.createElement('span');
      chip.className = `chip-label ${issue.severity}`;
      chip.textContent = `${shortMessage(issue.message)} ×${issue.not_counted || issue.reps || issue.shown}`;
      chips.append(chip);
    }
    a.append(chips);
  }
  return a;
}

function formatStarted(iso) {
  if (!iso) return 'unknown time';
  const d = new Date(iso);
  return d.toLocaleString(undefined, { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
}

const shortMessage = m => m.split(':')[0];

// Detail

function openRecording(name) {
  $('detail-title').textContent = '';
  $('detail-sub').textContent = '';
  const cancelSlow = whenSlow(() => {
    $('detail-sub').innerHTML = '<span class="spinner"></span>Analysing recording…';
  });
  fetch(`/api/recordings/${encodeURIComponent(name)}`).then(r => {
    if (!r.ok) throw new Error(r.status);
    return r.json();
  }).then(detail => {
    cancelSlow();
    rec = detail;
    playhead = 0;
    showDetail();
  }, () => {
    cancelSlow();
    $('detail-title').textContent = 'Recording not found';
    $('detail-sub').textContent = 'It may have been deleted.';
  });
}

function showDetail() {
  $('detail-title').textContent = `${rec.label} · ${formatStarted(rec.started)}`;
  $('detail-sub').textContent = `${rec.duration.toFixed(1)} s · ${rec.frames} frames (${(rec.frames / Math.max(rec.duration, 0.1)).toFixed(0)} fps)`;
  $('player').style.setProperty('--ratio', rec.size[0] / rec.size[1]);
  $('scrub').max = rec.timeline.length - 1;
  $('chart-title').textContent = SIGNAL_LABELS[rec.signal] || rec.signal;
  $('rep-bottom-head').textContent = `Lowest ${(SIGNAL_LABELS[rec.signal] || 'angle').split(' ')[0].toLowerCase()}`;

  const s = rec.summary;
  const totals = $('detail-totals');
  totals.replaceChildren(stat(s.reps, 'reps'), stat(s.good_reps, 'good reps'));
  if (s.not_counted) totals.append(stat(s.not_counted, 'not counted', 'warn'));

  const events = $('event-list');
  events.replaceChildren();
  const cues = rec.timeline.flatMap(f => f.events.filter(e => e.id !== 'count').map(e => ({ ...e, t: f.t })));
  if (!cues.length) {
    const li = document.createElement('li');
    li.className = 'muted';
    li.textContent = 'No cues: clean set.';
    events.append(li);
  }
  for (const cue of cues) {
    const li = document.createElement('li');
    const button = document.createElement('button');
    button.className = 'event-row';
    button.onclick = () => seek(cue.t, true);
    const time = document.createElement('span');
    time.className = 'time';
    time.textContent = `${cue.t.toFixed(1)} s`;
    const sev = document.createElement('span');
    sev.className = `sev ${cue.severity}`;
    sev.textContent = cue.severity === 'warn' ? '!' : 'i';
    sev.setAttribute('aria-label', cue.severity === 'warn' ? 'Warning' : 'Tip');
    const msg = document.createElement('span');
    msg.textContent = cue.message;
    button.append(time, sev, msg);
    li.append(button);
    events.append(li);
  }

  const rows = $('rep-table');
  rows.replaceChildren();
  const ruleMessages = Object.fromEntries(s.issues.map(i => [i.id, shortMessage(i.message)]));
  const repStart = repStartTimes();
  for (const rep of s.rep_log) {
    const tr = document.createElement('tr');
    tr.onclick = () => seek(repStart[rep.index - 1] ?? 0, true);
    for (const value of [rep.index, `${rep.bottom.toFixed(0)}°`, `${rep.descent_s.toFixed(1)} s`, `${rep.ascent_s.toFixed(1)} s`,
                         rep.faults.map(f => ruleMessages[f] || f).join(', ') || '—']) {
      const td = document.createElement('td');
      td.textContent = value;
      tr.append(td);
    }
    rows.append(tr);
  }
  render();
}

function stat(value, label, tone = '') {
  const div = document.createElement('div');
  div.className = `stat ${tone}`;
  const b = document.createElement('b');
  b.textContent = value;
  const span = document.createElement('span');
  span.textContent = label;
  div.append(b, span);
  return div;
}

function repStartTimes() {
  const starts = [];
  let prev = 'top';
  for (const f of rec.timeline) {
    if (prev === 'top' && f.phase === 'descending') starts.push(f.t);
    prev = f.phase;
  }
  return starts;
}

// Playback

function frameIndexAt(t) {
  const tl = rec.timeline;
  let lo = 0, hi = tl.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (tl[mid].t <= t) lo = mid; else hi = mid - 1;
  }
  return lo;
}

function seek(t, scrollToPlayer = false) {
  playhead = Math.max(0, Math.min(t, rec.duration));
  if (scrollToPlayer) $('player').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  render();
}

function play() {
  if (!rec) return;
  if (playhead >= rec.duration) playhead = 0;
  playing = true;
  lastTick = performance.now();
  $('play').textContent = '❚❚';
  $('play').setAttribute('aria-label', 'Pause');
  requestAnimationFrame(tick);
}

function pause() {
  playing = false;
  $('play').textContent = '▶';
  $('play').setAttribute('aria-label', 'Play');
}

function tick(now) {
  if (!playing) return;
  playhead += (now - lastTick) / 1000 * Number($('speed').value);
  lastTick = now;
  if (playhead >= rec.duration) {
    playhead = rec.duration;
    pause();
  }
  render();
  if (playing) requestAnimationFrame(tick);
}

$('play').onclick = () => playing ? pause() : play();
$('scrub').oninput = () => {
  pause();
  seek(rec.timeline[Number($('scrub').value)].t);
};
$('delete').onclick = async () => {
  if (!rec || !confirm('Delete this recording? This can\'t be undone.')) return;
  const response = await fetch(`/api/recordings/${encodeURIComponent(rec.name)}`, { method: 'DELETE' });
  if (response.ok || response.status === 404) location.hash = '';
};
window.addEventListener('resize', () => rec && render());
document.addEventListener('touchstart', () => {}, { passive: true });

// Rendering

function render() {
  if (!rec || !rec.timeline.length) return;
  const i = frameIndexAt(playhead);
  const frame = rec.timeline[i];
  $('scrub').value = i;
  $('time').textContent = `${playhead.toFixed(1)} / ${rec.duration.toFixed(1)} s`;
  $('play-count').textContent = frame.reps;
  $('play-phase').textContent = frame.phase;

  const { ctx, w, h } = fitCanvas($('skeleton'));
  if (frame.landmarks) drawSkeleton(ctx, frame, 0, 0, w, h);

  const cue = recentCue(i);
  $('play-cue').hidden = !cue;
  if (cue) {
    $('play-cue').className = `player-cue toast ${cue.severity}`;
    $('play-cue').textContent = cue.message;
  }
  const setup = frame.landmarks ? [...frame.setup, ...(frame.limited ? [frame.limited] : [])] : ['No person detected'];
  $('play-setup').hidden = !setup.length;
  $('play-setup').textContent = setup.join(' · ');

  drawChart();
}

function recentCue(i) {
  const tl = rec.timeline;
  for (let j = i; j >= 0 && tl[i].t - tl[j].t <= CUE_SHOW_S; j--) {
    const e = tl[j].events.findLast(ev => ev.id !== 'count');
    if (e) return e;
  }
  return null;
}

// Chart: angle over time, with rep completions, cues and the playhead

const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const PAD = { left: 34, right: 10, top: 16, bottom: 22 };

function chartScales(w, h) {
  const x = t => PAD.left + (t / Math.max(rec.duration, 0.1)) * (w - PAD.left - PAD.right);
  const y = v => PAD.top + (1 - v / 180) * (h - PAD.top - PAD.bottom);
  const tAt = px => (px - PAD.left) / (w - PAD.left - PAD.right) * rec.duration;
  return { x, y, tAt };
}

function drawChart() {
  const { ctx, w, h } = fitCanvas($('chart'));
  const { x, y } = chartScales(w, h);
  const tl = rec.timeline;

  ctx.font = '11px -apple-system, system-ui, sans-serif';
  ctx.fillStyle = css('--muted');
  ctx.strokeStyle = css('--grid');
  ctx.lineWidth = 1;
  ctx.textAlign = 'right';
  ctx.textBaseline = 'middle';
  for (const v of [0, 45, 90, 135, 180]) {
    ctx.beginPath();
    ctx.moveTo(PAD.left, y(v));
    ctx.lineTo(w - PAD.right, y(v));
    ctx.stroke();
    ctx.fillText(`${v}°`, PAD.left - 6, y(v));
  }
  ctx.textAlign = 'center';
  ctx.textBaseline = 'top';
  const step = rec.duration > 40 ? 10 : rec.duration > 15 ? 5 : 2;
  for (let t = 0; t <= rec.duration; t += step) ctx.fillText(`${t}s`, x(t), h - PAD.bottom + 6);

  // Rep completions: recessive dashed rules, numbered
  ctx.setLineDash([3, 3]);
  ctx.textBaseline = 'bottom';
  let prevReps = 0;
  for (const f of tl) {
    if (f.reps > prevReps) {
      ctx.beginPath();
      ctx.moveTo(x(f.t), PAD.top);
      ctx.lineTo(x(f.t), h - PAD.bottom);
      ctx.stroke();
      ctx.fillText(String(f.reps), x(f.t), PAD.top - 2);
    }
    prevReps = f.reps;
  }
  ctx.setLineDash([]);

  series(ctx, tl, 'value_3d', css('--series-3'), 2, [], x, y);
  series(ctx, tl, 'raw', css('--series-2'), 1.5, [4, 3], x, y);
  series(ctx, tl, 'value', css('--series-1'), 2, [], x, y);

  // Cues: markers along the bottom edge, red triangle for warnings, yellow dot for tips
  for (const f of tl) {
    for (const e of f.events) {
      if (e.id === 'count') continue;
      const cx = x(f.t), cy = h - PAD.bottom - 6;
      ctx.fillStyle = e.severity === 'warn' ? css('--warn') : css('--tip');
      ctx.strokeStyle = css('--panel-solid');
      ctx.lineWidth = 2;
      ctx.beginPath();
      if (e.severity === 'warn') {
        ctx.moveTo(cx, cy - 6); ctx.lineTo(cx + 6, cy + 5); ctx.lineTo(cx - 6, cy + 5); ctx.closePath();
      } else {
        ctx.arc(cx, cy, 4.5, 0, Math.PI * 2);
      }
      ctx.stroke();
      ctx.fill();
    }
  }

  // Playhead, plus the hover crosshair when it differs
  for (const [t, color] of [[playhead, css('--text')], [hoverT, css('--muted')]]) {
    if (t == null) continue;
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(x(t), PAD.top);
    ctx.lineTo(x(t), h - PAD.bottom);
    ctx.stroke();
  }
}

function series(ctx, tl, key, color, width, dash, x, y) {
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.lineJoin = 'round';
  ctx.setLineDash(dash);
  ctx.beginPath();
  let pen = false;
  for (const f of tl) {
    const v = f[key];
    if (v == null) { pen = false; continue; }
    pen ? ctx.lineTo(x(f.t), y(v)) : ctx.moveTo(x(f.t), y(v));
    pen = true;
  }
  ctx.stroke();
  ctx.setLineDash([]);
}

// Hover shows values; tap or drag seeks

const chart = $('chart');
chart.addEventListener('pointermove', ev => {
  if (!rec) return;
  const rect = chart.getBoundingClientRect();
  const { tAt } = chartScales(rect.width, rect.height);
  hoverT = Math.max(0, Math.min(tAt(ev.clientX - rect.left), rec.duration));
  if (ev.buttons) {
    pause();
    seek(hoverT);
  }
  showTip(ev.clientX - rect.left, rect.width);
  drawChart();
});
chart.addEventListener('pointerdown', ev => {
  if (!rec) return;
  chart.setPointerCapture(ev.pointerId);
  const rect = chart.getBoundingClientRect();
  pause();
  seek(chartScales(rect.width, rect.height).tAt(ev.clientX - rect.left));
});
chart.addEventListener('pointerleave', () => {
  hoverT = null;
  $('chart-tip').hidden = true;
  if (rec) drawChart();
});

function showTip(px, width) {
  const f = rec.timeline[frameIndexAt(hoverT)];
  const fmt = v => v == null ? '–' : `${v.toFixed(0)}°`;
  const tip = $('chart-tip');
  tip.replaceChildren();
  const rows = [
    [`${f.t.toFixed(2)} s · ${f.phase}`, null],
    [`Smoothed ${fmt(f.value)}`, '--series-1'],
    [`Raw ${fmt(f.raw)}`, '--series-2'],
    [`3D ${fmt(f.value_3d)}`, '--series-3'],
  ];
  for (const [text, color] of rows) {
    const div = document.createElement('div');
    if (color) {
      const sw = document.createElement('i');
      sw.className = 'swatch';
      sw.style.setProperty('--c', `var(${color})`);
      div.append(sw);
    }
    div.append(text);
    tip.append(div);
  }
  tip.hidden = false;
  // Keep the tooltip on the side away from the pointer so it never covers the crosshair
  const left = px > width / 2 ? px - tip.offsetWidth - 12 : px + 12;
  tip.style.left = `${Math.max(0, left)}px`;
}
