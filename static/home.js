const $ = id => document.getElementById(id);
let managing = location.hash === '#manage';

// Exercises

function loadExercises() {
  const root = $('exercises');
  const cancelSlow = whenSlow(() => { root.innerHTML = '<p class="sub"><span class="spinner"></span>Loading exercises…</p>'; });
  fetch('/api/exercise-files').then(r => r.json()).then(({ exercises, broken }) => {
    cancelSlow();
    root.replaceChildren(...exercises.map(exerciseCard));
    if (!exercises.length) root.append(h('p', { class: 'sub' }, 'No exercises yet. Add one to get started.'));
    // Files that failed to load only matter when managing
    $('broken').replaceChildren(...(managing ? Object.entries(broken) : []).map(([file, errors]) =>
      h('div', { class: 'card broken' },
        h('h2', {}, file),
        h('p', {}, 'This file couldn\'t be loaded. Fix it in a text editor or delete it from the exercises folder:'),
        h('ul', {}, errors.map(e => h('li', {}, e))))));
  }, () => {
    cancelSlow();
    root.innerHTML = '<p class="sub">Couldn\'t load exercises.</p>';
  });
}

function exerciseCard(ex) {
  const body = [h('h2', {}, ex.label), ex.description && h('p', {}, ex.description)];
  if (!managing) {
    const card = h('a', { class: 'card', href: `/app?exercise=${encodeURIComponent(ex.name)}` },
      ...body, ex.setup_hint && h('p', { class: 'hint' }, ex.setup_hint),
      h('p', { class: 'opening-label' }, h('span', { class: 'spinner' }), 'Opening…'));
    card.onclick = () => whenSlow(() => card.classList.add('opening'));
    return card;
  }
  const edit = (hash, label) => h('a', { class: 'button', href: `/exercises#${hash}`, onclick: rememberReturn }, label);
  return h('div', { class: 'card managing' }, ...body,
    h('div', { class: 'card-actions' },
      edit(`edit/${encodeURIComponent(ex.name)}`, 'Edit'),
      edit(`new/${encodeURIComponent(ex.name)}`, 'Duplicate'),
      h('a', { class: 'button', href: `/api/exercises/${encodeURIComponent(ex.name)}/file`, download: `${ex.name}.json` }, 'Export'),
      h('button', { class: 'danger-outline', onclick: () => deleteExercise(ex) }, 'Delete')));
}

function rememberReturn() {
  session.set('return', managing ? '/#manage' : '/');
}

function setManaging(on) {
  managing = on;
  $('manage').textContent = on ? 'Done' : 'Manage';
  $('manage').classList.toggle('on', on);
  history.replaceState(null, '', on ? '#manage' : location.pathname);
  loadExercises();
}

async function deleteExercise(ex) {
  if (!confirm(`Delete ${ex.label}? Its file will be removed. Recordings of it will no longer open.`)) return;
  const response = await fetch(`/api/exercises/${encodeURIComponent(ex.name)}`, { method: 'DELETE' });
  showNotice(response.ok ? `Deleted ${ex.label}.` : 'Couldn\'t delete it.', !response.ok);
  loadExercises();
}

function showNotice(text, isError = false, details = []) {
  const box = $('notice');
  box.className = `notice ${isError ? 'error' : 'ok'}`;
  box.replaceChildren(h('p', {}, text));
  if (details.length) box.append(h('ul', {}, details.map(d => h('li', {}, d))));
  box.hidden = false;
  if (!isError) setTimeout(() => { box.hidden = true; }, 4000);
}

// Add new: from scratch, or import a file shared from another machine

function openAddSheet(open) {
  $('add-sheet').hidden = !open;
}

async function importFile(file) {
  let data;
  try {
    data = JSON.parse(await file.text());
  } catch (err) {
    return showNotice(`${file.name} isn't valid JSON: ${err.message}`, true);
  }
  let response = await postExercise(data, null);
  let body = await response.json();
  if (response.status === 422 && body.errors.some(e => e.includes('already exists'))
      && confirm(`An exercise called "${data.name}" already exists. Replace it with the imported file?`)) {
    response = await postExercise(data, data.name);
    body = await response.json();
  }
  if (response.ok) {
    showNotice(`Imported ${body.label}.`);
    loadExercises();
  } else {
    showNotice(`Couldn't import ${file.name}:`, true, body.errors);
  }
}

$('add').onclick = () => openAddSheet(true);
$('add-cancel').onclick = () => openAddSheet(false);
$('add-sheet').onclick = ev => { if (ev.target === $('add-sheet')) openAddSheet(false); };
$('add-scratch').onclick = rememberReturn;
$('import').onchange = ev => {
  const file = ev.target.files[0];
  ev.target.value = '';
  openAddSheet(false);
  if (file) importFile(file);
};
$('manage').onclick = () => setManaging(!managing);

setManaging(managing);
const saved = session.take('notice');
if (saved) showNotice(saved);

// Coming back here restores this page from the cache: refresh the list and clear any "opening" state
window.addEventListener('pageshow', ev => {
  if (ev.persisted) loadExercises();
  const notice = session.take('notice');
  if (notice) showNotice(notice);
});
// iOS Safari only applies :active styles when the page has a touch listener
document.addEventListener('touchstart', () => {}, { passive: true });
