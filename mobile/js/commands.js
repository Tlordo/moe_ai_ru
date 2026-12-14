// Локальные команды без нейросети (порт app/actions.py): «замолчи», радио,
// поиск, открыть сайт, фильм. null — обычная фраза, её получит нейросеть.

const B = '(?<![\\p{L}\\d_])';
const E = '(?![\\p{L}\\d_])';
const rx = (src, flags = '') => new RegExp(src, 'iu' + flags);
const w = (p) => `${B}${p}${E}`;

export const STATIONS = [
  { name: 'Европа Плюс', url: 'https://ep128.hostingradio.ru:8030/ep128', aliases: ['европа плюс', 'европа', 'европу плюс', 'европу', 'europa plus', 'europa'] },
  { name: 'Русское радио', url: 'https://rusradio.hostingradio.ru/rusradio96.aacp', aliases: ['русское', 'русское радио', 'russian radio'] },
  { name: 'DFM', url: 'https://dfm.hostingradio.ru/dfm96.aacp', aliases: ['dfm', 'дфм'] },
  { name: 'Рекорд', url: 'https://radiorecord.hostingradio.ru/rr_main96.aacp', aliases: ['рекорд', 'record', 'радио рекорд'] },
  { name: 'Наше радио', url: 'https://nashe1.hostingradio.ru/nashe-128.mp3', aliases: ['наше', 'наше радио', 'nashe'] },
  { name: 'Ретро FM', url: 'https://retroserver.streamr.ru:8043/retro256.mp3', aliases: ['ретро', 'ретро фм', 'retro', 'retro fm'] },
  { name: 'Maximum', url: 'https://maximum.hostingradio.ru/maximum96.aacp', aliases: ['максимум', 'максимум радио', 'maximum'] },
];

const SITES = {
  'ютуб': 'https://www.youtube.com', 'youtube': 'https://www.youtube.com',
  'вконтакте': 'https://vk.com', 'вк': 'https://vk.com',
  'яндекс': 'https://ya.ru', 'yandex': 'https://ya.ru',
  'гугл': 'https://www.google.com', 'google': 'https://www.google.com',
  'почта': 'https://mail.ru', 'mail': 'https://mail.ru',
  'википедия': 'https://ru.wikipedia.org', 'wikipedia': 'https://ru.wikipedia.org',
  'телеграм': 'https://web.telegram.org', 'telegram': 'https://web.telegram.org',
  'кинопоиск': 'https://www.kinopoisk.ru', 'rutube': 'https://rutube.ru', 'рутуб': 'https://rutube.ru',
  'новости': 'https://yandex.ru/news', 'погода': 'https://yandex.ru/pogoda',
  'авито': 'https://www.avito.ru', 'озон': 'https://www.ozon.ru',
  'wildberries': 'https://www.wildberries.ru', 'вайлдберриз': 'https://www.wildberries.ru',
  'госуслуги': 'https://www.gosuslugi.ru', 'сбер': 'https://www.sberbank.ru',
};

export const SEARCH_ENGINES = {
  yandex: 'https://yandex.ru/search/?text=',
  google: 'https://www.google.com/search?q=',
  bing: 'https://www.bing.com/search?q=',
};

const RADIO_W = '(?:радио|музык\\p{L}*|плеер\\p{L}*|станц\\p{L}*)';
const STOP_V = '(?:выключ\\p{L}*|отключ\\p{L}*|останов\\p{L}*|стоп|прекрат\\p{L}*|хватит|замолч\\p{L}*|убери|убрать)';
const PLAY_V = '(?:включ\\p{L}*|вруб\\p{L}*|запуст\\p{L}*|постав\\p{L}*|играй|давай|хочу)';
const FILM_W = '(?:фильм\\p{L}*|кино|сериал\\p{L}*|мультфильм\\p{L}*|мультик\\p{L}*)';
const SEARCH_V = '(?:найд\\p{L}*|поищ\\p{L}*|ищ\\p{L}*|поиск\\p{L}*|узна\\p{L}*|погугл\\p{L}*|загугл\\p{L}*)';
const INET = '(?:в интернете|в интернет|в сети|в нете|в инете|в вебе|онлайн)';

const STOP_SPEAK_RE = /^(?:мона[\s,]*)?(?:замолчи|замолкни|помолчи|тихо|хватит говорить|перестань говорить|стоп|не говори|заткнись|умолкни)(?:[\s,]*(?:пожалуйста|мона))*$/u;

export function norm(text) {
  return (text || '').trim().toLowerCase().replace(/ё/gu, 'е')
    .replace(/[«»"'`]/gu, ' ').replace(/\s+/gu, ' ')
    .replace(/^[\s.,!?;:-]+|[\s.,!?;:-]+$/gu, '');
}

function cut(t, pats) {
  for (const p of pats) t = t.replace(rx(w(p), 'g'), ' ');
  return t.replace(/\s+/gu, ' ').replace(/^[\s.,!?;:-]+|[\s.,!?;:-]+$/gu, '');
}

export function findStation(text) {
  const t = norm(text);
  if (!t) return null;
  let best = null, bestLen = 0;
  for (const s of STATIONS) {
    for (const a of s.aliases) {
      if (a.length > bestLen && rx(w(a.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))).test(t)) { best = s; bestLen = a.length; }
    }
  }
  return best;
}

function siteUrl(target) {
  target = (target || '').trim();
  if (!target) return '';
  if (/^https?:\/\/\S+$/u.test(target)) return target;
  if (/^[a-zа-я0-9-]+(\.[a-zа-я0-9-]+)+(\/\S*)?$/u.test(target)) return 'https://' + target;
  let bestKey = '';
  for (const k of Object.keys(SITES)) {
    if (k.length > bestKey.length && rx(w(k)).test(target)) bestKey = k;
  }
  return bestKey ? SITES[bestKey] : '';
}

export function isStopSpeaking(text) {
  return STOP_SPEAK_RE.test(norm(text));
}

export function parseCommand(text) {
  const t = norm(text);
  if (!t) return null;
  if (isStopSpeaking(t)) return { kind: 'stop' };

  if (rx(`${w(STOP_V)}[^.!?]{0,20}${w(RADIO_W)}`).test(t) || rx(`${w(RADIO_W)}[^.!?]{0,20}${w(STOP_V)}`).test(t)) {
    return { kind: 'radio_stop' };
  }
  if ((rx(w('играет')).test(t) && rx(w(RADIO_W)).test(t)) || rx(`${w('что')}[^.!?]{0,20}${w('играет')}`).test(t) ||
      rx(`${B}(?:какое|какая|какую|что)\\s+${RADIO_W}${E}`).test(t)) {
    return { kind: 'radio_status' };
  }
  const film = rx(w(FILM_W)).exec(t);
  if (film && rx(w(`(?:${PLAY_V}|найд\\p{L}*|поищ\\p{L}*|посмотр\\p{L}*|смотр\\p{L}*|глян\\p{L}*)`)).test(t)) {
    const query = cut(t.slice(film.index + film[0].length), ['смотреть', 'посмотреть', 'посмотрю', 'онлайн', 'бесплатно', 'качестве', 'хорошем', 'пожалуйста', 'мне', 'найди', 'поищи']);
    return { kind: 'movie', query };
  }
  const station = findStation(cut(t, ['включ\\p{L}*', 'вруб\\p{L}*', 'запуст\\p{L}*', 'постав\\p{L}*', 'играй', 'давай', 'хочу', 'мне', 'пожалуйста', 'радио', 'радиостанцию', 'музыку', 'музыка', 'волну', 'канал', 'плеер']));
  if (rx(w(PLAY_V)).test(t) && rx(w(RADIO_W)).test(t)) return { kind: 'radio_play', station };
  if (station && rx(w(PLAY_V)).test(t)) return { kind: 'radio_play', station };

  if (rx(`^(?:открой|открыть|открой-ка|перейди|перейти|зайди|зайти)${E}`).test(t)) {
    const explicit = rx(w('(?:сайт\\p{L}*|страниц\\p{L}*|ссылк\\p{L}*)')).test(t);
    const target = cut(t, ['открой', 'открыть', 'открой-ка', 'перейди', 'перейти', 'зайди', 'зайти', 'сайт\\p{L}*', 'страниц\\p{L}*', 'ссылк\\p{L}*', 'в браузере', 'мне', 'пожалуйста', 'на', 'по']);
    if (target) {
      const url = siteUrl(target);
      if (url) return { kind: 'open_url', url };
      if (explicit) return { kind: 'search', query: target };
    }
  }
  if (rx(w('(?:погугл\\p{L}*|загугл\\p{L}*|поищ\\p{L}*|ищи)')).test(t) ||
      (rx(w(SEARCH_V)).test(t) && rx(w(INET)).test(t))) {
    const query = cut(t, ['погугл\\p{L}*', 'загугл\\p{L}*', 'поищ\\p{L}*', 'ищи', 'найд\\p{L}*', 'поиск\\p{L}*', 'узна\\p{L}*', 'в интернете', 'в интернет', 'в сети', 'в нете', 'в инете', 'в вебе', 'онлайн', 'пожалуйста', 'мне']);
    return { kind: 'search', query };
  }
  return null;
}
