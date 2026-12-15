/* Партнёры: владелец даёт вход по личной ссылке, партнёр открывает её и видит статистику без пароля.
   Ссылка срабатывает один раз; код стоит после «#», поэтому не уходит на сервер и не попадает в журналы. */
(function () {
  'use strict';

  const CODE_RE = /inv-[A-Za-z0-9_-]{16,60}/;
  const MIN = 60, HOUR = 3600, DAY = 86400;

  /** Код приглашения из адреса, ссылки или вставленного текста; нет — null. */
  function codeFrom(text) {
    const m = String(text || '').match(CODE_RE);
    return m ? m[0] : null;
  }

  /** Ссылка-приглашение на эту же страницу. */
  function linkFor(base, code) {
    return String(base).split('#')[0] + '#invite=' + code;
  }

  function ago(sec) {
    if (sec < MIN) return 'только что';
    if (sec < HOUR) return Math.floor(sec / MIN) + ' мин назад';
    if (sec < DAY) return Math.floor(sec / HOUR) + ' ч назад';
    return Math.floor(sec / DAY) + ' дн назад';
  }

  /** Короткая строка про партнёра: входил ли, когда был, ждёт ли неоткрытая ссылка. now — секунды. */
  function status(p, now) {
    const parts = [];
    if (!p.devices) parts.push(p.waiting ? 'ссылка ещё не открыта' : 'ссылка устарела — сделайте новую');
    else {
      parts.push(p.seen ? 'был ' + ago(Math.max(0, now - p.seen)) : 'входил');
      if (p.waiting) parts.push('есть неоткрытая ссылка');
    }
    return parts.join(' · ');
  }

  async function send(path, body) {
    const resp = await fetch(path, {
      method: body === undefined ? 'GET' : 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const data = await resp.json().catch(() => ({}));
    return { ok: resp.ok, status: resp.status, data, error: data.error || 'Не получилось' };
  }

  /** Вход по коду из ссылки: { ok, error }. */
  async function redeem(code) {
    try {
      const out = await send('api/invite', { code });
      return { ok: out.ok, error: out.ok ? '' : out.error };
    } catch (err) {
      return { ok: false, error: 'Нет связи с сервером статистики' };
    }
  }

  // ---------- окно «Партнёры» (только у владельца) ----------
  let ui = null;
  let link = '';

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function fail(text) {
    ui.error.textContent = text;
    ui.error.hidden = !text;
  }

  function showInvite(made) {
    link = linkFor(location.href, made.code);
    ui.inviteFor.textContent = 'Ссылка для «' + made.name + '»';
    ui.inviteLink.value = link;
    ui.copy.textContent = 'Скопировать';
    ui.invite.hidden = false;
    ui.inviteLink.focus();
    ui.inviteLink.select();
  }

  function row(p, now) {
    const li = el('li', 'partner');
    const who = el('div', 'partner-who');
    who.append(el('strong', '', p.name), el('span', 'muted', status(p, now)));
    const again = el('button', 'btn', 'Ссылка');
    again.type = 'button';
    again.setAttribute('aria-label', 'Новая ссылка для ' + p.name);
    again.addEventListener('click', () => act({ action: 'link', id: p.id }));
    const drop = el('button', 'btn danger', 'Удалить');
    drop.type = 'button';
    drop.setAttribute('aria-label', 'Удалить ' + p.name);
    drop.addEventListener('click', () => {
      if (confirm('Удалить «' + p.name + '»? Вход у него пропадёт сразу.')) act({ action: 'remove', id: p.id });
    });
    li.append(who, again, drop);
    return li;
  }

  async function refresh() {
    let out;
    try { out = await send('api/partners'); } catch (err) { fail('Нет связи с сервером статистики'); return; }
    if (out.status === 401) { location.reload(); return; }
    if (!out.ok) { fail(out.error); return; }
    const now = Date.now() / 1000;
    const list = out.data.partners || [];
    ui.list.replaceChildren(...list.map((p) => row(p, now)));
    ui.empty.hidden = list.length > 0;
  }

  async function act(body) {
    fail('');
    let out;
    try { out = await send('api/partners', body); } catch (err) { fail('Нет связи с сервером статистики'); return; }
    if (out.status === 401) { location.reload(); return; }
    if (!out.ok) { fail(out.error); return; }
    if (out.data.code) showInvite(out.data);
    else if (body.action === 'remove') ui.invite.hidden = true;
    refresh();
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(link);
    } catch (err) {
      ui.inviteLink.select();
      document.execCommand('copy');
    }
    ui.copy.textContent = 'Скопировано';
  }

  function mount(parts) {
    ui = parts;
    ui.share.hidden = typeof navigator.share !== 'function';
    ui.open.addEventListener('click', () => {
      fail('');
      ui.invite.hidden = true;
      ui.dialog.showModal();
      refresh();
    });
    ui.close.addEventListener('click', () => ui.dialog.close());
    ui.dialog.addEventListener('click', (ev) => { if (ev.target === ui.dialog) ui.dialog.close(); });   // по фону
    ui.form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      ui.add.disabled = true;
      await act({ action: 'add', name: ui.name.value });
      ui.add.disabled = false;
      if (ui.error.hidden) ui.name.value = '';
    });
    ui.copy.addEventListener('click', copy);
    ui.share.addEventListener('click', () => {
      navigator.share({ title: 'Buddy — статистика', url: link }).catch(() => {});
    });
  }

  /** Кнопка «Партнёры» — только владельцу (вошёл паролем). */
  function show(session) {
    if (ui) ui.open.hidden = !(session && session.auth && session.ok && !session.partner);
  }

  window.BuddyPartners = { mount, show, redeem, codeFrom, linkFor, status };
})();
