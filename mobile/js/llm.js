// Нейросеть прямо в телефоне: llama.cpp, собранный в WebAssembly (wllama).
// Модель скачивается один раз и хранится в памяти браузера (OPFS / IndexedDB).

import { Wllama, LoggerWithoutDebug } from '../vendor/wllama/index.js';

export const MODELS = [
  {
    id: 'qwen2.5-0.5b',
    title: 'Быстрая — Qwen2.5 0.5B',
    note: 'Подходит почти любому телефону. Отвечает быстро, но проще.',
    size: 491400032,
    url: 'https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf',
  },
  {
    id: 'qwen2.5-1.5b',
    title: 'Умнее — Qwen2.5 1.5B',
    note: 'Нужно от 6 ГБ памяти (ОЗУ). Отвечает лучше, но в 2–3 раза медленнее.',
    size: 1117320736,
    url: 'https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf',
  },
];

const here = (p) => new URL(p, import.meta.url).href;

// --- свой файл .gguf: храним копию в IndexedDB, чтобы не выбирать его каждый раз ---
const DB = 'moeai-models';
function idb() {
  return new Promise((res, rej) => {
    const r = indexedDB.open(DB, 1);
    r.onupgradeneeded = () => r.result.createObjectStore('files');
    r.onsuccess = () => res(r.result);
    r.onerror = () => rej(r.error);
  });
}
async function idbDo(mode, fn) {
  const db = await idb();
  return new Promise((res, rej) => {
    const tx = db.transaction('files', mode);
    const req = fn(tx.objectStore('files'));
    tx.oncomplete = () => { db.close(); res(req && req.result); };
    tx.onerror = tx.onabort = () => { db.close(); rej(tx.error); };
  });
}
export const saveLocalModel = (file) => idbDo('readwrite', (s) => s.put(file, 'custom'));
export const getLocalModel = () => idbDo('readonly', (s) => s.get('custom'));
export const deleteLocalModel = () => idbDo('readwrite', (s) => s.delete('custom'));

export class Brain {
  constructor() {
    this.w = null;
    this.modelId = '';
    this.busy = null;
  }

  get ready() { return !!(this.w && this.w.isModelLoaded()); }

  _make() {
    const w = new Wllama({ default: here('../vendor/wllama/wllama.wasm') }, { logger: LoggerWithoutDebug });
    // для Safari/iPhone — совместимая сборка из нашей же папки, без внешних CDN
    w.setCompat({ wasm: here('../vendor/wllama/compat/wllama.wasm') });
    return w;
  }

  /**
   * Загрузить модель. source — id из MODELS или File/Blob.
   * onProgress({loaded, total}) — ход скачивания.
   */
  async load(source, { onProgress, useGpu = false, nCtx = 2048 } = {}) {
    await this.unload();
    const w = this._make();
    const params = {
      n_ctx: nCtx,
      n_gpu_layers: useGpu ? 999 : 0,   // по умолчанию — только процессор: стабильнее на телефонах
      progressCallback: onProgress,
      useCache: true,
    };
    try {
      if (typeof source === 'string') {
        const m = MODELS.find((x) => x.id === source);
        if (!m) throw new Error('Неизвестная модель: ' + source);
        await w.loadModelFromUrl(m.url, params);
      } else {
        await w.loadModel([source], params);
      }
    } catch (e) {
      try { await w.exit(); } catch { /* уже остановлен */ }
      throw e;
    }
    this.w = w;
    this.modelId = typeof source === 'string' ? source : 'custom';
  }

  async unload() {
    if (this.w) {
      const w = this.w;
      this.w = null;
      try { await w.exit(); } catch { /* ignore */ }
    }
  }

  /** Потоковый ответ: onToken(текст_целиком) вызывается по мере генерации. */
  async chat(messages, { onToken, signal, maxTokens = 320, temperature = 0.7 } = {}) {
    if (!this.ready) throw new Error('Модель ещё не загружена');
    let text = '';
    const stream = await this.w.createChatCompletion({
      messages,
      stream: true,
      max_tokens: maxTokens,
      temperature,
      top_p: 0.9,
      abortSignal: signal,
    });
    try {
      for await (const chunk of stream) {
        const piece = chunk?.choices?.[0]?.delta?.content || '';
        if (piece) {
          text += piece;
          onToken && onToken(text);
        }
      }
    } catch (e) {
      if (!(signal && signal.aborted)) throw e;
    }
    return text.trim();
  }
}
