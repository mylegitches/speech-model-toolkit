/* Create: any voices × any sentences = clips to play and download. API: app/create/main.py */

const $ = (sel) => document.querySelector(sel);
const GROUPS = ['Trained here', 'Added models', 'Piper server', 'Stock'];
const MAX_CLIPS = 300;  // in one go, and kept on the page

let options = { voices: [], allowDownloads: true, maxText: 5000 };
let picked = new Set(rememberedList('smt.create.voices'));  // voice ids, for "Several voices"
let running = false;
let asking = false;
let stopped = false;

function remembered(key, value) {
  try {
    if (value === undefined) return localStorage.getItem(key) || '';
    localStorage.setItem(key, value);
  } catch (e) { /* not remembered */ }
  return '';
}

function rememberedList(key) {
  try {
    const list = JSON.parse(remembered(key));
    return Array.isArray(list) ? list.map(String) : [];
  } catch (e) {
    return [];
  }
}

function currentVoice() {
  return options.voices.find((v) => v.id === $('#voice-select').value);
}

/** The voices to speak with, in the order they're listed. */
function chosenVoices() {
  if (!$('#multi').checked) return [currentVoice()].filter(Boolean);
  return GROUPS.flatMap((g) => options.voices.filter((v) => v.group === g && picked.has(v.id)));
}

function plural(n, word) {
  return `${n} ${word}${n === 1 ? '' : 's'}`;
}

// ---- Voices -----------------------------------------------------------------------

async function loadOptions() {
  options = await SMT.request('api/options');
  const select = $('#voice-select');
  const keep = select.value || remembered('smt.create.voice');
  select.innerHTML = '';
  $('#voice-list').innerHTML = '';
  for (const group of GROUPS) {
    const voices = options.voices.filter((v) => v.group === group);
    if (!voices.length) continue;
    const box = document.createElement('optgroup');
    box.label = group;
    voices.forEach((v) => box.append(new Option(v.label, v.id)));
    select.append(box);
    $('#voice-list').append(...voiceChecks(group, voices));
  }
  if (options.voices.some((v) => v.id === keep)) select.value = keep;
  document.querySelectorAll('#lines textarea').forEach((t) => { t.maxLength = options.maxText; });
  document.querySelectorAll('.dl-btn').forEach((b) => b.classList.toggle('hidden', !options.allowDownloads));
  document.querySelectorAll('.clip audio').forEach((a) => SMT.applyDownloads(a, options.allowDownloads));
  $('#ask-no-ai').classList.toggle('hidden', options.ai);
  $('#ask-btn').disabled = !options.ai || asking || running;
  showVoice();
  showPlan();
}

function voiceChecks(group, voices) {
  const head = document.createElement('div');
  head.className = 'voice-group';
  head.innerHTML = '<span></span><button type="button" class="btn btn--ghost">Select all</button>';
  head.querySelector('span').textContent = group;
  const checks = document.createElement('div');
  checks.className = 'voice-checks';
  for (const voice of voices) {
    const label = document.createElement('label');
    const tick = document.createElement('input');
    tick.type = 'checkbox';
    tick.checked = picked.has(voice.id);
    tick.addEventListener('change', () => pick([voice.id], tick.checked));
    label.append(tick, voice.label);
    label.dataset.voice = voice.id;
    checks.append(label);
  }
  head.querySelector('button').addEventListener('click', () => pick(voices.map((v) => v.id), true));
  return [head, checks];
}

function pick(ids, on) {
  ids.forEach((id) => (on ? picked.add(id) : picked.delete(id)));
  remembered('smt.create.voices', JSON.stringify([...picked]));
  document.querySelectorAll('.voice-checks label').forEach((label) => {
    label.querySelector('input').checked = picked.has(label.dataset.voice);
  });
  showPlan();
}

$('#pick-none').addEventListener('click', () => pick([...picked], false));

$('#multi').checked = remembered('smt.create.multi') === '1';
$('#multi').addEventListener('change', (e) => {
  remembered('smt.create.multi', e.target.checked ? '1' : '0');
  if (e.target.checked && !chosenVoices().length && currentVoice()) pick([currentVoice().id], true);
  showPlan();
});

/** Kept per voice, under the same key as the Voices tab and the Test Lab. */
function speedOf(voice) {
  return Number(remembered(`speed:${voice.speedKey}`)) || 100;
}

function speakerOf(voice) {
  const saved = Number(remembered(`smt.create.speaker:${voice.id}`)) || 0;
  return saved < voice.speakers ? saved : 0;
}

/** The chosen voice's own settings: its speakers and its remembered speed. */
function showVoice() {
  const voice = currentVoice();
  if (!voice) return;
  const speakers = $('#speaker-select');
  speakers.innerHTML = '';
  for (let i = 0; i < voice.speakers; i += 1) speakers.add(new Option(`Speaker ${i + 1}`, String(i)));
  speakers.value = String(speakerOf(voice));
  $('#speaker-field').classList.toggle('hidden', voice.speakers < 2);
  $('#speed-field').classList.toggle('hidden', voice.remote);  // a Piper server has its own speed
  $('#speed').value = speedOf(voice);
  $('#speed-value').textContent = `${$('#speed').value}%`;
}

$('#voice-select').addEventListener('change', (e) => {
  remembered('smt.create.voice', e.target.value);
  showVoice();
});

$('#speaker-select').addEventListener('change', (e) => {
  if (currentVoice()) remembered(`smt.create.speaker:${currentVoice().id}`, e.target.value);
});

$('#speed').addEventListener('input', (e) => {
  $('#speed-value').textContent = `${e.target.value}%`;
  if (currentVoice()) remembered(`speed:${currentVoice().speedKey}`, e.target.value);
});

// ---- What to say ------------------------------------------------------------------

function texts() {
  return [...document.querySelectorAll('#lines textarea')].map((t) => t.value.trim()).filter(Boolean);
}

function addLine(text = '', after = null) {
  const line = document.createElement('div');
  line.className = 'line';
  line.innerHTML = `
    <textarea rows="2" placeholder="Type anything…" aria-label="What to say"></textarea>
    <button type="button" class="btn btn--ghost" aria-label="Remove">✕</button>`;
  const box = line.querySelector('textarea');
  box.value = text;
  box.maxLength = options.maxText;
  box.addEventListener('input', textsChanged);
  box.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $('#speak-form').requestSubmit(); }
  });
  line.querySelector('button').addEventListener('click', () => { line.remove(); textsChanged(); });
  if (after) after.after(line);
  else $('#lines').append(line);
  return line;
}

function textsChanged() {
  remembered('smt.create.texts', JSON.stringify([...document.querySelectorAll('#lines textarea')].map((t) => t.value)));
  showPlan();
}

/** Several lines typed or pasted in one box. */
function boxLines(box) {
  return box.value.split('\n').map((l) => l.trim()).filter(Boolean);
}

$('#add-line').addEventListener('click', () => {
  addLine().querySelector('textarea').focus();
  textsChanged();
});

$('#split-lines').addEventListener('click', () => {
  for (const line of [...$('#lines').children]) {
    const [first, ...rest] = boxLines(line.querySelector('textarea'));
    if (!rest.length) continue;
    line.querySelector('textarea').value = first;
    rest.reduce((last, text) => addLine(text, last), line);
  }
  textsChanged();
});

/** The button says what it will make. */
function showPlan() {
  const many = $('#multi').checked;
  const count = chosenVoices().length * texts().length;
  $('#one-voice').classList.toggle('hidden', many);
  $('#many-voices').classList.toggle('hidden', !many);
  $('#picked-count').textContent = `${plural(chosenVoices().length, 'voice')} selected`;
  $('#speak-btn').textContent = count > 1 ? `▶ Make ${count} clips` : '▶ Speak';
  $('#split-lines').classList.toggle('hidden',
    ![...document.querySelectorAll('#lines textarea')].some((t) => boxLines(t).length > 1));
}

const savedTexts = rememberedList('smt.create.texts');
(savedTexts.length ? savedTexts : [remembered('smt.create.text')]).forEach((text) => addLine(text));

// ---- Ask for clips ----------------------------------------------------------------

$('#ask').value = remembered('smt.create.ask');
$('#ask').addEventListener('input', (e) => remembered('smt.create.ask', e.target.value));

$('#ask-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const request = $('#ask').value.trim();
  if (asking || running) return;
  if (!request) {
    $('#ask-status').textContent = 'Say what clips you want first.';
    return;
  }
  asking = true;
  $('#ask-btn').disabled = true;
  $('#speak-btn').disabled = true;
  $('#ask-status').textContent = 'Writing the lines… this can take a minute.';
  try {
    const plan = await SMT.request('api/plan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ request, sentences: texts() }),
    });
    fillIn(plan);
    const total = plan.voices.length * plan.sentences.length;
    $('#ask-status').textContent = `${plan.note} ${plural(plan.sentences.length, 'sentence')} × ${plural(plan.voices.length, 'voice')} = ${plural(total, 'clip')}, filled in below.`.trim();
    $('#speak-btn').disabled = false;
    $('#speak-form').requestSubmit();  // makes them, with the same limit, progress and Stop
    $('#speak-btn').scrollIntoView({ block: 'center', behavior: 'smooth' });
  } catch (err) {
    $('#ask-status').textContent = '';
    SMT.showError(err.message);
  } finally {
    asking = false;
    if (!running) {
      $('#ask-btn').disabled = !options.ai;
      $('#speak-btn').disabled = false;
    }
  }
});

/** Put the AI's voices and sentences in the form, to change or make again. */
function fillIn(plan) {
  $('#multi').checked = true;
  remembered('smt.create.multi', '1');
  pick([...picked], false);
  pick(plan.voices, true);
  $('#lines').innerHTML = '';
  plan.sentences.forEach((text) => addLine(text));
  textsChanged();
}

// ---- Speak ------------------------------------------------------------------------

$('#speak-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  if (running || $('#speak-btn').disabled) return;
  const voices = chosenVoices();
  const words = texts();
  const total = voices.length * words.length;
  const problem = !voices.length ? 'Pick at least one voice.'
    : !words.length ? 'Type something first.'
      : total > MAX_CLIPS ? `That's ${total} clips; ${MAX_CLIPS} at most in one go.` : '';
  $('#status').textContent = problem;
  if (problem) return;

  const firstAudio = document.createElement('audio');
  SMT.unlockAudio(firstAudio);  // phones: in the tap, before any await
  running = true;
  stopped = false;
  $('#ask-btn').disabled = true;
  $('#speak-btn').disabled = true;
  $('#stop-btn').classList.toggle('hidden', total < 2);
  SMT.keepAwake(true);
  const batch = newBatch(voices, words);
  let done = 0;
  let failed = 0;
  try {
    for (const voice of voices) {
      for (const text of words) {
        if (stopped) break;
        done += 1;
        $('#status').textContent = total > 1 ? `Making clip ${done} of ${total}: ${voice.name}…` : 'Making the clip…';
        try {
          const wav = await SMT.request('api/speak', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ voice: voice.id, text, speed: speedOf(voice), speaker: speakerOf(voice) }),
          });
          await batch.add(total === 1 ? firstAudio : document.createElement('audio'), wav, voice, text);
          if (total === 1) firstAudio.play().catch(() => { /* the browser wants another tap: the player is right there */ });
        } catch (err) {
          failed += 1;
          if (total === 1) SMT.showError(err.message);
          else batch.addError(voice, text, err.message);
        }
      }
    }
    $('#status').textContent = failed && total > 1 ? `${plural(failed, 'clip')} failed; see below.`
      : stopped ? 'Stopped.' : total > 1 ? 'Done.' : '';
  } finally {
    batch.finish();
    running = false;
    $('#ask-btn').disabled = !options.ai;
    $('#speak-btn').disabled = false;
    $('#stop-btn').classList.add('hidden');
    SMT.keepAwake(false);
  }
});

$('#stop-btn').addEventListener('click', () => {
  stopped = true;
  $('#status').textContent = 'Stopping after this clip…';
});

// ---- Clips ------------------------------------------------------------------------

function download(href, name) {
  const link = document.createElement('a');
  link.href = href;
  link.download = name;
  link.click();
}

function stamp(d = new Date()) {
  const two = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())} ${two(d.getHours())}${two(d.getMinutes())}${two(d.getSeconds())}`;
}

/** The clips from one press of the button: a heading per voice, and one .zip with a folder per voice. */
function newBatch(voices, words) {
  const el = document.createElement('div');
  el.className = 'batch';
  el.innerHTML = `
    <div class="batch-head row">
      <strong class="grow"></strong>
      <button type="button" class="btn btn--primary dl-btn" disabled>⬇ Download all (.zip)</button>
      <button type="button" class="btn btn--ghost" aria-label="Remove these clips">✕</button>
    </div>`;
  el.querySelector('strong').textContent = `${plural(words.length, 'sentence')} × ${plural(voices.length, 'voice')}`;
  const single = voices.length * words.length === 1;
  const zipBtn = el.querySelector('.dl-btn');
  if (single) el.querySelector('.batch-head').remove();
  else {
    zipBtn.classList.toggle('hidden', !options.allowDownloads);
    el.querySelector('.batch-head .btn--ghost').addEventListener('click', () => {
      stopped = stopped || !zipBtn.dataset.ready;
      removeBatch(el);
    });
  }

  const folders = new Map();  // voice id -> { folder, names used in it, its element }
  const usedFolders = new Set();
  const files = new Map();    // clip element -> { path, blob }
  const stampedName = `clips ${stamp()}.zip`;

  function folderFor(voice) {
    if (!folders.has(voice.id)) {
      const box = document.createElement('div');
      box.className = 'batch';
      box.innerHTML = '<h3 class="batch-voice"></h3>';
      box.querySelector('h3').textContent = voice.label;
      el.append(box);
      folders.set(voice.id, { folder: ClipFiles.unique(ClipFiles.safeName(voice.name) || 'voice', usedFolders), names: new Set(), box });
    }
    return folders.get(voice.id);
  }

  function row(voice, text) {
    const clip = document.createElement('div');
    clip.className = 'clip';
    clip.innerHTML = '<p class="clip-words"></p>';
    clip.querySelector('.clip-words').textContent = text;
    folderFor(voice).box.append(clip);
    return clip;
  }

  async function add(audio, wav, voice, text) {
    const clip = row(voice, text);
    const { folder, names } = folderFor(voice);
    const name = `${ClipFiles.unique(ClipFiles.clipName(text), names)}.wav`;
    files.set(clip, { path: `${folder}/${name}`, blob: wav });
    clip.insertAdjacentHTML('beforeend', `
      <div class="clip-tools">
        <button type="button" class="btn btn--secondary dl-btn">⬇ Download</button>
        <button type="button" class="btn btn--ghost" aria-label="Remove clip">✕</button>
      </div>`);
    audio.controls = true;
    audio.src = URL.createObjectURL(wav);
    SMT.applyDownloads(audio, options.allowDownloads);
    audio.addEventListener('play', () => {  // one clip at a time
      document.querySelectorAll('.clip audio').forEach((other) => { if (other !== audio) other.pause(); });
    });
    clip.querySelector('.clip-tools').before(audio);
    const save = clip.querySelector('.dl-btn');
    save.classList.toggle('hidden', !options.allowDownloads);
    save.addEventListener('click', () => download(audio.src, name));
    clip.querySelector('.btn--ghost').addEventListener('click', () => {
      release(clip);
      files.delete(clip);
      const { box } = folderFor(voice);
      clip.remove();
      if (!box.querySelector('.clip')) box.remove();
      if (!el.querySelector('.clip') && !running) removeBatch(el);
      zipBtn.disabled = !zipBtn.dataset.ready || !files.size;
    });
    await SMT.applyOutput(audio);
  }

  function addError(voice, text, message) {
    const error = document.createElement('p');
    error.className = 'clip-error';
    error.textContent = `Failed: ${message}`;
    row(voice, text).append(error);
  }

  /** All clips are made: the .zip can be downloaded. */
  function finish() {
    zipBtn.dataset.ready = '1';
    zipBtn.disabled = !files.size;
    if (!el.querySelector('.clip')) removeBatch(el);
    let kept = 0;  // the oldest go when there are too many
    for (const old of [...$('#clips').children]) {
      kept += old.querySelectorAll('.clip').length;
      if (kept > MAX_CLIPS && old !== el) removeBatch(old);
    }
  }

  zipBtn.addEventListener('click', async () => {
    zipBtn.disabled = true;
    try {
      const url = URL.createObjectURL(await ClipFiles.zip([...files.values()]));
      download(url, stampedName);
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    } finally {
      zipBtn.disabled = !files.size;
    }
  });

  $('#clips').prepend(el);
  $('#clips-card').classList.remove('hidden');
  return { add, addError, finish };
}

function release(clip) {
  const audio = clip.querySelector('audio');
  if (!audio) return;
  audio.pause();
  URL.revokeObjectURL(audio.src);
}

function removeBatch(el) {
  el.querySelectorAll('.clip').forEach(release);
  el.remove();
  $('#clips-card').classList.toggle('hidden', !$('#clips').children.length);
}

// Back on this tab: pick up new voices and changed settings
window.addEventListener('message', (e) => {
  if (e.origin === location.origin && e.data?.type === 'smt:shown') loadOptions();
});

loadOptions();
