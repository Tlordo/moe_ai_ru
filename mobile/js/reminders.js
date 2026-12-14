// Разбор напоминаний из свободного текста (порт app/reminders.py).
//   «напомни через час сходить в магазин», «разбуди меня в семь утра»,
//   «напомни завтра в 9 позвонить маме», «через 20 минут чай».
// В JS \b не понимает кириллицу, поэтому границы слов задаются через \p{L}.

const B = '(?<![\\p{L}\\d_])';   // начало слова
const E = '(?![\\p{L}\\d_])';    // конец слова
const rx = (src, flags = '') => new RegExp(src, 'iu' + flags);

const WORD_NUM = {
  'ноль': 0, 'один': 1, 'одну': 1, 'одна': 1, 'два': 2, 'две': 2, 'пару': 2, 'пара': 2,
  'три': 3, 'четыре': 4, 'пять': 5, 'шесть': 6, 'семь': 7, 'восемь': 8, 'девять': 9,
  'десять': 10, 'одиннадцать': 11, 'двенадцать': 12, 'тринадцать': 13, 'четырнадцать': 14,
  'пятнадцать': 15, 'шестнадцать': 16, 'семнадцать': 17, 'восемнадцать': 18,
  'девятнадцать': 19, 'двадцать': 20, 'тридцать': 30, 'сорок': 40, 'пятьдесят': 50,
  'шестьдесят': 60,
};
const UNIT_SEC = {
  'секунд': 1, 'секунду': 1, 'секунды': 1, 'секунда': 1, 'сек': 1,
  'минут': 60, 'минуту': 60, 'минуты': 60, 'минута': 60, 'мин': 60,
  'час': 3600, 'часа': 3600, 'часов': 3600,
  'день': 86400, 'дня': 86400, 'дней': 86400, 'сутки': 86400, 'суток': 86400,
  'неделю': 604800, 'недели': 604800, 'недель': 604800, 'неделя': 604800,
};
const alt = (obj) => Object.keys(obj).sort((a, b) => b.length - a.length).join('|');
const UNIT = alt(UNIT_SEC);
const NUMW = alt(WORD_NUM);

const HALF_RE = rx(`через\\s+(?:полтора|полторы)\\s+(часа|час|часов|минуты|минут|минуту|дня|день|дней)${E}`, 'g');
const HALFHOUR_RE = rx('через\\s+полчаса', 'g');
const NUM_RE = rx(`через\\s+(?:(\\d+)|(${NUMW}))\\s*(${UNIT})${E}`, 'g');
const BARE_RE = rx(`через\\s+(${UNIT})${E}`, 'g');
const TAIL_RE = rx(`^[\\s,и]+(?:(\\d+)|(${NUMW}))\\s*(${UNIT})${E}`);

const REQUEST_RE = rx(`${B}(напомни|напоминай|напоминание|напомнить|напомнишь|разбуди|разбудить|будильник|сообщи|предупреди|подскажи)${E}`);
const WAKE_RE = rx(`${B}(разбуди\\p{L}*|будильник\\p{L}*)`);
const INTENT_RE = rx(`${B}(надо|нужно|должен|должна|должно|не забудь|незабудь)${E}`);
const ASK_RE = rx('^\\s*(?:пожалуйста[\\s,]*)?(?:напомни|разбуди|поставь\\s+будильник)' + E);

const parseNum = (d, w) => d != null ? parseInt(d, 10) : (w != null ? WORD_NUM[w.toLowerCase()] : undefined);
const unitSec = (u) => UNIT_SEC[(u || '').toLowerCase()] || 0;

function collectMatches(src) {
  const found = [];
  const occ = [];
  const overlaps = (s, e) => occ.some(([os, oe]) => !(e <= os || s >= oe));
  const add = (sec, m) => {
    const s = m.index, e = m.index + m[0].length;
    if (sec > 0 && !overlaps(s, e)) { found.push({ sec, s, e, text: m[0] }); occ.push([s, e]); }
  };
  for (const m of src.matchAll(HALF_RE)) add(Math.floor(unitSec(m[1]) * 1.5), m);
  for (const m of src.matchAll(HALFHOUR_RE)) add(1800, m);
  for (const m of src.matchAll(NUM_RE)) add((parseNum(m[1], m[2]) || 0) * unitSec(m[3]), m);
  for (const m of src.matchAll(BARE_RE)) add(unitSec(m[1]), m);
  found.sort((a, b) => a.s - b.s);
  // «через 1 час 30 минут»
  const ext = found.map((m) => {
    let total = m.sec, end = m.e;
    for (;;) {
      const t = TAIL_RE.exec(src.slice(end));
      if (!t) break;
      const sec = (parseNum(t[1], t[2]) || 0) * unitSec(t[3]);
      if (sec <= 0) break;
      total += sec; end += t[0].length;
    }
    return end !== m.e ? { sec: total, s: m.s, e: end, text: src.slice(m.s, end).trim() } : m;
  }).sort((a, b) => a.s - b.s || (b.e - b.s) - (a.e - a.s));
  const filtered = [];
  let lastEnd = -1;
  for (const m of ext) { if (m.s >= lastEnd) { filtered.push(m); lastEnd = m.e; } }
  // склеиваем соседние («через час и 20 минут»)
  const merged = [];
  for (let i = 0; i < filtered.length;) {
    const cur = filtered[i];
    let total = cur.sec, end = cur.e, j = i + 1;
    while (j < filtered.length && /^[\s,и]+$/u.test(src.slice(end, filtered[j].s))) {
      total += filtered[j].sec; end = filtered[j].e; j++;
    }
    merged.push({ sec: total, s: cur.s, e: end, text: src.slice(cur.s, end).trim() });
    i = j;
  }
  return merged;
}

function extractExplicit(src) {
  const pats = [
    rx(`${B}(?:с\\s+фразой|со\\s+словами|с\\s+текстом|с\\s+сообщением)\\s+(.+)$`),
    rx(`${B}(?:и\\s+скажи|скажи|и\\s+произнеси|произнеси|и\\s+сообщи)\\s+(.+)$`),
  ];
  for (const p of pats) {
    const m = p.exec(src);
    if (m) { const t = clean(m[1]); if (t) return t; }
  }
  return '';
}

function clean(text) {
  let t = (text || '').trim();
  const sub = (re, r = '') => { t = t.replace(re, r); };
  sub(rx('^(?:пожалуйста\\s*[,.]?\\s*)+'));
  sub(rx(`^(?:послезавтра|завтра|сегодня)${E}[\\s,]*`));
  sub(rx('^(?:напомни(?:\\s+мне)?|напоминай|напомнить|разбуди(?:\\s+меня)?|разбудить|поставь\\s+будильник(?:\\s+на)?|сообщи(?:\\s+мне)?|предупреди(?:\\s+меня)?|подскажи(?:\\s+мне)?)\\s*[,:-]?\\s*'));
  sub(rx('^(?:мне\\s+)?(?:нужно\\s+)?(?:надо\\s+)?(?:пожалуйста\\s+)?'));
  sub(rx('^(?:я\\s+)?должен\\s+(?:буду\\s+)?'));
  sub(rx('^(?:что\\s+)'));
  sub(rx('^(?:мне\\s+)?(?:нужно\\s+)?(?:надо\\s+)?'));
  sub(rx('^(?:а\\s+потом\\s+)'));
  sub(rx(`${B}(?:напомни|напоминай|напомнить|разбуди|разбудить|сообщи|предупреди|подскажи|будильник)${E}`, 'g'));
  sub(/\s{2,}/gu, ' ');
  sub(/\s+([,.;!?])/gu, '$1');
  sub(/([,;])\s*([,;])+/gu, '$1');
  t = t.replace(/^[\s,;.\-:!?]+|[\s,;.\-:!?]+$/gu, '');
  t = t.replace(rx(`${B}(?:а|и)$`), '').replace(/^[\s,;.\-:!?]+|[\s,;.\-:!?]+$/gu, '');
  if (!t || ['что', 'чтобы', 'про', 'о'].includes(t.toLowerCase())) return '';
  return t.slice(0, 200).trim();
}

// ---------- абсолютное время ----------
const ABS_RE = rx(`${B}(?:(?:в|к|на)\\s+)?(\\d{1,2}):(\\d{2})\\s*(?:час(?:ов|а)?\\.?)?\\s*(утра|вечера|дня|ночи)?${E}`, 'g');
const ABS_HOUR_RE = rx(`${B}(?:в|к|на)\\s+(\\d{1,2})\\s*(?:час(?:ов|а)?\\.?)?\\s*(утра|вечера|дня|ночи)?${E}`, 'g');
const ABS_SPACE_RE = rx(`${B}(?:в|к|на)\\s+(\\d{1,2})[\\s\\-.](\\d{2})${E}`, 'g');
const ABS_WORD_RE = rx(`${B}(?:в|к|на)\\s+(${NUMW}|час)\\s*(?:час(?:ов|а)?\\.?)?\\s*(утра|вечера|дня|ночи)?${E}`, 'g');
const NOON_RE = rx(`${B}(?:в|к|на)\\s+полдень${E}`, 'g');
const MIDNIGHT_RE = rx(`${B}(?:в|к|на)\\s+полночь${E}`, 'g');

function resolveAbs(h, mi, dp, now, dayOffset) {
  if (mi < 0 || mi > 59 || h < 0 || h > 23) return null;
  dp = (dp || '').toLowerCase();
  if (dp === 'вечера' || dp === 'дня') { if (h < 12) h += 12; }
  else if (dp === 'ночи') { if (h === 12) h = 0; else if (h >= 9 && h < 12) h += 12; }
  else if (dp === 'утра') { if (h === 12) h = 0; }
  h %= 24;
  const t = new Date(now);
  t.setHours(h, mi, 0, 0);
  if (dayOffset) t.setDate(t.getDate() + dayOffset);
  else if (t <= now) t.setDate(t.getDate() + 1);
  return t;
}

export function findAbsoluteTimes(src, dayOffset = 0, allowBareHour = false) {
  const out = [];
  const occ = [];
  const now = new Date();
  const overlaps = (s, e) => occ.some(([os, oe]) => !(e <= os || s >= oe));
  const push = (t, m) => {
    if (!t) return;
    out.push([t.getTime(), m.index, m.index + m[0].length]);
    occ.push([m.index, m.index + m[0].length]);
  };
  const free = (m) => !overlaps(m.index, m.index + m[0].length);
  for (const m of src.matchAll(ABS_RE)) {
    if (!free(m)) continue;
    const h = +m[1]; if (h > 23) continue;
    push(resolveAbs(h, +m[2], m[3], now, dayOffset), m);
  }
  for (const m of src.matchAll(ABS_HOUR_RE)) {
    if (!free(m)) continue;
    const h = +m[1];
    if (!(m[2] || /час/iu.test(m[0]) || allowBareHour) || h > 23) continue; // «в 3 раза» — не время
    push(resolveAbs(h, 0, m[2], now, dayOffset), m);
  }
  for (const m of src.matchAll(ABS_SPACE_RE)) {
    if (!free(m)) continue;
    const h = +m[1], mi = +m[2];
    if (h > 23 || mi > 59) continue;
    push(resolveAbs(h, mi, null, now, dayOffset), m);
  }
  for (const m of src.matchAll(ABS_WORD_RE)) {
    if (!free(m)) continue;
    const w = m[1].toLowerCase();
    const h = w === 'час' ? 1 : WORD_NUM[w];
    if (h == null || h > 23) continue;
    if (!(m[2] || /час/iu.test(m[0]) || allowBareHour)) continue;
    push(resolveAbs(h, 0, m[2], now, dayOffset), m);
  }
  for (const m of src.matchAll(NOON_RE)) if (free(m)) push(resolveAbs(12, 0, null, now, dayOffset), m);
  for (const m of src.matchAll(MIDNIGHT_RE)) if (free(m)) push(resolveAbs(0, 0, null, now, dayOffset), m);
  out.sort((a, b) => a[1] - b[1]);
  return out;
}

function dayOffsetFrom(text) {
  const m = rx(`${B}(послезавтра|завтра|сегодня)${E}`).exec(text || '');
  if (!m) return 0;
  const off = { 'сегодня': 0, 'завтра': 1, 'послезавтра': 2 }[m[1].toLowerCase()];
  // до 4 утра «завтра» — это наступающее утро (человек ещё не ложился спать)
  return off > 0 && new Date().getHours() < 4 ? off - 1 : off;
}

function leadingText(src, pos) {
  return src.slice(0, pos).replace(rx(`${B}(?:послезавтра|завтра|сегодня)${E}`, 'g'), ' ')
    .replace(/^[\s,.;:\-]+|[\s,.;:\-]+$/gu, '');
}

function parseRelative(text, lenient) {
  const src = (text || '').trim();
  if (!src) return [];
  const matches = collectMatches(src);
  if (!matches.length) return [];
  if (!REQUEST_RE.test(src)) {
    if (src.includes('?')) return [];
    if (!lenient && leadingText(src, matches[0].s)) return [];
  }
  const tasks = [];
  const seen = new Set();
  const absMarks = findAbsoluteTimes(src);
  const explicit = extractExplicit(src);
  const bounds = [
    ...matches.map((m) => ({ s: m.s, e: m.e, rel: m })),
    ...absMarks.map(([, s, e]) => ({ s, e })),
  ].sort((a, b) => a.s - b.s);
  bounds.forEach((b, i) => {
    if (!b.rel) return;
    const right = src.slice(b.e, i + 1 < bounds.length ? bounds[i + 1].s : src.length);
    const left = src.slice(i > 0 ? bounds[i - 1].e : 0, b.s);
    const action = explicit || clean(right) || clean(left) || clean(src.slice(0, b.s) + ' ' + src.slice(b.e));
    if (action && !seen.has(action.toLowerCase())) {
      seen.add(action.toLowerCase());
      tasks.push({ delay: b.rel.sec, text: action });
    }
  });
  if (!tasks.length) tasks.push({ delay: matches[0].sec, text: explicit || 'Напоминание' });
  return tasks;
}

function parseAbsolute(text, force) {
  const src = (text || '').trim();
  if (!src) return [];
  const dayOffset = dayOffsetFrom(src);
  const explicitRequest = REQUEST_RE.test(src);
  if (!(force || explicitRequest || INTENT_RE.test(src))) {
    if (src.includes('?')) return [];
    const times = findAbsoluteTimes(src, dayOffset);
    if (!times.length) return [];
    // без «напомни» — только если фраза начинается со времени: «14:30 созвон»
    const lead = src.slice(0, times[0][1]);
    if (lead.trim() && !rx('^\\s*(?:послезавтра|завтра|сегодня)[\\s,]*$').test(lead)) return [];
    let tmp = src;
    for (const [, s, e] of [...times].reverse()) tmp = tmp.slice(0, s) + ' ' + tmp.slice(e);
    if (clean(tmp).length < 2 || src.length > 160) return [];
  }
  const matches = findAbsoluteTimes(src, dayOffset, explicitRequest);
  if (!matches.length) return [];
  const rel = collectMatches(src);
  const explicit = extractExplicit(src);
  const now = Date.now();
  const tasks = [];
  const seen = new Set();
  for (const [target, start, end] of matches) {
    let lb = 0, rb = src.length;
    for (const [, s2, e2] of matches) { if (e2 <= start && e2 > lb) lb = e2; if (s2 >= end && s2 < rb) rb = s2; }
    for (const r of rel) { if (r.e <= start && r.e > lb) lb = r.e; if (r.s >= end && r.s < rb) rb = r.s; }
    let left = src.slice(lb, start);
    const right = src.slice(end, rb);
    let mThen = null;
    for (const m of left.matchAll(rx(`${B}(?:а\\s+потом|потом|затем|а\\s+затем|и\\s+потом|и\\s+затем|а|и)${E}`, 'g'))) {
      if (left.length - (m.index + m[0].length) <= 6) mThen = m;
    }
    if (mThen) left = left.slice(mThen.index + mThen[0].length);
    const strip = (s) => rel.reduce((acc, r) => acc.replace(r.text, ' '), s);
    let action = explicit || clean(strip(right)) || clean(strip(left));
    if (!action) action = explicit || clean(strip(src.slice(0, start) + ' ' + src.slice(end)));
    if (!action && explicitRequest) action = explicit || (WAKE_RE.test(src) ? 'Подъём! Пора вставать.' : 'Напоминание');
    if (action && !seen.has(action.toLowerCase())) {
      seen.add(action.toLowerCase());
      tasks.push({ delay: Math.max(0, Math.ceil((target - now) / 1000)), text: action });
    }
  }
  return tasks;
}

function parseSimpleLine(src) {
  const m = /^(\d{1,2}):(\d{2})\s+(.+)$/u.exec((src || '').trim());
  if (!m) return null;
  const t = resolveAbs(+m[1], +m[2], null, new Date(), 0);
  const action = clean(m[3]);
  return t && action ? { delay: Math.max(0, Math.ceil((t - Date.now()) / 1000)), text: action } : null;
}

/** Все задачи из фразы. lenient — для окна расписания, где каждая строка — задача. */
export function parseSchedule(text, lenient = false) {
  const rel = parseRelative(text, lenient);
  const tasks = [...rel];
  for (const t of parseAbsolute(text, rel.length > 0 || lenient)) {
    if (tasks.every((x) => x.text.toLowerCase() !== t.text.toLowerCase())) tasks.push(t);
  }
  if (!tasks.length && lenient) { const s = parseSimpleLine(text); if (s) tasks.push(s); }
  return tasks.sort((a, b) => a.delay - b.delay);
}

/** «Напомни купить хлеб» — просьба о напоминании, но без времени. */
export function isReminderWithoutTime(text) {
  const src = (text || '').trim();
  return ASK_RE.test(src) && !src.includes('?') && !parseSchedule(src).length;
}

const plural = (n, one, few, many) =>
  n % 10 === 1 && n % 100 !== 11 ? one : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? few : many;

export function formatDelay(sec) {
  sec = Math.max(0, Math.round(sec));
  if (sec < 60) return `${sec} ${plural(sec, 'секунду', 'секунды', 'секунд')}`;
  if (sec < 3600) { const n = Math.floor(sec / 60); return `${n} ${plural(n, 'минуту', 'минуты', 'минут')}`; }
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60);
  return `${h} ${plural(h, 'час', 'часа', 'часов')}` + (m ? ` ${m} ${plural(m, 'минуту', 'минуты', 'минут')}` : '');
}
