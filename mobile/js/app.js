// Мона для телефона: всё работает в браузере, без сервера.
import { Brain, MODELS, saveLocalModel, getLocalModel, deleteLocalModel } from './llm.js';
import { Voice, Ears } from './speech.js';
import { parseSchedule, isReminderWithoutTime, formatDelay } from './reminders.js';
import { parseCommand, SEARCH_ENGINES } from './commands.js';

const $ = (id) => document.getElementById(id);

// ---------------- хранилище ----------------
const store = {
  get(key, def) {
    try { const v = localStorage.getItem('moeai.' + key); return v == null ? def : JSON.parse(v); } catch { return def; }
  },
  set(key, val) {
    try { localStorage.setItem('moeai.' + key, JSON.stringify(val)); } catch { /* память переполнена */ }
  },
};

const DEFAULT_PROMPT =
  'Ты — Мона, дружелюбная виртуальная собеседница. Всегда отвечай на русском языке, коротко (1–3 предложения), ' +
  'тепло и по делу. Если не знаешь ответа — честно скажи об этом.';

const cfg = Object.assign({
  model: '',            // id из MODELS или 'custom'
  gpu: false,
  tts: true,
  voice: '',
  rate: 1,
  pitch: 1.15,
  live2d: true,
  engine: 'yandex',
  prompt: '',           // пусто — характер по умолчанию
}, store.get('cfg', {}));
if (cfg.prompt && cfg.prompt.startsWith('Ты — Мона, дружелюбная виртуальная собеседница. Отвечай только')) cfg.prompt = '';
const saveCfg = () => store.set('cfg', cfg);

let history = store.get('history', []);           // [{role, content}]
let reminders = store.get('reminders', []);       // [{id, at, text}]
const saveHistory = () => store.set('history', history.slice(-60));
const saveReminders = () => store.set('reminders', reminders);

const brain = new Brain();
const voice = new Voice();
const ears = new Ears();
const radio = $('radio');
let radioStation = null;
let abort = null;
let voiceMode = false;

// ---------------- персонаж ----------------
const avatar = {
  frame: $('live2d'),
  sprite: $('sprite'),
  win() { try { return this.frame.contentWindow; } catch { return null; } },
  call(fn, ...args) {
    const w = this.win();
    if (w && w.__live2d_ready && typeof w[fn] === 'function') { try { w[fn](...args); } catch { /* ignore */ } }
  },
  show() {
    if (cfg.live2d) {
      if (!this.frame.src) this.frame.src = 'vendor/live2d/live2d.html?model=' + encodeURIComponent('../../model/mao_pro.model3.json');
      this.frame.hidden = false;
      this.sprite.hidden = true;
    } else {
      this.frame.hidden = true;
      this.frame.removeAttribute('src');
      this.sprite.hidden = false;
    }
  },
  talk(on) { this.call(on ? 'live2dStartTalking' : 'live2dStopTalking'); },
  emotion(name) { this.call('live2dSetEmotion', name); },
  gesture(name) { this.call('live2dPlayGesture', name); },
};

const EMO = [
  ['happy', /(рад|ура|отлично|здорово|класс|люблю|спасибо|привет|хаха|ахах|😊|😄|🙂)/iu],
  ['sad', /(жаль|грустн|печаль|извини|прости|сожале|😢)/iu],
  ['surprised', /(ого|вау|неужели|правда\?|удивительно|😮)/iu],
  ['angry', /(злит|бесит|возмутительно|😠)/iu],
  ['shy', /(смущ|стесня|☺️)/iu],
];
const guessEmotion = (t) => (EMO.find(([, re]) => re.test(t)) || ['neutral'])[0];

// ---------------- интерфейс ----------------
function setState(text, kind = '') {
  const s = $('state');
  s.textContent = text;
  s.className = 'state ' + kind;
}
const idleState = () => setState(brain.ready ? 'на связи' : 'нет модели');

let bubbleTimer = 0;
function bubble(text, ms = 6000) {
  const b = $('bubble');
  b.textContent = text.length > 90 ? text.slice(0, 87) + '…' : text;
  b.hidden = false;
  clearTimeout(bubbleTimer);
  bubbleTimer = setTimeout(() => { b.hidden = true; }, ms);
}

const URL_RE = /https?:\/\/[^\s<>"«»]+/gu;
function fillText(el, text) {
  el.textContent = '';
  let last = 0;
  for (const m of text.matchAll(URL_RE)) {
    el.append(text.slice(last, m.index));
    const a = document.createElement('a');
    a.href = m[0]; a.target = '_blank'; a.rel = 'noopener'; a.textContent = m[0];
    el.append(a);
    last = m.index + m[0].length;
  }
  el.append(text.slice(last));
}

function addMsg(kind, text) {
  const li = document.createElement('li');
  li.className = 'msg ' + kind;
  fillText(li, text);
  $('log').append(li);
  li.scrollIntoView({ block: 'end' });
  return li;
}

function renderHistory() {
  $('log').textContent = '';
  if (!history.length) addMsg('sys', 'Напишите что-нибудь или нажмите на микрофон. Можно попросить: «напомни через 20 минут выпить чай», «включи радио», «найди в интернете рецепт блинов».');
  for (const m of history) addMsg(m.role === 'user' ? 'me' : 'mona', m.content);
}

function busy(on) {
  $('btnSend').hidden = on;
  $('btnStop').hidden = !on;
}

// ---------------- ответы ----------------
function say(text, { save = true, speak = true } = {}) {
  addMsg('mona', text);
  if (save) { history.push({ role: 'assistant', content: text }); saveHistory(); }
  if (text.length <= 60) bubble(text, 4000);
  avatar.emotion(guessEmotion(text));
  if (speak && cfg.tts) voice.speak(text);
}

function openLink(url, label) {
  // ссылка в чате работает всегда; окно открываем, если браузер позволит
  try { window.open(url, '_blank', 'noopener'); } catch { /* заблокировано */ }
  say(`${label}: ${url}`, { speak: false });
  if (cfg.tts) voice.speak(label);
}

function runCommand(cmd) {
  switch (cmd.kind) {
    case 'stop':
      stopAll();
      bubble('🤐', 1500);
      return true;
    case 'radio_stop':
      radio.pause(); radio.removeAttribute('src'); radio.load();
      say(radioStation ? `Выключила ${radioStation.name}.` : 'Радио и так не играет.');
      radioStation = null;
      return true;
    case 'radio_status':
      say(radioStation && !radio.paused ? `Сейчас играет ${radioStation.name}.` : 'Сейчас ничего не играет. Скажи «включи радио».');
      return true;
    case 'radio_play': {
      const st = cmd.station || radioStation || { name: 'Европа Плюс', url: 'https://ep128.hostingradio.ru:8030/ep128' };
      voice.stop();
      radioStation = st;
      radio.src = st.url;
      radio.volume = 0.7;
      radio.play().then(() => {
        say(`Включила ${st.name}. Скажи «выключи радио», чтобы остановить.`, { speak: false });
        bubble(`📻 ${st.name}`);
        avatar.gesture('dance');
      }).catch(() => say(`Не получилось включить ${st.name}: станция недоступна или браузер не разрешил звук. Нажми на микрофон или отправь сообщение ещё раз.`, { speak: false }));
      return true;
    }
    case 'search': {
      if (!cmd.query) { say('Что поискать?'); return true; }
      openLink(SEARCH_ENGINES[cfg.engine] + encodeURIComponent(cmd.query), `Ищу «${cmd.query}»`);
      return true;
    }
    case 'movie': {
      const q = (cmd.query ? cmd.query + ' ' : '') + 'смотреть онлайн';
      openLink(SEARCH_ENGINES[cfg.engine] + encodeURIComponent(q), cmd.query ? `Ищу фильм «${cmd.query}»` : 'Ищу, что посмотреть');
      return true;
    }
    case 'open_url':
      openLink(cmd.url, 'Открываю');
      return true;
  }
  return false;
}

function scheduleFrom(text, lenient = false) {
  const tasks = parseSchedule(text, lenient);
  if (!tasks.length) return '';
  const lines = [];
  for (const t of tasks) {
    const at = Date.now() + t.delay * 1000;
    reminders.push({ id: Math.random().toString(36).slice(2), at, text: t.text });
    lines.push(`${fmtWhen(at)} (через ${formatDelay(t.delay)}) — ${t.text}`);
  }
  reminders.sort((a, b) => a.at - b.at);
  saveReminders();
  renderReminders();
  askNotifyPermission();
  return lines.length > 1
    ? 'Хорошо, напомню:\n' + lines.map((l) => '• ' + l).join('\n')
    : 'Хорошо, напомню: ' + lines[0];
}

function fmtWhen(at) {
  const d = new Date(at), now = new Date();
  const hm = d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
  if (d.toDateString() === now.toDateString()) return hm;
  const tmr = new Date(now); tmr.setDate(now.getDate() + 1);
  if (d.toDateString() === tmr.toDateString()) return 'завтра ' + hm;
  return d.toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit' }) + ' ' + hm;
}

function systemPrompt() {
  const now = new Date().toLocaleString('ru-RU', { weekday: 'long', day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' });
  return `${cfg.prompt || DEFAULT_PROMPT}\nСейчас ${now}.`;
}

async function ask(text) {
  text = text.trim();
  if (!text) return;
  if (!history.length) $('log').textContent = '';
  addMsg('me', text);
  history.push({ role: 'user', content: text });
  saveHistory();

  const cmd = parseCommand(text);
  if (cmd && runCommand(cmd)) return afterReply();

  const confirm = scheduleFrom(text);
  if (confirm) { say(confirm); avatar.gesture('nod'); return afterReply(); }
  if (isReminderWithoutTime(text)) {
    say('Когда напомнить? Скажи со временем, например: «напомни через 30 минут купить хлеб» или «напомни в 18:00 позвонить маме».');
    return afterReply();
  }

  if (!brain.ready) {
    say('Мой «мозг» ещё не загружен. Открой настройки → «Сменить модель».', { save: false });
    return afterReply();
  }

  // контекст: системная подсказка + последние реплики (влезает в 2048 токенов)
  const msgs = [{ role: 'system', content: systemPrompt() }, ...history.slice(-12)];
  const li = addMsg('mona', '');
  const span = document.createElement('span');
  span.className = 'typing';
  li.append(span);
  abort = new AbortController();
  busy(true);
  setState('думает…', 'busy');
  avatar.emotion('thinking');
  let answer = '';
  try {
    answer = await brain.chat(msgs, {
      signal: abort.signal,
      onToken: (t) => { span.textContent = t; li.scrollIntoView({ block: 'end' }); },
    });
  } catch (e) {
    answer = '';
    li.remove();
    addMsg('sys', 'Ошибка нейросети: ' + (e && e.message ? e.message : e));
  }
  abort = null;
  busy(false);
  if (answer) {
    li.remove();
    say(answer);
  } else if (li.isConnected) {
    li.remove();
  }
  afterReply();
}

function afterReply() {
  if (voice.speaking) setState('говорит…', 'busy');
  else idleState();
  if (voiceMode && !voice.speaking) setTimeout(listenLoop, 400);
}

function stopAll() {
  if (abort) abort.abort();
  voice.stop();
  if (!radio.paused) { radio.pause(); radioStation = null; }
  avatar.talk(false);
}

// ---------------- голосовой разговор ----------------
let idleTimer = 0;
function setVoiceMode(on) {
  voiceMode = on;
  $('btnMic').classList.toggle('on', on);
  clearTimeout(idleTimer);
  if (on) {
    voice.stop();
    listenLoop();
  } else {
    ears.stop();
    idleState();
  }
}

async function listenLoop() {
  if (!voiceMode || abort || voice.speaking) return;
  clearTimeout(idleTimer);
  // две минуты тишины — выключаем микрофон
  idleTimer = setTimeout(() => { if (voiceMode) { setVoiceMode(false); bubble('Выключила микрофон: долго было тихо.'); } }, 120000);
  setState('слушает…', 'listen');
  let text = '';
  try {
    text = await ears.listen({ onInterim: (t) => { $('text').value = t; } });
  } catch (e) {
    setVoiceMode(false);
    addMsg('sys', e.message || String(e));
    return;
  }
  $('text').value = '';
  if (!voiceMode) return;
  if (text) await ask(text);
  else setTimeout(listenLoop, 200);
}

voice.onStart = () => { avatar.talk(true); setState('говорит…', 'busy'); };
voice.onEnd = () => { avatar.talk(false); idleState(); if (voiceMode) setTimeout(listenLoop, 500); };

// ---------------- напоминания ----------------
function renderReminders() {
  const ul = $('remList');
  ul.textContent = '';
  if (!reminders.length) {
    const li = document.createElement('li');
    li.className = 'empty';
    li.textContent = 'Пока ничего не запланировано';
    ul.append(li);
  }
  for (const r of reminders) {
    const li = document.createElement('li');
    const when = document.createElement('span'); when.className = 'when'; when.textContent = fmtWhen(r.at);
    const what = document.createElement('span'); what.className = 'what'; what.textContent = r.text;
    const del = document.createElement('button'); del.textContent = '×'; del.setAttribute('aria-label', 'Удалить');
    del.onclick = () => { reminders = reminders.filter((x) => x.id !== r.id); saveReminders(); renderReminders(); };
    li.append(when, what, del);
    ul.append(li);
  }
  const b = $('remBadge');
  b.hidden = !reminders.length;
  b.textContent = reminders.length;
}

function askNotifyPermission() {
  if ('Notification' in window && Notification.permission === 'default') {
    Notification.requestPermission().catch(() => {});
  }
}

async function notify(text) {
  if (!('Notification' in window) || Notification.permission !== 'granted') return;
  try {
    const reg = await navigator.serviceWorker?.getRegistration();
    const opts = { body: text, icon: 'icons/icon-192.png', badge: 'icons/icon-192.png', tag: 'moeai-' + Date.now(), vibrate: [200, 100, 200] };
    if (reg) await reg.showNotification('Мона напоминает', opts);
    else new Notification('Мона напоминает', opts);
  } catch { /* уведомления недоступны */ }
}

function checkReminders() {
  const now = Date.now();
  const due = reminders.filter((r) => r.at <= now);
  if (!due.length) return;
  reminders = reminders.filter((r) => r.at > now);
  saveReminders();
  renderReminders();
  for (const r of due) {
    const late = now - r.at > 5 * 60000 ? ` (было на ${fmtWhen(r.at)})` : '';
    say(`⏰ Напоминаю: ${r.text}${late}`);
    notify(r.text);
    navigator.vibrate?.([300, 120, 300]);
  }
  avatar.gesture('wave');
}

// ---------------- загрузка модели ----------------
function mb(n) { return (n / 1048576).toFixed(0) + ' МБ'; }

function renderModelChoice() {
  const box = $('modelList');
  box.textContent = '';
  const current = cfg.model && cfg.model !== 'custom' ? cfg.model : MODELS[0].id;
  for (const m of MODELS) {
    const lab = document.createElement('label');
    lab.className = 'model';
    const inp = document.createElement('input');
    inp.type = 'radio'; inp.name = 'model'; inp.value = m.id; inp.checked = m.id === current;
    const d = document.createElement('div');
    const b = document.createElement('b'); b.textContent = m.title;
    const s = document.createElement('span'); s.className = 'size'; s.textContent = mb(m.size);
    const sm = document.createElement('small'); sm.textContent = ' ' + m.note;
    d.append(b, s, sm);
    lab.append(inp, d);
    box.append(lab);
  }
}

function showSetup(errText = '') {
  renderModelChoice();
  $('setup').hidden = false;
  $('progress').hidden = true;
  $('btnDownload').disabled = false;
  $('setupErr').hidden = !errText;
  $('setupErr').textContent = errText;
}

async function loadBrain(source, { fromSetup = false } = {}) {
  const prog = $('progress');
  if (fromSetup) { prog.hidden = false; $('btnDownload').disabled = true; $('setupErr').hidden = true; }
  setState('загружает мозг…', 'busy');
  let wake = null;
  try { wake = await navigator.wakeLock?.request('screen'); } catch { /* не страшно */ }
  try { await navigator.storage?.persist?.(); } catch { /* не страшно */ }
  const t0 = Date.now();
  try {
    await brain.load(source, {
      useGpu: cfg.gpu,
      onProgress: ({ loaded, total }) => {
        const pct = total ? Math.min(100, (loaded / total) * 100) : 0;
        $('progFill').style.width = pct.toFixed(1) + '%';
        const sec = (Date.now() - t0) / 1000;
        const speed = sec > 1 ? loaded / sec : 0;
        const left = speed && total ? Math.max(0, (total - loaded) / speed) : 0;
        $('progText').textContent = total && loaded >= total
          ? 'Скачано. Запускаю нейросеть…'
          : total
          ? `${mb(loaded)} из ${mb(total)}` + (speed ? ` · ${(speed / 1048576).toFixed(1)} МБ/с` : '') + (left > 5 ? ` · осталось ~${Math.ceil(left / 60)} мин` : '')
          : `Загружено ${mb(loaded)}`;
        setState(total ? `загружает мозг… ${pct.toFixed(0)}%` : 'загружает мозг…', 'busy');
      },
    });
    cfg.model = typeof source === 'string' ? source : 'custom';
    saveCfg();
    $('setup').hidden = true;
    idleState();
    updateModelInfo();
    return true;
  } catch (e) {
    const msg = String(e && e.message ? e.message : e);
    const nice = /memory|allocate|out of bounds|OOM/i.test(msg)
      ? 'Не хватило памяти телефона. Попробуйте «Быструю» модель или закройте другие приложения.'
      : /fetch|network|Failed to fetch|NetworkError/i.test(msg)
        ? 'Не удалось скачать модель: проверьте интернет. Скачивание продолжится с того же места.'
        : 'Не удалось загрузить модель: ' + msg;
    if (fromSetup || !$('setup').hidden) showSetup(nice);
    else addMsg('sys', nice);
    idleState();
    return false;
  } finally {
    try { await wake?.release(); } catch { /* ignore */ }
  }
}

async function bootBrain() {
  if (!cfg.model) { showSetup(); idleState(); return; }
  if (cfg.model === 'custom') {
    let file = null;
    try { file = await getLocalModel(); } catch { /* нет IndexedDB */ }
    if (!file) { showSetup('Свой файл модели не найден. Выберите его заново или скачайте модель.'); return; }
    await loadBrain(file);
  } else {
    await loadBrain(cfg.model);
  }
}

function updateModelInfo() {
  const m = MODELS.find((x) => x.id === cfg.model);
  $('modelInfo').textContent = brain.ready
    ? `Загружена: ${m ? m.title : 'свой файл .gguf'}.`
    : 'Модель не загружена.';
  navigator.storage?.estimate?.().then(({ usage }) => {
    if (usage) $('storageInfo').textContent = `Занято в телефоне: ${mb(usage)}.`;
  }).catch(() => {});
}

// ---------------- настройки ----------------
function fillVoices() {
  const sel = $('optVoice');
  sel.textContent = '';
  const list = voice.voices();
  if (!list.length) {
    const o = document.createElement('option');
    o.textContent = voice.available ? 'русских голосов нет' : 'озвучка недоступна';
    sel.append(o); sel.disabled = true; return;
  }
  sel.disabled = false;
  for (const v of list) {
    const o = document.createElement('option');
    o.value = v.name; o.textContent = v.name.replace(/^(Microsoft|Google)\s+/, '');
    o.selected = voice.voice && v.name === voice.voice.name;
    sel.append(o);
  }
}

function openSheet(id) {
  $(id).hidden = false;
  if (id === 'settings') {
    $('optGpu').checked = cfg.gpu;
    $('optTts').checked = cfg.tts;
    $('optRate').value = cfg.rate;
    $('optPitch').value = cfg.pitch;
    $('optLive2d').checked = cfg.live2d;
    $('optEngine').value = cfg.engine;
    $('optPrompt').value = cfg.prompt || DEFAULT_PROMPT;
    fillVoices();
    updateModelInfo();
  }
}

for (const s of document.querySelectorAll('.sheet:not(.full)')) {
  s.addEventListener('click', (e) => { if (e.target === s || e.target.closest('[data-close]')) s.hidden = true; });
}

$('btnSettings').onclick = () => openSheet('settings');
$('btnReminders').onclick = () => { renderReminders(); openSheet('reminders'); };
$('optGpu').onchange = (e) => { cfg.gpu = e.target.checked; saveCfg(); $('modelInfo').textContent = 'Изменение вступит в силу после перезапуска приложения.'; };
$('optTts').onchange = (e) => { cfg.tts = e.target.checked; saveCfg(); if (!cfg.tts) voice.stop(); };
$('optVoice').onchange = (e) => { cfg.voice = e.target.value; voice.setVoice(cfg.voice); saveCfg(); };
$('optRate').oninput = (e) => { cfg.rate = voice.rate = +e.target.value; saveCfg(); };
$('optPitch').oninput = (e) => { cfg.pitch = voice.pitch = +e.target.value; saveCfg(); };
$('optLive2d').onchange = (e) => { cfg.live2d = e.target.checked; saveCfg(); avatar.show(); };
$('optEngine').onchange = (e) => { cfg.engine = e.target.value; saveCfg(); };
$('optPrompt').onchange = (e) => { const v = e.target.value.trim(); cfg.prompt = v === DEFAULT_PROMPT ? '' : v; saveCfg(); };
$('btnTestVoice').onclick = () => { voice.stop(); voice.speak('Привет! Так звучит мой голос.'); };
$('btnClear').onclick = () => { history = []; saveHistory(); renderHistory(); $('settings').hidden = true; bubble('Начнём сначала!'); };
$('btnChangeModel').onclick = () => { $('settings').hidden = true; showSetup(); };
$('btnDeleteModel').onclick = async () => {
  const b = $('btnDeleteModel');
  if (b.dataset.sure !== '1') { b.dataset.sure = '1'; b.textContent = 'Точно удалить? Нажмите ещё раз'; return; }
  b.dataset.sure = ''; b.textContent = 'Удалить скачанную модель';
  await brain.unload();
  try {
    const root = await navigator.storage.getDirectory();
    for await (const name of root.keys()) await root.removeEntry(name, { recursive: true });
  } catch { /* OPFS недоступен */ }
  try { await deleteLocalModel(); } catch { /* ignore */ }
  try { for (const k of await caches.keys()) if (!k.startsWith('moeai-app')) await caches.delete(k); } catch { /* ignore */ }
  cfg.model = ''; saveCfg();
  $('settings').hidden = true;
  showSetup();
  idleState();
};

// ---------------- первый запуск ----------------
$('btnDownload').onclick = () => {
  const id = document.querySelector('input[name=model]:checked')?.value || MODELS[0].id;
  loadBrain(id, { fromSetup: true });
};
$('fileModel').onchange = async (e) => {
  const f = e.target.files && e.target.files[0];
  e.target.value = '';
  if (!f) return;
  // файл модели GGUF начинается с сигнатуры «GGUF»
  let magic = '';
  try { magic = new TextDecoder().decode(await f.slice(0, 4).arrayBuffer()); } catch { /* не прочитался */ }
  if (magic !== 'GGUF') { showSetup(`«${f.name}» — не модель .gguf. Выберите файл с расширением .gguf.`); return; }
  $('progress').hidden = false;
  $('progText').textContent = 'Копирую файл в память приложения…';
  try { await saveLocalModel(f); } catch { /* не страшно: загрузим только на этот раз */ }
  const ok = await loadBrain(f, { fromSetup: true });
  if (ok) addMsg('sys', `Загружен свой файл: ${f.name}`);
};

// ---------------- ввод ----------------
const ta = $('text');
const autosize = () => { ta.style.height = 'auto'; ta.style.height = Math.min(ta.scrollHeight, 120) + 'px'; };
ta.addEventListener('input', autosize);
ta.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); $('form').requestSubmit(); }
});
$('form').onsubmit = (e) => {
  e.preventDefault();
  if (abort) return;
  const t = ta.value;
  ta.value = '';
  autosize();
  voice.stop();
  ask(t);
};
$('btnStop').onclick = () => stopAll();
$('btnMic').onclick = () => {
  if (!ears.available) { addMsg('sys', 'Этот браузер не умеет распознавать речь. Откройте Мону в Chrome.'); return; }
  setVoiceMode(!voiceMode);
};
$('remForm').onsubmit = (e) => {
  e.preventDefault();
  const inp = $('remText');
  const text = inp.value.trim();
  if (!text) return;
  const res = scheduleFrom(text, true);
  $('remHint').textContent = res ? '' : 'Не поняла время. Примеры: «через 20 минут чай», «в 18:30 позвонить маме», «завтра в 9 зарядка».';
  if (res) inp.value = '';
};
$('stage').addEventListener('click', () => avatar.call('live2dTap'));

// ---------------- запуск ----------------
voice.rate = cfg.rate;
voice.pitch = cfg.pitch;
if (cfg.voice) voice.setVoice(cfg.voice);
window.speechSynthesis?.addEventListener?.('voiceschanged', () => { if (cfg.voice) voice.setVoice(cfg.voice); });

avatar.show();
renderHistory();
renderReminders();
setInterval(checkReminders, 5000);
checkReminders();
document.addEventListener('visibilitychange', () => { if (!document.hidden) checkReminders(); });

if ('serviceWorker' in navigator && location.protocol !== 'file:') {
  navigator.serviceWorker.register('sw.js').catch(() => { /* офлайн-режим недоступен */ });
}

bootBrain().then(() => {
  if (brain.ready && !history.length) bubble('Привет! Я Мона. Поболтаем?');
});
