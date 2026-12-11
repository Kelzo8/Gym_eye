const $ = id => document.getElementById(id);

const DURING_LABELS = {
  reps: 'During each rep',
  descent: 'Going down',
  ascent: 'Coming up',
  always: 'Always',
  after_rep: 'After each rep',
};
const VIEW_LABELS = { side: 'Side-on', front: 'Facing the camera', any: 'Any' };
const NEW_EXERCISE = {
  format: 1, name: '', label: '', description: '', setup_hint: '', view: 'side',
  reps: { signal: 'knee_angle', top: 160, start_above: 140, min_range: 30 },
  required: [], calibrated: [], rules: [],
};
const NEW_RULE = { id: '', message: '', severity: 'warn', during: 'reps', feature: 'knee_angle', above: 90, joints: [], hold: 0.25, cooldown: 6 };

let schema = null;
let draft = null;  // the exercise being edited, in its file format
let editing = null;  // the saved name being edited, or null for a new exercise
let dirty = false;
const autoName = new WeakSet();  // drafts/rules whose name/id still follow their label/message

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

const slug = text => text.toLowerCase().normalize('NFKD').replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 40);
const clone = obj => JSON.parse(JSON.stringify(obj));

// Routing: '' = list, #new, #new/<name> (duplicate), #edit/<name>

const schemaReady = fetch('/api/exercise-schema').then(r => r.json()).then(s => { schema = s; });
let currentHash = location.hash;
window.addEventListener('hashchange', () => {
  if (dirty && !confirm('Discard your unsaved changes?')) {
    history.replaceState(null, '', currentHash || location.pathname);
    return;
  }
  route();
});
window.addEventListener('beforeunload', ev => { if (dirty) ev.preventDefault(); });
document.addEventListener('touchstart', () => {}, { passive: true });
schemaReady.then(route);

async function route() {
  currentHash = location.hash;
  dirty = false;
  const [, action, name] = location.hash.match(/^#(new|edit)(?:\/(.+))?$/) || [];
  $('list-view').hidden = Boolean(action);
  $('edit-view').hidden = !action;
  if (!action) return loadList();

  setErrors([]);
  setMode('form');
  if (action === 'new' && !name) {
    editing = null;
    draft = clone(NEW_EXERCISE);
    autoName.add(draft);
  } else {
    const response = await fetch(`/api/exercises/${encodeURIComponent(decodeURIComponent(name))}`);
    if (!response.ok) {
      setErrors(['That exercise no longer exists.']);
      draft = null;
      $('edit-form').replaceChildren();
      return;
    }
    draft = await response.json();
    if (action === 'new') {
      editing = null;
      draft.name = `${draft.name}_copy`.slice(0, 40);
      draft.label = `${draft.label} (copy)`;
    } else {
      editing = draft.name;
    }
  }
  $('edit-title').textContent = editing ? `Edit ${draft.label}` : 'New exercise';
  renderForm();
  window.scrollTo(0, 0);
}

// List

function loadList() {
  const root = $('exercise-list');
  const cancelSlow = whenSlow(() => { root.innerHTML = '<p class="sub"><span class="spinner"></span>Loading…</p>'; });
  fetch('/api/exercise-files').then(r => r.json()).then(({ exercises, broken }) => {
    cancelSlow();
    root.replaceChildren(...exercises.map(exerciseCard));
    const brokenRoot = $('broken-list');
    brokenRoot.replaceChildren();
    for (const [file, errors] of Object.entries(broken)) {
      brokenRoot.append(h('div', { class: 'card broken' },
        h('h2', {}, file),
        h('p', {}, 'This file couldn\'t be loaded. Fix it in a text editor or delete it from the exercises folder:'),
        h('ul', {}, errors.map(e => h('li', {}, e)))));
    }
  });
}

function exerciseCard(ex) {
  const signal = schema.features.find(f => f.name === ex.reps.signal);
  return h('div', { class: 'card' },
    h('h2', {}, ex.label),
    ex.description && h('p', {}, ex.description),
    h('p', { class: 'meta' }, `Counts reps on ${signal ? signal.name.replace(/_/g, ' ') : ex.reps.signal} · `
      + `${ex.rules.length} rule${ex.rules.length === 1 ? '' : 's'} · ${ex.name}.json`),
    h('div', { class: 'card-actions' },
      h('a', { class: 'button', href: `#edit/${encodeURIComponent(ex.name)}` }, 'Edit'),
      h('a', { class: 'button', href: `#new/${encodeURIComponent(ex.name)}` }, 'Duplicate'),
      h('a', { class: 'button', href: `/api/exercises/${encodeURIComponent(ex.name)}/file`, download: `${ex.name}.json` }, 'Export'),
      h('button', { class: 'danger-outline', onclick: () => deleteExercise(ex) }, 'Delete')));
}

async function deleteExercise(ex) {
  if (!confirm(`Delete ${ex.label}? Its file will be removed. Recordings of it will no longer open.`)) return;
  const response = await fetch(`/api/exercises/${encodeURIComponent(ex.name)}`, { method: 'DELETE' });
  showNotice(response.ok ? `Deleted ${ex.label}.` : 'Couldn\'t delete it.', !response.ok);
  loadList();
}

$('import').onchange = async ev => {
  const file = ev.target.files[0];
  ev.target.value = '';
  if (!file) return;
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
    loadList();
  } else {
    showNotice(`Couldn't import ${file.name}:`, true, body.errors);
  }
};

function showNotice(text, isError = false, details = []) {
  const box = $('list-notice');
  box.className = `notice ${isError ? 'error' : 'ok'}`;
  box.replaceChildren(h('p', {}, text), details.length ? h('ul', {}, details.map(d => h('li', {}, d))) : null);
  box.hidden = false;
  if (!isError) setTimeout(() => { box.hidden = true; }, 4000);
}

function postExercise(data, replacing) {
  return fetch(replacing ? `/api/exercises/${encodeURIComponent(replacing)}` : '/api/exercises', {
    method: replacing ? 'PUT' : 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  });
}

// Editor: form <-> text

let mode = 'form';
$('mode-form').onclick = ev => { ev.preventDefault(); switchMode('form'); };
$('mode-text').onclick = ev => { ev.preventDefault(); switchMode('text'); };

function setMode(next) {
  mode = next;
  $('mode-form').classList.toggle('on', next === 'form');
  $('mode-text').classList.toggle('on', next === 'text');
  $('edit-form').hidden = next !== 'form';
  $('edit-text').hidden = next !== 'text';
}

function switchMode(next) {
  if (next === mode || !draft) return;
  if (next === 'text') {
    $('edit-text').value = JSON.stringify(cleaned(draft), null, 2);
  } else {
    try {
      draft = JSON.parse($('edit-text').value);
    } catch (err) {
      return setErrors([`The text isn't valid JSON: ${err.message}`]);
    }
    setErrors([]);
    renderForm();
  }
  setMode(next);
}

$('edit-text').oninput = () => { dirty = true; };

function setErrors(errors) {
  const box = $('edit-errors');
  box.hidden = !errors.length;
  box.replaceChildren(h('p', {}, 'Please fix:'), h('ul', {}, errors.map(e => h('li', {}, e))));
}

$('save').onclick = async () => {
  let data;
  if (mode === 'text') {
    try {
      data = JSON.parse($('edit-text').value);
    } catch (err) {
      return setErrors([`The text isn't valid JSON: ${err.message}`]);
    }
  } else {
    data = cleaned(draft);
  }
  $('save').disabled = true;
  const response = await postExercise(data, editing);
  $('save').disabled = false;
  const body = await response.json();
  if (!response.ok) {
    setErrors(body.errors || ['Save failed']);
    window.scrollTo({ top: 0, behavior: 'smooth' });
    return;
  }
  dirty = false;
  location.hash = '';
  setTimeout(() => showNotice(`Saved ${body.label}.`), 0);
};

/** The draft as it should be saved: options that don't apply to a rule's timing are dropped. */
function cleaned(d) {
  const out = clone(d);
  for (const rule of out.rules || []) {
    if (rule.during === 'after_rep') {
      delete rule.hold;
      delete rule.cooldown;
      delete rule.personal_tolerance;
    }
    if (!rule.joints?.length) delete rule.joints;
  }
  if (out.reps && out.reps.depth == null) delete out.reps.shallow_message;
  return out;
}

// Editor: form

function renderForm() {
  const form = $('edit-form');
  form.replaceChildren(basicsSection(), repsSection(), bodySection(), rulesSection());
}

function markDirty() { dirty = true; }

function field(label, control, hint) {
  return h('label', { class: 'field' }, h('span', { class: 'field-label' }, label), control, hint && h('span', { class: 'hint' }, hint));
}

function textInput(obj, key, { multiline = false, placeholder = '', onChange } = {}) {
  const el = h(multiline ? 'textarea' : 'input', { placeholder, rows: multiline ? 2 : null });
  el.value = obj[key] ?? '';
  el.oninput = () => {
    obj[key] = el.value;
    markDirty();
    onChange?.(el.value);
  };
  return el;
}

function numberInput(obj, key, { step = 'any', placeholder = '' } = {}) {
  const el = h('input', { type: 'number', step, inputmode: 'decimal', placeholder });
  el.value = obj[key] ?? '';
  el.oninput = () => {
    if (el.value === '') delete obj[key]; else obj[key] = Number(el.value);
    markDirty();
  };
  return el;
}

function select(obj, key, options, onChange) {
  const el = h('select', {}, options.map(([value, label]) => h('option', { value }, label)));
  el.value = obj[key];
  el.onchange = () => {
    obj[key] = el.value;
    markDirty();
    onChange?.(el.value);
  };
  return el;
}

function chips(obj, key, options, labelOf = x => x.replace(/_/g, ' ')) {
  obj[key] = obj[key] || [];
  return h('div', { class: 'chip-group' }, options.map(option => {
    const box = h('input', { type: 'checkbox' });
    box.checked = obj[key].includes(option);
    box.onchange = () => {
      obj[key] = box.checked ? [...obj[key], option] : obj[key].filter(x => x !== option);
      markDirty();
    };
    return h('label', { class: 'chip-toggle' }, box, h('span', {}, labelOf(option)));
  }));
}

const featureOptions = list => list.map(f => [f.name, `${f.name.replace(/_/g, ' ')} (${f.unit})`]);
const featureInfo = (name, afterRep) => (afterRep ? schema.rep_features : schema.features).find(f => f.name === name);

function basicsSection() {
  const nameInput = textInput(draft, 'name', { placeholder: 'e.g. goblet_squat', onChange: () => autoName.delete(draft) });
  const labelInput = textInput(draft, 'label', {
    placeholder: 'e.g. Goblet squat',
    onChange: value => {
      if (autoName.has(draft)) {
        draft.name = slug(value);
        nameInput.value = draft.name;
      }
    },
  });
  return h('section', { class: 'form-section' },
    h('h3', {}, 'Basics'),
    field('Name shown in the app', labelInput),
    field('File name', nameInput, 'Lowercase letters, digits, - or _. Saved as <name>.json; recordings refer to it.'),
    field('Description', textInput(draft, 'description', { multiline: true })),
    field('Setup instructions', textInput(draft, 'setup_hint', { multiline: true }), 'Shown before starting, e.g. where to put the phone.'),
    field('Camera view', select(draft, 'view', schema.views.map(v => [v, VIEW_LABELS[v] || v])),
      'Joint angles are only accurate when the movement is side-on to the camera.'));
}

function repsSection() {
  const reps = draft.reps = draft.reps || {};
  const signalHint = h('span', { class: 'hint' });
  const showSignalHint = () => { signalHint.textContent = featureInfo(reps.signal)?.description || ''; };
  showSignalHint();
  const angleFeatures = schema.features.filter(f => schema.angle_features.includes(f.name));

  const depthOn = h('input', { type: 'checkbox' });
  depthOn.checked = reps.depth != null;
  // Depth is either an angle on the counting signal or a condition on another measurement (e.g. hip height)
  const depthBy = { value: typeof reps.depth === 'object' && reps.depth ? 'feature' : 'signal' };
  const depthRule = h('div');
  const renderDepthRule = () => {
    depthRule.replaceChildren(depthBy.value === 'signal'
      ? field('Counting angle must get below (°)', numberInput(reps, 'depth'))
      : conditionFields(reps.depth, false, false));
  };
  const depthFields = h('div', { class: 'indent' },
    field('Judged by', select(depthBy, 'value', [['signal', 'the counting angle'], ['feature', 'another measurement']], value => {
      reps.depth = value === 'signal' ? Math.round((reps.start_above ?? 140) - 50) : { feature: 'hip_depth', above: -0.2 };
      renderDepthRule();
    })),
    depthRule,
    field('Message when a rep is too shallow', textInput(reps, 'shallow_message', { placeholder: 'Go lower: that rep didn\'t count' })));
  depthFields.hidden = !depthOn.checked;
  depthOn.onchange = () => {
    if (depthOn.checked) reps.depth = reps.depth ?? Math.round((reps.start_above ?? 140) - 50);
    else delete reps.depth;
    depthBy.value = typeof reps.depth === 'object' && reps.depth ? 'feature' : 'signal';
    depthFields.querySelector('select').value = depthBy.value;
    renderDepthRule();
    depthFields.hidden = !depthOn.checked;
    markDirty();
  };
  if (depthOn.checked) renderDepthRule();

  const readyOn = h('input', { type: 'checkbox' });
  readyOn.checked = Boolean(draft.ready);
  const readyBox = h('div', { class: 'indent' });
  const renderReady = () => {
    readyBox.replaceChildren();
    if (!draft.ready) return;
    readyBox.append(conditionFields(draft.ready, false, false),
      field('Message until they\'re in position', textInput(draft.ready, 'hint', { placeholder: 'Get into position' })));
  };
  readyOn.onchange = () => {
    if (readyOn.checked) draft.ready = { feature: 'torso_lean', above: 50, hint: '' };
    else delete draft.ready;
    renderReady();
    markDirty();
  };
  renderReady();

  return h('section', { class: 'form-section' },
    h('h3', {}, 'Counting reps'),
    h('p', { class: 'hint' }, 'A rep is one dip of this angle and back up: it starts above "Start above", and counts once it rises back to "Top".'),
    field('Angle to count on', select(reps, 'signal', featureOptions(angleFeatures), showSignalHint), signalHint),
    h('div', { class: 'row-3' },
      field('Top (°)', numberInput(reps, 'top')),
      field('Start above (°)', numberInput(reps, 'start_above')),
      field('Smallest rep (°)', numberInput(reps, 'min_range'))),
    h('label', { class: 'check' }, depthOn, 'Only count reps that go deep enough'),
    depthFields,
    h('label', { class: 'check' }, readyOn, 'Only start counting in a starting position'),
    readyBox);
}

function bodySection() {
  return h('section', { class: 'form-section' },
    h('h3', {}, 'Body'),
    field('Must be in frame', chips(draft, 'required', schema.joints)),
    field('Measured relative to standing', chips(draft, 'calibrated', schema.features.map(f => f.name)),
      'For measurements with a fixed offset, e.g. foot pitch: compared with the value while standing still at the top.'));
}

function rulesSection() {
  draft.rules = draft.rules || [];
  const list = h('div', { class: 'rule-list' });
  const renderRules = () => list.replaceChildren(...draft.rules.map((rule, i) => ruleCard(rule, i, renderRules)));
  renderRules();
  return h('section', { class: 'form-section' },
    h('h3', {}, 'Form rules'),
    h('p', { class: 'hint' }, 'Each rule gives a cue when a measurement goes past a limit. Warnings stop a rep counting as good; tips don\'t.'),
    list,
    h('button', {
      type: 'button',
      onclick: () => {
        const rule = clone(NEW_RULE);
        autoName.add(rule);
        draft.rules.push(rule);
        markDirty();
        renderRules();
        list.lastElementChild?.querySelector('input')?.focus();
      },
    }, '+ Add rule'));
}

function ruleCard(rule, index, rerender) {
  const afterRep = rule.during === 'after_rep';
  const idInput = textInput(rule, 'id', { placeholder: 'e.g. heels', onChange: () => autoName.delete(rule) });
  const messageInput = textInput(rule, 'message', {
    placeholder: 'e.g. Keep your heels on the floor',
    onChange: value => {
      if (autoName.has(rule) || !rule.id) {
        autoName.add(rule);
        rule.id = slug(value.split(':')[0]);
        idInput.value = rule.id;
      }
    },
  });
  const timing = select(rule, 'during', schema.during.map(d => [d, DURING_LABELS[d] || d]), () => {
    // Before/after-rep rules measure different things, so pick a valid feature for the new timing
    const list = rule.during === 'after_rep' ? schema.rep_features : schema.features;
    if (!list.some(f => f.name === rule.feature)) rule.feature = list[0].name;
    rerender();
  });

  const advanced = !afterRep && h('details', {},
    h('summary', {}, 'Timing'),
    h('div', { class: 'row-2' },
      field('Must last (s)', numberInput(rule, 'hold')),
      field('Repeat after (s)', numberInput(rule, 'cooldown'))));

  return h('div', { class: 'rule-card' },
    h('div', { class: 'rule-head' },
      h('b', {}, `Rule ${index + 1}`),
      h('button', {
        type: 'button', class: 'danger-outline small',
        onclick: () => {
          draft.rules.splice(index, 1);
          markDirty();
          rerender();
        },
      }, 'Remove')),
    field('Cue', messageInput, 'Shown and spoken; the part before a colon is what gets spoken.'),
    h('div', { class: 'row-2' },
      field('Type', select(rule, 'severity', schema.severities.map(s => [s, s === 'warn' ? 'Warning' : 'Tip']))),
      field('Checked', timing)),
    conditionFields(rule, afterRep, !afterRep),
    field('Highlight', chips(rule, 'joints', schema.joints)),
    advanced,
    h('details', {}, h('summary', {}, 'ID'), field('Rule ID', idInput, 'Used in recordings and evaluation labels.')));
}

/** Feature + above/below + limit, optionally with "relative to the person's typical rep". */
function conditionFields(cond, afterRep, allowPersonal) {
  const features = afterRep ? schema.rep_features : schema.features;
  const unit = () => featureInfo(cond.feature, afterRep)?.unit || '';
  const hint = h('span', { class: 'hint' });
  const unitLabels = [];
  const refresh = () => {
    hint.textContent = featureInfo(cond.feature, afterRep)?.description || '';
    unitLabels.forEach(el => { el.textContent = unit(); });
  };

  const direction = { value: 'above' in cond ? 'above' : 'below' };
  const limit = { value: cond[direction.value] };
  const limitInput = numberInput(limit, 'value');
  limitInput.addEventListener('input', () => {
    delete cond.above;
    delete cond.below;
    if (limit.value != null) cond[direction.value] = limit.value;
  });
  const directionSelect = select(direction, 'value', [['above', 'is above'], ['below', 'is below']], () => {
    delete cond.above;
    delete cond.below;
    if (limit.value != null) cond[direction.value] = limit.value;
  });
  const unitA = h('span', { class: 'unit' });
  unitLabels.push(unitA);

  let personal = null;
  if (allowPersonal) {
    const on = h('input', { type: 'checkbox' });
    on.checked = cond.personal_tolerance != null;
    const unitB = h('span', { class: 'unit' });
    unitLabels.push(unitB);
    const tolerance = h('div', { class: 'inline indent' }, 'more than', numberInput(cond, 'personal_tolerance'), unitB, 'past their typical rep');
    tolerance.hidden = !on.checked;
    on.onchange = () => {
      if (on.checked) cond.personal_tolerance = cond.personal_tolerance ?? 10;
      else delete cond.personal_tolerance;
      tolerance.querySelector('input').value = cond.personal_tolerance ?? '';
      tolerance.hidden = !on.checked;
      markDirty();
    };
    personal = h('div', {},
      h('label', { class: 'check' }, on, 'Also judge against the person\'s own reps'),
      tolerance);
  }
  refresh();

  return h('div', { class: 'condition' },
    field('When', select(cond, 'feature', featureOptions(features), refresh), hint),
    h('div', { class: 'inline' }, directionSelect, limitInput, unitA),
    personal);
}
