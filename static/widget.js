/* Окно «Виджет»: владелец копирует готовый текст виджета для айфона (scriptable.js) и вставляет его в приложение Scriptable.
   В тексте — одноразовый код: телефон сам меняет его на свой ключ, поэтому показать этот текст кому-то потом не опасно. */
(() => {
  'use strict';

  const MIN = 60, HOUR = 3600, DAY = 86400;
  let ui = null, text = '', drawn = 0;

  /** Готовый текст виджета: адрес этой страницы и одноразовый код вместо меток. */
  const fill = (template, page, code) => template.replace('__BASE__', String(page).split(/[?#]/)[0]).replace('__CODE__', code);

  function ago(sec) {
    if (sec < 2 * MIN) return 'только что';
    if (sec < HOUR) return Math.floor(sec / MIN) + ' мин назад';
    if (sec < DAY) return Math.floor(sec / HOUR) + ' ч назад';
    return Math.floor(sec / DAY) + ' дн назад';
  }
  const short = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short', timeZone: 'Europe/Moscow' });

  /** «подключён 22 дек. · обновлялся 7 мин назад». now — секунды. */
  const status = (p, now) => 'подключён ' + short.format(new Date(p.created * 1000)) + ' · обновлялся ' + ago(Math.max(0, now - p.seen));

  async function send(path, body) {
    const resp = await fetch(path, body === undefined ? { headers: { Accept: 'application/json' } }
      : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    if (resp.status === 401) { location.reload(); throw new Error('нужен вход'); }
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.error || 'Не получилось');
    return data;
  }

  function fail(err) {
    ui.error.textContent = err ? (err instanceof TypeError ? 'Нет связи с сервером статистики' : err.message) : '';
    ui.error.hidden = !err;
  }

  function row(p, index, now) {
    const li = document.createElement('li'), who = document.createElement('div');
    const name = document.createElement('strong'), note = document.createElement('span'), drop = document.createElement('button');
    li.className = 'partner phone';
    who.className = 'partner-who';
    name.textContent = 'Телефон ' + (index + 1);
    note.className = 'muted';
    note.textContent = status(p, now);
    drop.className = 'btn danger';
    drop.type = 'button';
    drop.textContent = 'Отключить';
    drop.setAttribute('aria-label', 'Отключить: ' + name.textContent);
    drop.addEventListener('click', async () => {
      if (!confirm('Отключить виджет на этом телефоне? Цифры на нём пропадут при следующем обновлении.')) return;
      try { await send('api/widgets', { action: 'remove', id: p.id }); fail(null); } catch (err) { fail(err); }
      refresh();
    });
    who.append(name, note);
    li.append(who, drop);
    return li;
  }

  async function refresh() {
    try {
      const now = Date.now() / 1000, { phones } = await send('api/widgets');
      ui.list.replaceChildren(...phones.map((p, i) => row(p, i, now)));
      ui.phones.hidden = !phones.length;
    } catch (err) { fail(err); }
  }

  /** Текст готовим заранее, до нажатия: айфон разрешает копировать только сразу по касанию. */
  async function prepare() {
    const turn = ++drawn;
    text = '';
    ui.copy.disabled = true;
    ui.copy.textContent = 'Готовлю…';
    try {
      const [file, made] = await Promise.all([fetch('scriptable.js'), send('api/widgets', { action: 'new' })]);
      if (!file.ok) throw new Error('Не получилось загрузить текст виджета');
      const template = await file.text();
      if (turn !== drawn) return;
      text = fill(template, location.href, made.code);
      ui.copy.disabled = false;
    } catch (err) {
      fail(err);
    }
    ui.copy.textContent = 'Скопировать виджет';
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
    } catch (err) {                                          // старый браузер или нет разрешения — через поле
      const box = document.createElement('textarea');
      box.value = text;
      box.readOnly = true;
      ui.dialog.append(box);
      box.select();
      const done = document.execCommand('copy');
      box.remove();
      if (!done) { fail(new Error('Не получилось скопировать. Откройте статистику в Safari и попробуйте там.')); return; }
    }
    fail(null);
    ui.copy.textContent = 'Скопировано ✓';
  }

  function mount(parts) {
    ui = parts;
    ui.open.addEventListener('click', () => {
      fail(null);
      ui.dialog.showModal();
      prepare();
      refresh();
    });
    ui.close.addEventListener('click', () => ui.dialog.close());
    ui.dialog.addEventListener('click', (ev) => { if (ev.target === ui.dialog) ui.dialog.close(); });   // по фону
    ui.copy.addEventListener('click', copy);
  }

  /** Кнопка «Виджет» — только владельцу (вошёл паролем). */
  function show(session) {
    if (ui) ui.open.hidden = !(session && session.auth && session.ok && !session.partner);
  }

  window.BuddyWidget = { mount, show, fill, status };
})();
