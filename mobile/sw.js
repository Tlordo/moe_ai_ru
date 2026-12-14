// Офлайн-режим: файлы приложения кэшируются при установке.
// Модель нейросети хранит сама библиотека wllama (OPFS), здесь её нет.
const CACHE = 'moeai-app-v2';
const FILES = [
  './',
  'css/app.css',
  'icons/icon-192.png',
  'icons/icon-512.png',
  'icons/maskable-512.png',
  'icons/mona.png',
  'js/app.js',
  'js/commands.js',
  'js/llm.js',
  'js/reminders.js',
  'js/speech.js',
  'manifest.webmanifest',
  'model/expressions/exp_01.exp3.json',
  'model/expressions/exp_02.exp3.json',
  'model/expressions/exp_03.exp3.json',
  'model/expressions/exp_04.exp3.json',
  'model/expressions/exp_05.exp3.json',
  'model/expressions/exp_06.exp3.json',
  'model/expressions/exp_07.exp3.json',
  'model/expressions/exp_08.exp3.json',
  'model/mao_pro.4096/texture_00.png',
  'model/mao_pro.cdi3.json',
  'model/mao_pro.moc3',
  'model/mao_pro.model3.json',
  'model/mao_pro.physics3.json',
  'model/mao_pro.pose3.json',
  'model/motions/mtn_01.motion3.json',
  'model/motions/mtn_02.motion3.json',
  'model/motions/mtn_03.motion3.json',
  'model/motions/mtn_04.motion3.json',
  'model/motions/special_01.motion3.json',
  'model/motions/special_02.motion3.json',
  'model/motions/special_03.motion3.json',
  'vendor/live2d/live2d.html',
  'vendor/live2d/live2dcubismcore.min.js',
  'vendor/live2d/pixi-live2d-display-cubism4.min.js',
  'vendor/live2d/pixi.min.js',
  'vendor/wllama/index.js',
  'vendor/wllama/wllama.wasm'
];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(FILES)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith('moeai-app') && k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== self.location.origin) return; // модель и радио — мимо кэша
  // Сразу из кэша (работает офлайн), а в фоне — свежая версия для следующего запуска.
  e.respondWith(caches.open(CACHE).then(async (cache) => {
    const key = url.pathname.endsWith('live2d.html') ? url.origin + url.pathname : e.request;
    const hit = await cache.match(key);
    const fresh = fetch(e.request).then((res) => {
      if (res.ok && res.type === 'basic') cache.put(key, res.clone());
      return res;
    }).catch(() => null);
    if (hit) { e.waitUntil(fresh); return hit; }
    return (await fresh) || new Response('Нет сети', { status: 503, headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
  }));
});

// нажатие на уведомление-напоминание открывает Мону
self.addEventListener('notificationclick', (e) => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((list) => {
    for (const c of list) if ('focus' in c) return c.focus();
    return self.clients.openWindow('./');
  }));
});
