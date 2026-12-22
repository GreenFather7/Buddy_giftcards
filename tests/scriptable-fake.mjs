// Поддельное приложение Scriptable: выполняет static/scriptable.js и возвращает, что виджет нарисовал бы.
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const FILE = join(dirname(fileURLToPath(import.meta.url)), '..', 'static', 'scriptable.js');

class Node {
  constructor(kind, props) { Object.assign(this, { kind, kids: [] }, props); }
  add(kind, props) { const node = new Node(kind, props); this.kids.push(node); return node; }
  addStack() { return this.add('stack', { dir: 'row' }); }
  addText(text) { if (typeof text !== 'string') throw new TypeError('addText ждёт строку'); return this.add('text', { text }); }
  addImage(image) { return this.add('image', { image }); }
  addSpacer(length) { return this.add('spacer', { length: length ?? null }); }
  layoutVertically() { this.dir = 'column'; }
  centerAlignContent() { this.align = 'center'; }
  centerAlignText() { this.textAlign = 'center'; }
  setPadding(...pad) { this.pad = pad; }
  async presentMedium() { this.presented = 'medium'; }
  /** Все надписи подряд. */
  texts() { return this.kids.flatMap((k) => (k.kind === 'text' ? [k.text] : k.texts())); }
}

class DrawContext {
  constructor() { this.ops = []; }
  addPath(path) { this.path = path; }
  setStrokeColor(c) { this.stroke = c; }
  setFillColor(c) { this.fill = c; }
  setLineWidth(n) { this.width = n; }
  strokePath() { this.ops.push({ op: 'line', points: this.path.points, color: this.stroke, width: this.width }); }
  fillEllipse(rect) { this.ops.push({ op: 'dot', rect, color: this.fill }); }
  getImage() { return { size: this.size, ops: this.ops }; }
}
class Path { constructor() { this.points = []; } move(p) { this.points.push(p); } addLine(p) { this.points.push(p); } }

const fonts = new Proxy({}, { get: (_, name) => (size) => ({ name, size }) });

/** answer(path, request) → [код, ответ] или бросает ошибку, когда «нет сети».
 *  memory — что телефон помнит между запусками: { keys, files }; script — готовый текст вместо файла. */
export async function run({ family = null, answer, memory = { keys: {}, files: {} }, code = 'wcode-abc', script }) {
  const shown = { widget: null, alerts: [], calls: [], presented: null };
  const { keys, files } = memory;
  class Request {
    constructor(url) { this.url = url; this.method = 'GET'; }
    async loadString() {
      const path = this.url.replace('https://example.test/stats/', '');
      shown.calls.push(this.method + ' ' + path);
      const [status, body] = await answer(path, this);
      this.response = { statusCode: status };
      return typeof body === 'string' ? body : JSON.stringify(body);
    }
  }
  class ListWidget extends Node {
    constructor() { super('widget', { dir: 'column' }); }
    async presentMedium() { shown.presented = this; }
  }
  class Alert { addAction() {} async presentAlert() { shown.alerts.push(this.title + ': ' + this.message); return 0; } }
  const context = vm.createContext({
    Request, ListWidget, Alert, DrawContext, Path, Font: fonts, JSON, Math, Date, console,
    Keychain: { contains: (k) => k in keys, get: (k) => { if (!(k in keys)) throw new Error('нет ключа'); return keys[k]; },
      set: (k, v) => { keys[k] = v; }, remove: (k) => { delete keys[k]; } },
    FileManager: { local: () => ({ documentsDirectory: () => '/docs', joinPath: (a, b) => a + '/' + b, fileExists: (p) => p in files,
      readString: (p) => files[p], writeString: (p, v) => { files[p] = v; }, remove: (p) => { delete files[p]; } }) },
    Color: class { constructor(hex, alpha) { Object.assign(this, { hex, alpha }); } },
    Size: class { constructor(width, height) { Object.assign(this, { width, height }); } },
    Point: class { constructor(x, y) { Object.assign(this, { x, y }); } },
    Rect: class { constructor(x, y, width, height) { Object.assign(this, { x, y, width, height }); } },
    LinearGradient: class {},
    config: { runsInWidget: !!family, runsInAccessoryWidget: /^accessory/.test(family || ''), widgetFamily: family },
    Script: { setWidget: (w) => { shown.widget = w; }, complete() {} },
  });
  const text = script || readFileSync(FILE, 'utf8').replace('__BASE__', 'https://example.test/stats/').replace('__CODE__', code);
  await vm.runInContext('(async () => {' + text + '\n})()', context, { filename: 'scriptable.js' });
  return shown;
}

const msk = new Date(Date.now() + 3 * 36e5).toISOString().slice(0, 10);
export const SUMMARY = {
  now: msk + ' 11:20:30', today: 53384, yesterday: { same: 52511, day: 189104 }, week: { same: 50677, day: 198329 },
  usual: { same: 40805, day: 168741 },
  pace: { today: [2100, 900, 300, 200, 100, 400, 1500, 4200, 9300, 14800, 15100, 4484].concat(Array(12).fill(0)),
    week: [3000, 1500, 700, 300, 200, 500, 1900, 3500, 8200, 12100, 14300, 13900, 10200, 9900, 11800, 9100, 12500, 13300, 15200, 14700, 13800, 12100, 9400, 6229] },
  projects: [['Звёзды', 52188], ['GPT', 251], ['VPN', 945], ['Pro', 0]],
  day: { orders: 160, avg: 326, profit: 5104, new_buyers: 61 },
};
