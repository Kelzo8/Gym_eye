// Loading indicators appear only if an action takes longer than this, so fast actions don't flicker
const SLOW_MS = 300;

const pendingSlow = new Set();

function whenSlow(fn) {
  const id = setTimeout(() => { pendingSlow.delete(id); fn(); }, SLOW_MS);
  pendingSlow.add(id);
  return () => { clearTimeout(id); pendingSlow.delete(id); };
}

// Timers pause when Safari caches a page we navigate away from and would fire on return
window.addEventListener('pagehide', () => {
  pendingSlow.forEach(clearTimeout);
  pendingSlow.clear();
});

const DEFAULT_SETTINGS = { facing: 'user', width: '640', voice: '1', debug: '0' };

function loadSettings() {
  try {
    return { ...DEFAULT_SETTINGS, ...JSON.parse(localStorage.getItem('gymeye.settings') || '{}') };
  } catch {
    return { ...DEFAULT_SETTINGS };
  }
}

function saveSettings(settings) {
  try { localStorage.setItem('gymeye.settings', JSON.stringify(settings)); } catch {}
}
