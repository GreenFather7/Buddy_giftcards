// Buddy — виджет статистики для айфона. Работает в бесплатном приложении Scriptable.
// Вставьте этот текст в новый скрипт и нажмите ▶ один раз: телефон подключится к статистике.
// Код ниже одноразовый. Свой ключ телефон хранит в защищённом хранилище iOS, в тексте его нет.
const BASE = '__BASE__';
const CODE = '__CODE__';

const KEY = 'buddy-stats-widget';                  // имя записи в защищённом хранилище
const FRESH_MIN = 10, RETRY_MIN = 30;              // раньше этого обновляться не просим; точное время выбирает iOS
const C = { ink: '#ffffff', dim: '#a39c93', amber: '#f7a928', up: '#30d158', down: '#fb7185', line: '#8f8a84' };

// ---------- данные ----------
const files = FileManager.local();
const savedPath = files.joinPath(files.documentsDirectory(), 'buddy-widget.json');

async function ask(path, options) {
  const req = new Request(BASE + path);
  Object.assign(req, { timeoutInterval: 15 }, options);
  const text = await req.loadString();
  let data = {};
  try { data = JSON.parse(text); } catch (err) { /* не наш ответ — разберёмся по коду */ }
  return { status: req.response.statusCode, data };
}

const withKey = () => ask('api/widget', { headers: { Authorization: 'Bearer ' + Keychain.get(KEY), Accept: 'application/json' } });

async function connect() {
  const out = await ask('api/widget/key', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ code: CODE }) });
  if (out.status !== 200) throw new Error(out.data.error || 'Сервер ответил ' + out.status);
  Keychain.set(KEY, out.data.key);
}

/** Свежие цифры; нет связи — последние сохранённые; телефон не подключён — { error }. */
async function load() {
  try {
    if (!Keychain.contains(KEY)) await connect();
    let out = await withKey();
    if (out.status === 401) {                      // телефон отключили в статистике: пробуем код из текста
      Keychain.remove(KEY);
      if (files.fileExists(savedPath)) files.remove(savedPath);
      await connect();
      out = await withKey();
    }
    if (out.status !== 200) throw new Error(out.data.error || 'Сервер ответил ' + out.status);
    files.writeString(savedPath, JSON.stringify(out.data));
    return out.data;
  } catch (err) {
    if (Keychain.contains(KEY) && files.fileExists(savedPath)) return JSON.parse(files.readString(savedPath));
    return { error: err.message || String(err) };
  }
}

// ---------- числа ----------
const int = (n) => String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
const rub = (n) => int(n) + ' ₽';
const brief = (n) => (n >= 1e6 ? (n / 1e6).toFixed(1).replace('.', ',') + ' млн' : n >= 1e4 ? Math.round(n / 1e3) + ' тыс' : int(n));

/** Сегодня против того же часа другого дня: «▲ 31%». */
function change(now, before) {
  if (!before) return { text: now ? '▲ было 0' : '≈', color: now ? C.up : C.dim };
  const r = Math.round((now - before) / before * 100);
  if (!r) return { text: '≈ 0%', color: C.dim };
  return { text: (r > 0 ? '▲ ' : '▼ ') + Math.abs(r) + '%', color: r > 0 ? C.up : C.down };
}

const rivals = (d) => [['вчера', d.yesterday], ['неделю назад', d.week], ['обычно', d.usual]].filter(([, v]) => v);

/** Данные не сегодняшние (давно нет связи) — вместо «сегодня» их дата. */
function dayName(d) {
  const today = new Date(Date.now() + 3 * 36e5).toISOString().slice(0, 10), day = d.now.slice(0, 10);   // дни — по Москве
  return day === today ? 'СЕГОДНЯ' : 'ЗА ' + Number(day.slice(8)) + '.' + day.slice(5, 7);
}

// ---------- рисование ----------
const color = (hex, alpha) => new Color(hex, alpha == null ? 1 : alpha);

function put(box, text, font, hex, scale) {
  const t = box.addText(text);
  t.font = font;
  t.textColor = color(hex);
  t.lineLimit = 1;
  t.minimumScaleFactor = scale || 0.7;
  return t;
}

function column(box, width) {
  const s = box.addStack();
  s.layoutVertically();
  if (width) s.size = new Size(width, 0);
  return s;
}

function head(box, d) {
  const row = box.addStack();
  row.centerAlignContent();
  put(row, dayName(d), Font.semiboldSystemFont(10), C.dim);
  row.addSpacer();
  put(row, d.now.slice(11, 16), Font.mediumSystemFont(10), C.dim);
}

function rivalRow(box, d, name, value, withSum) {
  const row = box.addStack(), diff = change(d.today, value.same);
  row.centerAlignContent();
  const cell = row.addStack();
  cell.size = new Size(46, 15);
  put(cell, diff.text, Font.semiboldSystemFont(12), diff.color, 0.6);
  cell.addSpacer();
  put(row, name + (withSum ? ' ' + rub(value.same) : ''), Font.systemFont(12), C.dim, 0.6);
  row.addSpacer();
}

/** Сумма дня и строки сравнения: малый виджет целиком и левая половина остальных. */
function money(box, d, size, withSum) {
  put(box, rub(d.today), Font.lightSystemFont(size), C.ink, 0.45);
  box.addSpacer(6);
  for (const [i, [name, value]] of rivals(d).entries()) {
    if (i) box.addSpacer(3);
    rivalRow(box, d, name, value, withSum);
  }
}

/** Выручка с начала дня: сегодня — янтарная линия, неделю назад — серая. */
function pace(d, width, height) {
  const ctx = new DrawContext();
  ctx.size = new Size(width, height);
  ctx.opaque = false;
  ctx.respectScreenScale = true;
  const grow = (hours) => hours.reduce((sum, v) => sum.concat(sum[sum.length - 1] + v), [0]);
  const at = Number(d.now.slice(11, 13)) + Number(d.now.slice(14, 16)) / 60;
  const passed = Math.floor(at), full = grow(d.pace.today), before = d.pace.week && grow(d.pace.week);
  const points = full.slice(0, passed + 1).map((v, i) => [i, v]).concat([[at, full[24]]]);
  const top = Math.max(1, full[24], before ? before[24] : 0), pad = 4;
  const x = (hour) => pad + hour / 24 * (width - pad * 2), y = (v) => height - pad - v / top * (height - pad * 2);
  const line = (list, hex, alpha, thick) => {
    const path = new Path();
    list.forEach(([hour, v], i) => path[i ? 'addLine' : 'move'](new Point(x(hour), y(v))));
    ctx.addPath(path);
    ctx.setStrokeColor(color(hex, alpha));
    ctx.setLineWidth(thick);
    ctx.strokePath();
  };
  line([[0, 0], [24, 0]], C.ink, 0.15, 1);
  if (before) line(before.map((v, i) => [i, v]), C.line, 0.9, 1.5);
  line(points, C.amber, 1, 2.5);
  ctx.setFillColor(color(C.ink));
  ctx.fillEllipse(new Rect(x(at) - 3.5, y(full[24]) - 3.5, 7, 7));
  return ctx.getImage();
}

function chart(box, d, width, height) {
  const col = column(box, width);
  const img = col.addImage(pace(d, width, height));
  img.imageSize = new Size(width, height);
  if (!d.pace.week) return;
  col.addSpacer(3);
  const key = col.addStack();
  put(key, '—', Font.boldSystemFont(9), C.line);
  key.addSpacer(3);
  put(key, 'неделю назад', Font.systemFont(9), C.dim);
}

/** Ряд цифр во всю ширину: подпись сверху, число под ней. */
function figures(w, title, list) {
  w.addSpacer();
  put(w, title, Font.semiboldSystemFont(10), C.dim);
  w.addSpacer(5);
  const row = w.addStack();
  list.forEach(([name, value], i) => {
    if (i) row.addSpacer();
    const col = column(row);
    put(col, value, Font.mediumSystemFont(16), C.ink, 0.6);
    put(col, name, Font.systemFont(11), C.dim, 0.7);
  });
}

function wide(w, d) {
  head(w, d);
  w.addSpacer(2);
  const row = w.addStack();
  row.centerAlignContent();
  money(column(row), d, 34, true);
  row.addSpacer(10);
  chart(row, d, 104, 74);
}

function large(w, d) {
  wide(w, d);
  figures(w, 'ПО ПРОЕКТАМ', d.projects.map(([name, sum]) => [name, rub(sum)]));
  figures(w, 'ЗА ВЕСЬ ДЕНЬ', rivals(d).map(([name, value]) => [name, rub(value.day)]));
  figures(w, 'БОТ ЗВЁЗД СЕГОДНЯ', [['оплат', int(d.day.orders)], ['средний чек', rub(d.day.avg)], ['прибыль', rub(d.day.profit)],
    ['новых', int(d.day.new_buyers || 0)]]);
  w.addSpacer();
}

const nearest = (d) => rivals(d).pop();            // с чем сравнить одной строкой: «обычно», а пока истории мало — вчера
const TO = { вчера: 'ко вчера', 'неделю назад': 'к неделе назад', обычно: 'к обычному' };

const LOCK = {
  accessoryInline: (w, d) => { const r = nearest(d); w.addText(rub(d.today) + (r ? ' ' + change(d.today, r[1].same).text : '')); },
  accessoryCircular(w, d) {
    const r = nearest(d), sum = w.addText(brief(d.today));
    w.addAccessoryWidgetBackground = true;
    Object.assign(sum, { font: Font.semiboldSystemFont(14), lineLimit: 1, minimumScaleFactor: 0.5 }).centerAlignText();
    if (r) Object.assign(w.addText(change(d.today, r[1].same).text), { font: Font.systemFont(10), lineLimit: 1, minimumScaleFactor: 0.6 }).centerAlignText();
  },
  accessoryRectangular(w, d) {
    const r = nearest(d);
    Object.assign(w.addText('Buddy · ' + dayName(d).toLowerCase()), { font: Font.systemFont(12), lineLimit: 1 });
    Object.assign(w.addText(rub(d.today)), { font: Font.semiboldSystemFont(20), lineLimit: 1, minimumScaleFactor: 0.6 });
    if (r) Object.assign(w.addText(change(d.today, r[1].same).text + ' ' + TO[r[0]]), { font: Font.systemFont(12), lineLimit: 1, minimumScaleFactor: 0.7 });
  },
};

function build(d, family) {
  const w = new ListWidget(), onLock = family in LOCK;
  w.url = BASE;
  w.refreshAfterDate = new Date(Date.now() + (d.error ? RETRY_MIN : FRESH_MIN) * 60000);
  if (!onLock) {
    const back = new LinearGradient();
    back.colors = [color('#0c0a0d'), color('#1d130a')];
    back.locations = [0, 1];
    w.backgroundGradient = back;
    w.setPadding(14, 15, 14, 15);
  }
  if (d.error) {
    if (onLock) { w.addText('Buddy: нет данных'); return w; }
    put(w, 'Buddy', Font.semiboldSystemFont(14), C.amber);
    w.addSpacer(6);
    Object.assign(put(w, d.error, Font.systemFont(12), C.ink), { lineLimit: 5 });
  } else if (onLock) LOCK[family](w, d);
  else if (family === 'small') { head(w, d); w.addSpacer(); money(w, d, 32, false); }
  else if (family === 'medium') { w.addSpacer(); wide(w, d); w.addSpacer(); }
  else large(w, d);
  return w;
}

// ---------- запуск ----------
const data = await load();
if (config.runsInWidget || config.runsInAccessoryWidget) {
  Script.setWidget(build(data, config.widgetFamily || 'medium'));
} else {
  const note = new Alert();
  note.title = data.error ? 'Не получилось' : 'Готово';
  note.message = data.error || 'Телефон подключён. Теперь добавьте виджет Scriptable на экран «Домой» и выберите в нём этот скрипт.';
  note.addAction(data.error ? 'Понятно' : 'Показать виджет');
  await note.presentAlert();
  if (!data.error) await build(data, 'medium').presentMedium();
}
Script.complete();
