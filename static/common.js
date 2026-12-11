// Small DOM helper: h('div', {class: 'x', onclick}, child, 'text', ...)
function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) el[k] = v;
    else if (k === 'class') el.className = v;
    else if (v === true) el.setAttribute(k, '');
    else el.setAttribute(k, v);
  }
  el.append(...children.flat().filter(c => c != null && c !== false));
  return el;
}

function postExercise(data, replacing) {
  return fetch(replacing ? `/api/exercises/${encodeURIComponent(replacing)}` : '/api/exercises', {
    method: replacing ? 'PUT' : 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  });
}

// Where the exercise editor returns to, and a message to show there; both survive the page change
const session = {
  get(key) { try { return sessionStorage.getItem(`gymeye.${key}`); } catch { return null; } },
  set(key, value) { try { sessionStorage.setItem(`gymeye.${key}`, value); } catch {} },
  take(key) { const value = session.get(key); try { sessionStorage.removeItem(`gymeye.${key}`); } catch {} return value; },
};
