/* Create: any voice + any words = a clip to play and download. API: app/create/main.py */

const $ = (sel) => document.querySelector(sel);
const MAX_CLIPS = 30;

let options = { voices: [], allowDownloads: true, maxText: 5000 };
let clipCount = 0;

function remembered(key, value) {
  try {
    if (value === undefined) return localStorage.getItem(key) || '';
    localStorage.setItem(key, value);
  } catch (e) { /* not remembered */ }
  return '';
}

function currentVoice() {
  return options.voices.find((v) => v.id === $('#voice-select').value);
}

// ---- Choices ----------------------------------------------------------------------

async function loadOptions() {
  options = await SMT.request('api/options');
  const select = $('#voice-select');
  const keep = select.value || remembered('smt.create.voice');
  select.innerHTML = '';
  for (const group of ['Trained here', 'Added models', 'Piper server', 'Stock']) {
    const voices = options.voices.filter((v) => v.group === group);
    if (!voices.length) continue;
    const box = document.createElement('optgroup');
    box.label = group;
    voices.forEach((v) => box.append(new Option(v.label, v.id)));
    select.append(box);
  }
  if (options.voices.some((v) => v.id === keep)) select.value = keep;
  $('#text').maxLength = options.maxText;
  document.querySelectorAll('.dl-btn').forEach((b) => b.classList.toggle('hidden', !options.allowDownloads));
  document.querySelectorAll('.clip audio').forEach((a) => SMT.applyDownloads(a, options.allowDownloads));
  showVoice();
}

/** The chosen voice's own settings: its speakers and its remembered speed. */
function showVoice() {
  const voice = currentVoice();
  if (!voice) return;
  const speakers = $('#speaker-select');
  const keep = speakers.dataset.voice === voice.id ? speakers.value : '0';
  speakers.dataset.voice = voice.id;
  speakers.innerHTML = '';
  for (let i = 0; i < voice.speakers; i += 1) speakers.add(new Option(`Speaker ${i + 1}`, String(i)));
  speakers.value = keep;
  $('#speaker-field').classList.toggle('hidden', voice.speakers < 2);
  $('#speed-field').classList.toggle('hidden', voice.remote);  // a Piper server has its own speed
  // Same key as the Voices tab and the Test Lab, so a voice has one speed everywhere
  $('#speed').value = Number(remembered(`speed:${voice.speedKey}`)) || 100;
  $('#speed-value').textContent = `${$('#speed').value}%`;
}

$('#voice-select').addEventListener('change', (e) => {
  remembered('smt.create.voice', e.target.value);
  showVoice();
});

$('#speed').addEventListener('input', (e) => {
  $('#speed-value').textContent = `${e.target.value}%`;
  if (currentVoice()) remembered(`speed:${currentVoice().speedKey}`, e.target.value);
});

$('#text').value = remembered('smt.create.text');
$('#text').addEventListener('input', (e) => remembered('smt.create.text', e.target.value));
$('#text').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $('#speak-form').requestSubmit(); }
});

// ---- Speak ------------------------------------------------------------------------

$('#speak-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const voice = currentVoice();
  const text = $('#text').value.trim();
  if (!voice || $('#speak-btn').disabled) return;
  if (!text) {
    $('#status').textContent = 'Type something first.';
    $('#text').focus();
    return;
  }
  const audio = document.createElement('audio');
  SMT.unlockAudio(audio);  // phones: in the tap, before any await
  $('#speak-btn').disabled = true;
  $('#status').textContent = 'Making the clip…';
  try {
    const wav = await SMT.request('api/speak', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ voice: voice.id, text, speed: Number($('#speed').value), speaker: Number($('#speaker-select').value) || 0 }),
    });
    $('#status').textContent = '';
    await addClip(audio, wav, voice, text);
  } catch (err) {
    $('#status').textContent = '';
    SMT.showError(err.message);
  } finally {
    $('#speak-btn').disabled = false;
  }
});

/** tony-hello-there-how-are-3.wav */
function fileName(voice, text) {
  const slug = (s) => s.toLowerCase().replace(/<[^>]*>/g, ' ').replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-+|-+$/g, '');
  const name = slug(voice.file.replace(/^[a-z]{2}_[A-Z]{2}-/, '').replace(/-(x_low|low|medium|high)$/, ''));
  return `${[name, slug(text).split('-').slice(0, 5).join('-').slice(0, 60), clipCount].filter(Boolean).join('-')}.wav`;
}

async function addClip(audio, wav, voice, text) {
  clipCount += 1;
  const url = URL.createObjectURL(wav);
  const clip = document.createElement('div');
  clip.className = 'clip';
  clip.innerHTML = `
    <p class="clip-words"></p>
    <p class="clip-voice hint"></p>
    <div class="clip-tools">
      <a class="btn btn--secondary dl-btn">⬇ Download</a>
      <button type="button" class="btn btn--ghost" aria-label="Remove clip">✕</button>
    </div>`;
  clip.querySelector('.clip-words').textContent = text;
  clip.querySelector('.clip-voice').textContent = voice.label;
  const download = clip.querySelector('.dl-btn');
  download.href = url;
  download.download = fileName(voice, text);
  download.classList.toggle('hidden', !options.allowDownloads);
  clip.querySelector('button').addEventListener('click', () => removeClip(clip));

  audio.controls = true;
  audio.src = url;
  SMT.applyDownloads(audio, options.allowDownloads);
  audio.addEventListener('play', () => {  // one clip at a time
    document.querySelectorAll('.clip audio').forEach((other) => { if (other !== audio) other.pause(); });
  });
  clip.querySelector('.clip-tools').before(audio);
  $('#clips').prepend(clip);
  $('#clips-card').classList.remove('hidden');
  while ($('#clips').children.length > MAX_CLIPS) removeClip($('#clips').lastElementChild);

  await SMT.applyOutput(audio);
  audio.play().catch(() => { /* the browser wants another tap: the player is right there */ });
}

function removeClip(clip) {
  const audio = clip.querySelector('audio');
  audio.pause();
  URL.revokeObjectURL(audio.src);
  clip.remove();
  $('#clips-card').classList.toggle('hidden', !$('#clips').children.length);
}

// Back on this tab: pick up new voices and changed settings
window.addEventListener('message', (e) => {
  if (e.origin === location.origin && e.data?.type === 'smt:shown') loadOptions();
});

loadOptions();
