const exercise = new URLSearchParams(location.search).get('exercise') || 'squat';
const settings = loadSettings();

const $ = id => document.getElementById(id);
let video = $('video');
const overlay = $('overlay');
const capture = document.createElement('canvas');
const cctx = capture.getContext('2d');

const JPEG_QUALITY = 0.7;
const SETUP_DEBOUNCE_MS = 600;
const TOAST_MS = 3500;
// Sideways there's only room for a short strip of cues
const compactLayout = matchMedia('(orientation: landscape) and (max-height: 540px)');
const maxToasts = () => compactLayout.matches ? 2 : 3;
const SUMMARY_TIMEOUT_MS = 2000;

let stream = null, ws = null, running = false, ready = false, starting = false;
let latest = null, latestAt = 0;
let badSetupSince = null;
let wakeLock = null;
let replies = 0, fpsWindowStart = performance.now(), fps = 0;
const spark = { raw: [], filtered: [], world: [] };
let summaryWaiter = null;
// Client-side tally, used only if the server can't be reached for the summary
const shownIssues = new Map();

$('title').textContent = exercise;
$('stage').classList.toggle('mirror', settings.facing === 'user');
setToggle('voice', settings.voice === '1');
setToggle('debug-toggle', settings.debug === '1');
$('debug').hidden = settings.debug !== '1';

fetch('/api/exercises').then(r => r.json()).then(list => {
  const ex = list.find(e => e.name === exercise);
  if (!ex) return;
  $('title').textContent = ex.label;
  $('setup-hint').textContent = ex.setup_hint;
});

function setToggle(id, on) { $(id).classList.toggle('on', on); }

async function start() {
  if (starting || running) return;
  if (!window.isSecureContext || !navigator.mediaDevices) {
    showSetup('Camera unavailable', ['The camera needs HTTPS. Open this page through the https:// tailnet URL.'], false);
    return;
  }
  // Must run synchronously inside the tap so iOS unlocks the audio element
  if (settings.voice === '1') say(`Starting ${$('title').textContent}`);
  starting = true;
  setBusy($('toggle'), 'Starting');
  // Always slow (camera + connection + model), so the indicator shows at once and stays put
  showSetup('Starting', ['Getting ready…'], false, true);
  const width = Number(settings.width);
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: settings.facing, width: { ideal: 1280 }, height: { ideal: 720 } },
      audio: false,
    });
  } catch (err) {
    starting = false;
    clearBusy($('toggle'), 'Start');
    showSetup('Camera blocked', [String(err.message || err)], true);
    return;
  }
  // iOS Safari renders a second stream in a reused element letterboxed at the wrong size
  const fresh = video.cloneNode(false);
  video.replaceWith(fresh);
  video = fresh;
  video.srcObject = stream;
  await video.play();
  capture.width = width;
  running = true;
  starting = false;
  clearBusy($('toggle'), 'Stop');
  $('toggle').classList.add('danger');
  requestWakeLock();
  connect();
}

function setBusy(button, label) {
  button.disabled = true;
  const spinner = document.createElement('span');
  spinner.className = 'spinner';
  button.replaceChildren(spinner, `${label}…`);
}

function clearBusy(button, label) {
  button.disabled = false;
  button.textContent = label;
}

async function stop() {
  running = false;
  voiceQueue = [];
  $('toggle').disabled = true;
  if (stream) { stream.getTracks().forEach(t => t.stop()); stream = null; }
  video.srcObject = null;
  // Usually quick enough to show the summary once, complete; a half-filled sheet would resize as it loads
  const cancelSlow = whenSlow(() => { showSummaryLoading(); showSummaryPending(); });
  const summary = await requestSummary();
  cancelSlow();
  clearBusy($('toggle'), 'Start');
  ready = false;
  if (ws) { ws.onclose = null; ws.close(); ws = null; }
  latest = null;
  if (wakeLock) { wakeLock.release().catch(() => {}); wakeLock = null; }
  $('toggle').classList.remove('danger');
  $('conn').className = 'dot';
  $('phase').textContent = 'idle';
  $('start').hidden = false;
  setToggle('record', false);
  $('rec-pill').hidden = true;
  $('limited').hidden = true;
  showSetup('Setup', [], true);
  showSummary(summary);
}

function requestSummary() {
  if (!ready || ws?.readyState !== WebSocket.OPEN) return Promise.resolve(localSummary());
  return new Promise(resolve => {
    const timer = setTimeout(() => { summaryWaiter = null; resolve(localSummary()); }, SUMMARY_TIMEOUT_MS);
    summaryWaiter = msg => { clearTimeout(timer); summaryWaiter = null; resolve(msg); };
    ws.send(JSON.stringify({ type: 'summary' }));
  });
}

function localSummary() {
  return {
    exercise: $('title').textContent,
    reps: latest?.reps ?? 0,
    good_reps: latest?.good_reps ?? 0,
    not_counted: shownIssues.get('shallow')?.shown ?? 0,
    issues: [...shownIssues.values()].map(i => ({ ...i, reps: 0, not_counted: i.id === 'shallow' ? i.shown : 0 })),
    rep_log: [],
  };
}

function showSummaryLoading() {
  $('summary-title').textContent = `${$('title').textContent} summary`;
  $('summary-reps').textContent = latest?.reps ?? 0;
  $('summary-good').textContent = latest?.good_reps ?? 0;
  $('summary-missed-stat').hidden = true;
  $('summary-issues').replaceChildren();
  $('summary-reps-section').hidden = true;
  // Starting again before the old session has closed would let stop() close the new one
  $('summary-again').disabled = true;
  $('summary').hidden = false;
}

function showSummaryPending() {
  const li = document.createElement('li');
  li.className = 'loading';
  const spinner = document.createElement('span');
  spinner.className = 'spinner';
  li.append(spinner, 'Putting your summary together…');
  $('summary-issues').replaceChildren(li);
}

function showSummary(summary) {
  $('summary-title').textContent = `${summary.exercise} summary`;
  $('summary-reps').textContent = summary.reps;
  $('summary-good').textContent = summary.good_reps;
  $('summary-missed').textContent = summary.not_counted;
  $('summary-missed-stat').hidden = !summary.not_counted;

  const list = $('summary-issues');
  list.replaceChildren();
  if (!summary.issues.length) {
    const li = document.createElement('li');
    li.className = 'clean';
    li.textContent = summary.reps ? 'No form issues. Nice work!' : 'No reps recorded.';
    list.append(li);
  }
  const severity = {};
  for (const issue of summary.issues) {
    severity[issue.id] = issue.severity;
    const li = document.createElement('li');
    const dot = document.createElement('span');
    dot.className = `sev ${issue.severity}`;
    const msg = document.createElement('span');
    msg.className = 'msg';
    msg.textContent = issue.message;
    const freq = document.createElement('span');
    freq.className = 'freq';
    freq.textContent = issue.not_counted ? `${issue.not_counted} not counted`
      : issue.reps ? `${issue.reps} of ${summary.reps} reps` : `shown ${issue.shown}×`;
    li.append(dot, msg, freq);
    list.append(li);
  }

  const strip = $('summary-strip');
  strip.replaceChildren();
  for (const rep of summary.rep_log) {
    const chip = document.createElement('span');
    const kind = rep.faults.some(f => severity[f] === 'warn') ? 'warn' : rep.faults.length ? 'tip' : '';
    chip.className = `chip ${kind}`;
    chip.textContent = rep.index;
    chip.title = rep.faults.join(', ') || 'good';
    strip.append(chip);
  }
  $('summary-reps-section').hidden = !summary.rep_log.length;
  $('summary-again').disabled = false;
  $('summary').hidden = false;
}

function connect() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  ws = new WebSocket(`${proto}://${location.host}/ws/session?exercise=${encodeURIComponent(exercise)}`);
  ws.binaryType = 'arraybuffer';
  ws.onmessage = ev => handle(JSON.parse(ev.data));
  ws.onclose = () => {
    ready = false;
    $('conn').className = 'dot bad';
    if (running) {
      showSetup('Disconnected', ['Reconnecting…'], false);
      setTimeout(() => running && connect(), 1000);
    }
  };
}

// Two frames in flight: the phone encodes the next frame while the server processes the last one,
// roughly doubling throughput for about one frame's processing time of extra latency
const MAX_IN_FLIGHT = 2;
let inFlight = 0, capturing = false;

function pump() {
  if (!running || !ready || ws?.readyState !== WebSocket.OPEN || capturing || inFlight >= MAX_IN_FLIGHT) return;
  if (!video.videoWidth) {
    setTimeout(pump, 50);
    return;
  }
  capturing = true;
  inFlight++;
  capture.height = Math.round(capture.width * video.videoHeight / video.videoWidth);
  cctx.drawImage(video, 0, 0, capture.width, capture.height);
  const ts = performance.now();
  capture.toBlob(jpeg => {
    capturing = false;
    if (!running || ws?.readyState !== WebSocket.OPEN || !jpeg) {
      inFlight--;
      return;
    }
    // Header: capture time so the server's filters use true frame spacing
    ws.send(new Blob([new Float64Array([ts]), jpeg]));
    pump();
  }, 'image/jpeg', JPEG_QUALITY);
}

function frameDone() {
  inFlight = Math.max(0, inFlight - 1);
  pump();
}

function handle(msg) {
  if (msg.type === 'ready') {
    ready = true;
    if (settings.voice === '1') warmSpeech(msg.exercise);
    $('conn').className = 'dot ok';
    inFlight = 0;
    pump();
  } else if (msg.type === 'frame') {
    onFrame(msg);
    frameDone();
  } else if (msg.type === 'summary') {
    summaryWaiter?.(msg);
  } else if (msg.type === 'record') {
    const on = Boolean(msg.path);
    setToggle('record', on);
    $('rec-pill').hidden = !on;
    toast({ severity: 'info', message: on ? 'Recording landmarks' : 'Recording saved' }, false);
  } else if (msg.type === 'error') {
    console.warn(msg.message);
    frameDone();
  }
}

function onFrame(msg) {
  const now = performance.now();
  latest = msg;
  latestAt = now;

  replies++;
  if (now - fpsWindowStart > 1000) {
    fps = replies * 1000 / (now - fpsWindowStart);
    replies = 0;
    fpsWindowStart = now;
  }

  if (msg.reps !== Number($('count').textContent)) {
    $('count').textContent = msg.reps;
    const reps = $('reps');
    reps.classList.remove('bump');
    void reps.offsetWidth;
    reps.classList.add('bump');
  }
  $('good').textContent = `${msg.good_reps} good`;
  $('phase').textContent = msg.phase;

  const setup = msg.setup || { ok: true, messages: [] };
  $('limited').hidden = !setup.limited;
  $('limited').textContent = setup.limited || '';
  if (setup.ok) {
    badSetupSince = null;
    hideSetup();
  } else {
    badSetupSince = badSetupSince ?? now;
    // Debounced so a single dropped detection doesn't flash the overlay
    if (now - badSetupSince > SETUP_DEBOUNCE_MS) showSetup('Setup', setup.messages, false);
  }

  for (const ev of msg.events) {
    toast(ev, true);
    if (ev.id === 'count') continue;
    const tally = shownIssues.get(ev.id) || { id: ev.id, message: ev.message, severity: ev.severity, shown: 0 };
    tally.shown++;
    shownIssues.set(ev.id, tally);
  }
  if (settings.debug === '1') updateDebug(msg, now);
}

function showSetup(title, messages, showStart, busy = false) {
  $('setup').hidden = false;
  $('setup-title').textContent = title;
  $('setup-spinner').hidden = !busy;
  const box = $('setup-messages');
  box.querySelectorAll('p:not(#setup-hint)').forEach(p => p.remove());
  for (const m of messages) {
    const p = document.createElement('p');
    p.textContent = m;
    box.insertBefore(p, $('setup-hint'));
  }
  $('start').hidden = !showStart;
}

function hideSetup() { $('setup').hidden = true; }

function toast(ev, speakIt) {
  const root = $('toasts');
  const el = document.createElement('div');
  el.className = `toast ${ev.severity}`;
  el.textContent = ev.message;
  root.append(el);
  // Over the limit, drop the oldest cue that isn't a warning, so warnings stay visible longest
  while (root.children.length > maxToasts()) {
    const nonWarning = [...root.children].find(t => !t.classList.contains('warn'));
    (nonWarning || root.firstElementChild).remove();
  }
  setTimeout(() => el.classList.add('fade'), TOAST_MS);
  setTimeout(() => el.remove(), TOAST_MS + 400);
  if (speakIt) speak(ev);
}

// One element reused for every cue: iOS only lets an element play without a tap once a tap has played it
const voiceAudio = new Audio();
const VOICE_PRIORITY = { warn: 3, tip: 2, good: 1, info: 1 };
const VOICE_MAX_QUEUE = 3;
// Cues stop being useful quickly: a rep number is stale once the next rep has started
const VOICE_MAX_AGE_MS = { warn: 5000, tip: 4000, good: 2500, info: 2500 };
let voiceQueue = [];
let voiceBusy = false;
let currentText = '';

voiceAudio.addEventListener('ended', playNextCue);
voiceAudio.addEventListener('error', async () => {
  const text = currentText;
  const status = await fetch(speechUrl(text)).then(r => r.ok ? '' : `HTTP ${r.status}`, () => 'offline');
  toast({ severity: 'info', message: `Server voice unavailable${status ? ` (${status})` : ''}, using browser speech` }, false);
  if (!('speechSynthesis' in window)) return playNextCue();
  const u = new SpeechSynthesisUtterance(text);
  u.onend = u.onerror = playNextCue;
  speechSynthesis.speak(u);
});

const cueText = message => message.split(':')[0];
const speechUrl = text => `/api/speech?text=${encodeURIComponent(text)}`;

function warmSpeech(exerciseInfo) {
  const cues = [...exerciseInfo.rules.map(r => r.message), exerciseInfo.shallow_message].map(cueText);
  for (let n = 1; n <= 20; n++) cues.push(String(n));
  for (const text of cues) fetch(speechUrl(text)).catch(() => {});
}

function playCue(text) {
  voiceBusy = true;
  currentText = text;
  voiceAudio.src = speechUrl(text);
  voiceAudio.play().catch(err => {
    // NotSupportedError means the source failed to load, which the error listener reports
    if (err.name === 'NotSupportedError') return;
    if (err.name !== 'AbortError') toast({ severity: 'info', message: `Voice blocked: ${err.name}` }, false);
    playNextCue();
  });
}

function playNextCue() {
  voiceBusy = false;
  const now = performance.now();
  voiceQueue = voiceQueue.filter(c => now - c.at <= VOICE_MAX_AGE_MS[c.severity]);
  const next = voiceQueue.shift();
  if (next) playCue(next.text);
}

// Plays immediately, discarding anything queued. Must be called from a tap the first time, to unlock audio on iOS.
function say(text) {
  voiceQueue = [];
  playCue(text);
}

function clearVoice() {
  voiceQueue = [];
  voiceBusy = false;
  voiceAudio.pause();
}

function speak(ev) {
  if (settings.voice !== '1' || !ev.say && ev.id === 'count') return;
  const text = ev.say ?? cueText(ev.message);
  if (text === currentText && voiceBusy || voiceQueue.some(c => c.text === text)) return;
  const cue = { text, severity: ev.severity in VOICE_PRIORITY ? ev.severity : 'info', at: performance.now() };
  // Highest priority first; equal priorities keep arrival order
  const i = voiceQueue.findIndex(c => VOICE_PRIORITY[c.severity] < VOICE_PRIORITY[cue.severity]);
  voiceQueue.splice(i === -1 ? voiceQueue.length : i, 0, cue);
  // Over the cap, the lowest-priority (and newest of those) cue is dropped
  voiceQueue.length = Math.min(voiceQueue.length, VOICE_MAX_QUEUE);
  if (!voiceBusy) playNextCue();
}

async function requestWakeLock() {
  try { wakeLock = await navigator.wakeLock?.request('screen'); } catch {}
}

document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible' && running) requestWakeLock();
});

// Overlay

function draw() {
  requestAnimationFrame(draw);
  const { ctx, w: cw, h: ch } = fitCanvas(overlay);
  if (!latest?.landmarks || !video.videoWidth || performance.now() - latestAt > 500) return;
  // Match the video's object-fit: contain letterboxing
  const vw = video.videoWidth, vh = video.videoHeight;
  const scale = Math.min(cw / vw, ch / vh);
  drawSkeleton(ctx, latest, (cw - vw * scale) / 2, (ch - vh * scale) / 2, vw * scale, vh * scale);
}
requestAnimationFrame(draw);

// Debug HUD

function fmt(v, unit = '', digits = 0) { return v == null ? '–' : `${v.toFixed(digits)}${unit}`; }

function updateDebug(msg, now) {
  const s = msg.signal || {};
  $('d-fps').textContent = `${fps.toFixed(1)} fps`;
  $('d-rtt').textContent = `${(now - msg.ts).toFixed(0)} ms`;
  const t = msg.timings;
  $('d-stages').textContent = `${t.decode} / ${t.infer} / ${t.analyze} ms`;
  $('d-signal-name').textContent = s.name ? s.name.replace('_', ' ') : 'angle';
  $('d-signal').textContent = `${fmt(s.value, '°')} (raw ${fmt(s.raw, '°')})`;
  $('d-3d').textContent = s.value != null && s.value_3d != null ? `${fmt(s.value - s.value_3d, '°', 1)}` : '–';
  $('d-vel').textContent = fmt(s.velocity, '°/s');
  $('d-view').textContent = msg.view ? `${msg.view.label} ${msg.view.yaw.toFixed(0)}° (3D ${msg.view.yaw_3d.toFixed(0)}°) · ${msg.side}` : '–';
  const r = msg.last_rep;
  $('d-rep').textContent = r ? `${r.top.toFixed(0)}→${r.bottom.toFixed(0)}→${r.end.toFixed(0)}° ${r.descent_s}s↓` : '–';

  for (const [key, v] of [['raw', s.raw], ['filtered', s.value], ['world', s.value_3d]]) {
    spark[key].push(v);
    if (spark[key].length > 150) spark[key].shift();
  }
  drawSpark();
}

function drawSpark() {
  const c = $('spark');
  const dpr = window.devicePixelRatio || 1;
  const w = c.clientWidth, h = c.clientHeight;
  c.width = w * dpr;
  c.height = h * dpr;
  const g = c.getContext('2d');
  g.scale(dpr, dpr);
  const y = v => h - (v / 180) * h;
  for (const [key, color] of [['world', '#5aa9ff'], ['raw', '#9aa3ae'], ['filtered', '#3ddc84']]) {
    const data = spark[key];
    g.strokeStyle = color;
    g.lineWidth = key === 'filtered' ? 2 : 1;
    g.beginPath();
    let pen = false;
    data.forEach((v, i) => {
      if (v == null) { pen = false; return; }
      const x = (i / 149) * w;
      pen ? g.lineTo(x, y(v)) : g.moveTo(x, y(v));
      pen = true;
    });
    g.stroke();
  }
}

// Controls

$('start').onclick = start;
// iOS Safari only applies :active styles when the page has a touch listener
document.addEventListener('touchstart', () => {}, { passive: true });
for (const link of document.querySelectorAll('.nav-home')) {
  link.onclick = ev => {
    ev.preventDefault();
    const button = link.querySelector('button');
    whenSlow(() => setBusy(button, button.textContent.replace('‹ ', '')));
    // Going back restores the picker from Safari's page cache instantly; a fresh load needs several round trips
    const fromPicker = document.referrer && new URL(document.referrer).origin === location.origin
      && new URL(document.referrer).pathname === '/';
    if (fromPicker && history.length > 1) {
      history.back();
      setTimeout(() => location.assign('/'), 1000);
    } else {
      location.assign('/');
    }
  };
}

// The page can be restored from the cache after leaving; undo the "leaving" state
window.addEventListener('pageshow', ev => {
  if (!ev.persisted) return;
  for (const link of document.querySelectorAll('.nav-home')) {
    const button = link.querySelector('button');
    clearBusy(button, button.textContent.includes('Back') ? '‹ Back' : 'Done');
  }
});

$('summary-again').onclick = () => {
  $('summary').hidden = true;
  resetCounters();
  start();
};
$('toggle').onclick = () => running ? stop() : start();
$('reset').onclick = () => {
  if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'reset' }));
  resetCounters();
};

function resetCounters() {
  $('count').textContent = '0';
  $('good').textContent = '0 good';
  shownIssues.clear();
}
$('record').onclick = () => {
  if (ws?.readyState !== WebSocket.OPEN) return;
  ws.send(JSON.stringify({ type: 'record', on: !$('record').classList.contains('on') }));
};
$('voice').onclick = () => {
  settings.voice = settings.voice === '1' ? '0' : '1';
  saveSettings(settings);
  setToggle('voice', settings.voice === '1');
  if (settings.voice === '1') say('Voice on');
  else clearVoice();
};
$('debug-toggle').onclick = () => {
  settings.debug = settings.debug === '1' ? '0' : '1';
  saveSettings(settings);
  setToggle('debug-toggle', settings.debug === '1');
  $('debug').hidden = settings.debug !== '1';
};
