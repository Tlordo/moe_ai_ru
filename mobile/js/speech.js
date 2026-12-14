// Голос: озвучка встроенным синтезатором телефона и распознавание речи браузером.

export class Voice {
  constructor() {
    this.synth = window.speechSynthesis || null;
    this.voice = null;
    this.rate = 1;
    this.pitch = 1.15;
    this.onStart = null;
    this.onEnd = null;
    this._queue = 0;
    if (this.synth) {
      const pick = () => { if (!this.voice) this.voice = this.bestVoice(); };
      pick();
      this.synth.addEventListener?.('voiceschanged', pick);
    }
  }

  get available() { return !!this.synth; }

  voices() {
    if (!this.synth) return [];
    return this.synth.getVoices().filter((v) => /^ru/i.test(v.lang));
  }

  bestVoice(name) {
    const list = this.voices();
    if (name) { const v = list.find((x) => x.name === name); if (v) return v; }
    // женский голос, если найдётся по названию; иначе первый русский
    return list.find((v) => /милена|milena|irina|ирина|alena|алёна|алена|female|жен/i.test(v.name)) || list[0] || null;
  }

  setVoice(name) { this.voice = this.bestVoice(name); }

  get speaking() { return this._queue > 0; }

  /** Озвучить текст. Длинный текст режем на фразы: Android обрывает длинные. */
  speak(text) {
    if (!this.synth || !text) return;
    const parts = text.replace(/\s+/g, ' ').match(/[^.!?…]+[.!?…]*\s*/gu) || [text];
    const chunks = [];
    let buf = '';
    for (const p of parts) {
      if ((buf + p).length > 180 && buf) { chunks.push(buf); buf = ''; }
      buf += p;
    }
    if (buf.trim()) chunks.push(buf);
    for (const c of chunks) {
      const u = new SpeechSynthesisUtterance(c.trim());
      u.lang = 'ru-RU';
      if (this.voice) u.voice = this.voice;
      u.rate = this.rate;
      u.pitch = this.pitch;
      this._queue++;
      u.onstart = () => this.onStart && this.onStart();
      u.onend = u.onerror = () => {
        this._queue = Math.max(0, this._queue - 1);
        if (!this._queue && this.onEnd) this.onEnd();
      };
      this.synth.speak(u);
    }
  }

  stop() {
    if (!this.synth) return;
    this._queue = 0;
    this.synth.cancel();
    this.onEnd && this.onEnd();
  }
}

export class Ears {
  constructor() {
    this.Rec = window.SpeechRecognition || window.webkitSpeechRecognition || null;
    this.rec = null;
  }

  get available() { return !!this.Rec; }

  /** Послушать одну фразу. onInterim — промежуточный текст. Возвращает итоговый текст или ''. */
  listen({ onInterim } = {}) {
    if (!this.Rec) return Promise.reject(new Error('Этот браузер не умеет распознавать речь'));
    this.stop();
    return new Promise((resolve, reject) => {
      const r = new this.Rec();
      this.rec = r;
      r.lang = 'ru-RU';
      r.interimResults = true;
      r.continuous = false;
      r.maxAlternatives = 1;
      let finalText = '';
      let failed = null;
      r.onresult = (e) => {
        let interim = '';
        for (let i = e.resultIndex; i < e.results.length; i++) {
          const t = e.results[i][0].transcript;
          if (e.results[i].isFinal) finalText += t; else interim += t;
        }
        onInterim && onInterim((finalText + ' ' + interim).trim());
      };
      r.onerror = (e) => {
        if (e.error === 'no-speech' || e.error === 'aborted') return;
        failed = e.error === 'not-allowed' || e.error === 'service-not-allowed'
          ? new Error('Нет доступа к микрофону. Разрешите его в настройках браузера.')
          : e.error === 'network'
            ? new Error('Для распознавания речи нужен интернет.')
            : new Error('Ошибка распознавания: ' + e.error);
      };
      r.onend = () => {
        this.rec = null;
        if (failed) reject(failed); else resolve(finalText.trim());
      };
      try { r.start(); } catch (e) { this.rec = null; reject(e); }
    });
  }

  stop() {
    if (this.rec) { try { this.rec.abort(); } catch { /* ignore */ } this.rec = null; }
  }
}
