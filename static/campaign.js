/* Умные рассылки во вкладке «Возвраты»: включить и поставить на паузу, сколько ушло сегодня,
   варианты текста каждой группы с итогами (кому ушёл, сколько вернулось, доля людей на сегодня, шанс быть лучшим),
   одобрение новых вариантов, свой вариант, пример себе в Telegram, сроки «когда писать» и журнал решений.
   Решения отправляются на сервер (api/winback/...): их принимает только владелец. */
(() => {
  'use strict';

  const NF = new Intl.NumberFormat('ru-RU');
  const int = (n) => NF.format(Math.round(n || 0));
  const pct = (v) => (v == null ? '—' : new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1 }).format(v) + '%');
  const STATUS = { active: 'идёт', pending: 'на проверке', off: 'выключен' };
  const SOURCE = { base: 'первый текст', claude: 'предложил разбор', manual: 'добавлен вами' };
  const STATE = { off: 'на паузе', hours: 'ждёт своих часов', idle: 'всё отправлено', sending: 'отправляет', wait: 'запускается',
    error: 'сбой' };
  const MY_ID_KEY = 'buddyMyTelegramId';
  const FEW = 100;                         // меньше стольких отправок — итог варианта пока не о чём не говорит

  function plural(n, one, few, many) {
    const t = Math.abs(n) % 100, u = t % 10;
    if (t > 10 && t < 20) return many;
    return u === 1 ? one : u >= 2 && u <= 4 ? few : many;
  }

  /** Вариант словами: сколько ушло и вернулось, доля людей сегодня. */
  function variantLine(v) {
    if (v.status !== 'active') return v.status === 'pending' ? 'Ждёт вашего «Одобрить»' : 'Не уходит людям';
    const parts = [];
    parts.push(v.sent ? 'ушёл ' + int(v.sent) + ' ' + plural(v.sent, 'человеку', 'людям', 'людям') + (v.rate == null ? '' : ', вернулись ' + pct(v.rate))
      : 'ещё не уходил');
    if (v.share != null) parts.push('сегодня — ' + Math.round(v.share * 100) + '% людей');
    if (v.blocked) parts.push('заблокировали бота ' + pct(v.blocked_pct));
    return parts.join(' · ');
  }

  /** Лучший в группе: самый большой шанс быть лучшим, если отправок уже достаточно. */
  function leader(list) {
    const active = list.filter((v) => v.status === 'active' && v.sent >= FEW && v.p_best != null);
    if (active.length < 2) return null;
    return active.reduce((a, b) => (b.p_best > a.p_best ? b : a)).id;
  }

  /** Срок словами: доля, итог против контроля. */
  function armLine(a) {
    if (!a.sent || !a.control) return 'итога пока нет';
    if (a.rate == null) return 'по людям не видно';
    return 'вернулись ' + pct(a.rate) + ' против ' + pct(a.control_rate) + ' без сообщения';
  }

  // ---------- рисование ----------
  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }
  function button(cls, text, onClick) {
    const b = el('button', 'btn small ' + (cls || ''), text);
    b.type = 'button';
    b.addEventListener('click', onClick);
    return b;
  }

  let ui = null, busy = false;

  async function act(path, body, okText) {
    if (busy) return;
    busy = true;
    say('Сохраняю…');
    try {
      const resp = await fetch('api/winback/' + path, {
        method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' }, body: JSON.stringify(body),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) { say(data.error || 'Не получилось', true); return; }
      say(data.note || okText || 'Готово');      // у пробы — оставил ли Telegram анимированные эмодзи
      if (ui.reload) ui.reload();
    } catch (err) {
      say('Нет связи с сервером', true);
    } finally {
      busy = false;
    }
  }
  function say(text, bad) {
    if (!ui || !ui.toast) return;
    ui.toast.textContent = text;
    ui.toast.classList.toggle('bad', !!bad);
    ui.toast.hidden = false;
    clearTimeout(say.timer);
    say.timer = setTimeout(() => { ui.toast.hidden = true; }, Math.max(3500, text.length * 70));   // длинное — дольше
  }

  function myId() {
    let id = '';
    try { id = localStorage.getItem(MY_ID_KEY) || ''; } catch (err) { /* память недоступна — спросим каждый раз */ }
    if (!id) {
      id = (window.prompt('Ваш Telegram ID (цифры) — пришлю пример туда. Узнать: бот @userinfobot', '') || '').trim();
      if (!/^\d{4,15}$/.test(id)) return '';
      try { localStorage.setItem(MY_ID_KEY, id); } catch (err) { /* не запомнили — не страшно */ }
    }
    return id;
  }

  /** Включение рассылки, лимит, как идёт сегодня. */
  function panel(lab) {
    const s = lab.sending, box = el('div', 'wb-send' + (s.on ? ' on' : ''));
    const head = el('div', 'wb-send-head');
    const title = el('div');
    title.append(el('h3', null, s.on ? 'Рассылка включена' : 'Рассылка выключена'),
      el('p', 'wb-line', s.token
        ? 'Пишет каждому в его время, с ' + s.hours[0] + ':00 до ' + s.hours[1] + ':00, не больше ' + int(s.cap) + ' ' + plural(s.cap, 'человека', 'человек', 'человек')
          + ' в день от каждого бота' + (s.state && s.state.state ? ' · сейчас ' + (STATE[s.state.state] || s.state.state) : '')
        : 'Нужен токен бота звёзд: на сервере один раз выполните install.sh bot-token'));
    const titles = s.titles || {};
    const missing = Object.keys(titles).filter((b) => !(s.bots || []).includes(b));
    if (s.token && missing.length) {        // этим ботам писать пока нечем: их группы не выбираются
      title.append(el('p', 'wb-few', 'Без токена молчат: ' + missing.map((b) => titles[b]).join(', ')
        + '. На сервере: install.sh bot-token ' + missing.join(' / ')));
    }
    head.append(title);
    if (s.token) {
      head.append(button(s.on ? '' : 'primary', s.on ? 'Пауза' : 'Включить рассылку', () => {
        if (!s.on && !window.confirm('Включить рассылку? Бот начнёт писать выбранным людям с ' + s.hours[0] + ':00 до ' + s.hours[1]
          + ':00, не больше ' + int(s.cap) + ' в день.')) return;
        act('sending', { on: !s.on }, s.on ? 'Рассылка на паузе' : 'Рассылка включена');
      }));
      head.append(button('', 'Лимит', () => {
        const cap = Number((window.prompt('Сколько человек в день, не больше:', String(s.cap)) || '').trim());
        if (Number.isInteger(cap) && cap >= 1) act('sending', { cap }, 'Лимит: ' + int(cap) + ' в день');
      }));
    }
    box.append(head);
    if (s.state && s.state.error) box.append(el('p', 'wb-few', 'Сбой: ' + s.state.error));
    if (s.sent || s.queued) {
      box.append(el('p', 'wb-line', 'Выбор ' + s.day.split('-').reverse().slice(0, 2).join('.') + ': отправлено ' + int(s.sent)
        + (s.blocked ? ' (не дошло ' + int(s.blocked) + ': заблокировали бота)' : '') + ', в очереди ' + int(s.queued)
        + (s.failed ? ', с ошибкой ' + int(s.failed) : '')));
    }
    return box;
  }

  // Для кого вариант в группах «Пора пополнить» и «Вторая покупка»: что человек брал последним
  // (у бота звёзд — звёзды, подарки, Gram; у Steam-бота — App Store, Steam, PlayStation, Roblox, другие карты).
  const FOR_STARS = { stars: 'для звёзд', gift: 'для подарков', topup: 'для Gram', games: 'для игр и карт' };
  const FOR_STEAM = { appstore: 'для App Store', steam: 'для Steam', playstation: 'для PlayStation', roblox: 'для Roblox',
    other: 'для других карт' };
  const FOR_REF = { loyal: 'для постоянных', opened: 'смотрели рефералку', gifter: 'дарят другим' };
  const FOR_FRIEND = { inviter: 'уже приводили друзей', came: 'пришли от друга', fresh: 'первая покупка', regular: 'покупали не один раз' };
  const FOR_CART = { stars_regular: 'для обычной цены звёзд', stars: 'для цены подписчика', premium: 'для Premium',
    gift: 'для подарков', bear: 'медведя ещё не дарили' };
  // GPT-бот (gptgroups.py): во что упёрся, упирался ли затихший в лимит, пользовался ли новичок ботом.
  const FOR_GPT_REGULAR = { regular_photo: 'не хватило фото', regular_ask: 'не хватило вопросов' };
  const FOR_GPT_LIMIT = { image: 'для картинок', video: 'для видео', music: 'для музыки', voice: 'для голоса', chat: 'для чата' };
  const FOR_GPT_QUIET = { hit: 'упирались в лимит', plain: 'в лимит не упирались' };
  const FOR_GPT_FIRST = { used: 'пользовались ботом', idle: 'ничего не спросили' };
  // VPN-бот (vpngroups.py): когда вышел срок и сколько раз платил; на чём остановился новичок.
  const FOR_VPN_BACK = { outage: 'не работала оплата', many: 'платили 2+ раза', once: 'платили один раз' };
  const FOR_VPN_SETUP = { silent: 'не ответили боту', noapp: 'нет приложения' };
  const FOR_VPN_SOON = { soon_many: 'платят 2-й раз и дольше', soon_once: 'первый срок', soon_holiday: 'срок выйдет в праздники' };
  const FOR_VPN_LOST = { lost_friend: 'половине: позвать друга', lost_price: 'половине: месяц за деньги' };
  const FOR_VPN_CART = { cart_first: 'ни разу не платили', cart_again: 'уже платили раньше' };
  const FOR = Object.assign({}, FOR_VPN_BACK, FOR_VPN_SETUP, FOR_VPN_SOON, FOR_VPN_LOST, FOR_VPN_CART, FOR_STARS, FOR_STEAM, { stars_regular: FOR_CART.stars_regular, premium: FOR_CART.premium,
    bear: FOR_CART.bear }, FOR_REF, FOR_FRIEND, FOR_GPT_REGULAR, FOR_GPT_LIMIT, FOR_GPT_QUIET, FOR_GPT_FIRST);

  function forOptions(groupKey) {
    if (groupKey === 'rhythm' || groupKey === 'second') return FOR_STARS;
    if (groupKey === 'steam_rhythm' || groupKey === 'steam_second') return FOR_STEAM;
    if (groupKey === 'cart') return FOR_CART;
    if (groupKey === 'ref_invite') return FOR_REF;
    if (groupKey === 'ref_friend') return FOR_FRIEND;
    if (groupKey === 'steam_friend' || groupKey === 'gram_friend') return { fresh: FOR_FRIEND.fresh, regular: FOR_FRIEND.regular };
    if (groupKey === 'gpt_regular') return FOR_GPT_REGULAR;
    if (groupKey === 'gpt_limit') return FOR_GPT_LIMIT;
    if (groupKey === 'gpt_quiet') return FOR_GPT_QUIET;
    if (groupKey === 'gpt_first') return FOR_GPT_FIRST;
    if (groupKey === 'vpn_back') return FOR_VPN_BACK;
    if (groupKey === 'vpn_setup') return FOR_VPN_SETUP;
    if (groupKey === 'vpn_soon') return FOR_VPN_SOON;
    if (groupKey === 'vpn_lost') return FOR_VPN_LOST;
    if (groupKey === 'vpn_cart') return FOR_VPN_CART;
    return null;
  }

  function variantCard(v, best, message) {
    const card = el('div', 'wb-var ' + v.status + (v.id === best ? ' best' : ''));
    const meta = el('div', 'wb-var-meta');
    meta.append(el('span', 'wb-chip ' + v.status, STATUS[v.status] || v.status), el('span', 'wb-var-no', '№' + v.id));
    if (v.id === best) meta.append(el('span', 'wb-chip best', 'лучший'));
    if (FOR[v.product]) meta.append(el('span', 'wb-chip for', FOR[v.product]));
    meta.append(el('span', 'wb-var-src', SOURCE[v.source] || v.source));
    card.append(meta, message({ text: v.text, button: v.button, grp: v.grp, product: v.product }), el('p', 'wb-line', variantLine(v)));
    if (v.why && v.source !== 'base') card.append(el('p', 'wb-why', v.why));
    if (v.note) card.append(el('p', 'wb-few', v.note));
    const acts = el('div', 'wb-var-acts');
    if (v.status === 'pending') {
      acts.append(button('primary', 'Одобрить', () => act('variant', { id: v.id, action: 'approve' }, 'Одобрен — пойдёт со следующего выбора')),
        button('', 'Отклонить', () => act('variant', { id: v.id, action: 'reject' }, 'Отклонён')));
    } else if (v.status === 'active') {
      acts.append(button('', 'Выключить', () => act('variant', { id: v.id, action: 'off' }, 'Выключен')));
    } else if (v.status === 'off') {
      acts.append(button('', 'Включить снова', () => act('variant', { id: v.id, action: 'on' }, 'Снова включён')));
    }
    acts.append(button('ghost', 'Прислать мне', () => {
      const id = myId();
      if (id) act('test', { chat_id: id, variant: v.id }, 'Отправил пример вам в Telegram');
    }));
    card.append(acts);
    return card;
  }

  function addForm(groupKey) {
    const details = el('details', 'wb-add');
    details.append(el('summary', null, 'Добавить свой вариант'));
    const text = el('textarea');
    text.rows = 4;
    text.maxLength = 700;
    text.placeholder = 'Первая строка — заголовок, например «Привет, {имя}!», ниже — текст. {имя} — имя из профиля, **так** — жирным'
      + (groupKey === 'rhythm' || groupKey === 'second' ? ', {звёзды} — сколько брал в прошлый раз (для звёзд), {сервис} — что пополнял (для игр и карт)' : '')
      + (groupKey.startsWith('gram_') ? ', {gram} — сколько Gram брал в прошлый раз' : '')
      + (groupKey === 'cart' ? ', {что} — что выбирал: «500 звёзд», «Premium на 3 месяца»' : '')
      + (groupKey === 'premium' ? ', {дата} — когда кончается Premium' : '')
      + (groupKey === 'vpn_soon' ? ', {дата} — когда кончится подписка, {раз} — сколько раз платил' : '')
      + (groupKey === 'vpn_past' ? ', {дата} — когда пользовался VPN: «в марте»' : '')
      + (groupKey.startsWith('steam_') || groupKey.startsWith('gram_') ? '. Значок раздела бот поставит перед заголовком сам'
        : '. ⭐ 👑 🎁 🔄 придут анимированными эмодзи бота' + (groupKey === 'premium' ? ' (👑 — значок срока Premium человека)' : ''));
    const btn = el('input');
    btn.maxLength = 40;
    btn.placeholder = groupKey.startsWith('steam_')
      ? 'Надпись кнопки: «Открыть Buddy» — меню Steam-бота, другая — раздел товара (App Store, Steam…)'
      : groupKey.startsWith('gram_') ? 'Надпись кнопки, например «Купить Gram» — откроет покупку Gram'
        : 'Надпись кнопки, например «Купить звёзды» — откроет раздел, как в меню бота';
    const options = forOptions(groupKey);
    const forWhom = options ? el('select') : null;
    if (forWhom) {
      forWhom.setAttribute('aria-label', 'Для кого: что человек брал последним');
      for (const [key, label] of Object.entries(options)) {
        const opt = el('option', null, label);
        opt.value = key;
        forWhom.append(opt);
      }
      details.append(forWhom);
    }
    details.append(text, btn, button('primary', 'На проверку', () => {
      act('propose', { group: groupKey, text: text.value, button: btn.value, why: 'добавлен вручную',
        product: forWhom ? forWhom.value : null }, 'Добавлен — одобрите, и он пойдёт людям');
    }));
    return details;
  }

  /** Блок группы: варианты, сроки, свой вариант. message — как рисовать пузырь сообщения (из winback.js). */
  function groupBlock(groupKey, lab, message) {
    const g = lab && lab.groups && lab.groups[groupKey];
    if (!g) return null;
    const box = el('div', 'wb-lab');
    const best = leader(g.variants);
    const order = { pending: 0, active: 1, off: 2 };
    const list = g.variants.slice().sort((a, b) => order[a.status] - order[b.status] || (b.share || 0) - (a.share || 0));
    box.append(el('h4', null, 'Варианты текста'));
    for (const v of list) box.append(variantCard(v, best, message));
    box.append(addForm(groupKey));
    const arms = el('dl', 'wb-arms');
    for (const a of g.arms) {
      const row = el('div');
      row.append(el('dt', null, a.title), el('dd', 'wb-arm-share', a.share == null ? '—' : Math.round(a.share * 100) + '% людей'),
        el('dd', 'wb-arm-line', armLine(a)));
      arms.append(row);
    }
    box.append(el('h4', null, 'Когда писать'), arms);
    return box;
  }

  /** Прогресс словами: изменение с начала. */
  function progressChange(p) {
    if (!p || p.delta == null) return null;
    if (p.change != null) {
      if (p.change === 0) return { dir: 'flat', text: 'так же, как в первые недели' };
      return { dir: p.change > 0 ? 'up' : 'down', text: (p.change > 0 ? '▲ лучше на ' : '▼ хуже на ') + Math.abs(p.change) + '% с первых недель' };
    }
    const d = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1, signDisplay: 'always' }).format(p.delta);
    return { dir: p.delta > 0 ? 'up' : p.delta < 0 ? 'down' : 'flat', text: d + ' на 100 сообщений с первых недель' };
  }

  const SVGNS = 'http://www.w3.org/2000/svg';
  function svg(tag, attrs) {
    const node = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, v);
    return node;
  }
  const weekLabel = (w) => new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short', timeZone: 'UTC' })
    .format(Date.UTC(+w.slice(0, 4), +w.slice(5, 7) - 1, +w.slice(8, 10)));

  /** Главный показатель: сколько человек на 100 сообщений рассылка возвращает сверх «купили бы и так», по неделям. */
  // Уровень работы всех рассылок: сколько человек на 100 сообщений возвращают сверх тех, кто купил бы и так.
  const LEVELS = [['bad', 'не помогает'], ['weak', 'слабо'], ['good', 'хорошо'], ['great', 'отлично']];
  const SCALE = { from: -1, to: 5 };                          // где на шкале стоит отметка: от −1 до 5 на 100

  /** Положение отметки на шкале в процентах. */
  function scalePos(per100) {
    const v = Math.min(SCALE.to, Math.max(SCALE.from, per100 || 0));
    return (v - SCALE.from) / (SCALE.to - SCALE.from) * 100;
  }

  /** Общий итог всех рассылок: шкала «не помогает → отлично», сколько вернули людей и рублей сверх контроля. */
  function overallBlock(lab) {
    const o = lab && lab.overall, box = el('div', 'wb-overall');
    box.append(el('h3', null, 'Как работают рассылки'));
    if (!o || !o.sent) {
      box.append(el('p', 'wb-line', 'Шкала оживёт через неделю после первых отправок: тогда станет видно, сколько людей '
        + 'рассылка вернула сверх тех, кто купил бы и так.'));
      return box;
    }
    const scale = el('div', 'wb-scale');
    scale.setAttribute('role', 'img');
    scale.setAttribute('aria-label', o.level ? 'Уровень: ' + LEVELS.find(([k]) => k === o.level)[1] : 'Уровень пока не ясен');
    for (const [key, label] of LEVELS) scale.append(el('span', 'wb-seg ' + key + (key === o.level ? ' on' : ''), label));
    if (o.level) {
      const mark = el('i', 'wb-mark');
      mark.style.left = scalePos(o.per100).toFixed(1) + '%';
      scale.append(mark);
    }
    box.append(scale);
    if (!o.level) box.append(el('p', 'wb-overall-head', 'Оценки пока нет: мало закрытых итогов'));
    else if (o.level === 'bad') box.append(el('p', 'wb-overall-head', 'Пока не видно пользы: без сообщения покупают не реже'));
    else {
      box.append(el('p', 'wb-overall-head', 'Вернули ≈ ' + int(o.returned) + ' ' + plural(o.returned, 'человека', 'человек', 'человек')
        + (o.extra_rub > 0 ? ' и ≈ ' + int(o.extra_rub) + ' ₽' : '') + ' сверх тех, кто купил бы и так'));
    }
    const lines = ['Написали ' + int(o.sent) + ' ' + plural(o.sent, 'человеку', 'людям', 'людям')
      + (o.waiting ? ' · ждём итога у ' + int(o.waiting) : '')];
    if (o.closed && o.control_rate != null) {
      lines.push('Купили за неделю после сообщения ' + pct(o.rate) + ', без сообщения — ' + pct(o.control_rate));
    }
    for (const line of lines) box.append(el('p', 'wb-line', line));
    return box;
  }

  /** Проверка, что рассылка не делает глупостей: повторов одному человеку быть не должно. */
  function safetyLine(lab) {
    const s = lab && lab.safety;
    if (!s) return null;
    const notes = [];
    if (s.same_text) notes.push('тот же текст второй раз: ' + int(s.same_text));
    if (s.unknown) notes.push('Telegram не ответил (повтор не шлём): ' + int(s.unknown));
    if (s.skipped) notes.push('купили сами до своего часа — не писали: ' + int(s.skipped));
    const head = s.ok ? '✓ Повторов нет: каждому не больше одного сообщения в неделю от всех ботов'
      : '⚠ Есть повторы: за день ' + int(s.repeats_day) + ', за неделю ' + int(s.repeats_week) + ' — разберусь';
    return el('p', 'wb-line' + (s.ok ? '' : ' wb-few'), head + (notes.length ? ' · ' + notes.join(' · ') : ''));
  }

  /** Когда писать: своё время каждого против «всем в 17:00» — по приросту к контролю. */
  function hoursBlock(lab) {
    const list = lab && lab.hours;
    if (!list || !list.length) return null;
    const box = el('div', 'wb-hours');
    box.append(el('h3', null, 'Когда писать'),
      el('p', 'wb-line', 'Каждому — в тот час, когда он обычно платит (по всем его покупкам во всех ботах). Часть людей '
        + 'для сравнения получает сообщение в 17:00; что работает лучше, тому система отдаёт больше людей.'));
    for (const h of list) {
      const share = h.share == null ? '' : ' · доля ' + Math.round(h.share * 100) + '%';
      box.append(el('p', 'wb-line', h.title + share + ' — ' + armLine(h)));
    }
    return box;
  }

  const PATH_NOTE = { 'после нашего сообщения': 'рассылка', 'подписался на канал и купил дешевле': 'подписка' };
  const timeOf = (ts) => String(ts || '').slice(11, 16);

  /** Что работает: почему одни платят, а другие нет (связи по экранам оплаты), как возвращаются бросившие,
   *  свежие случаи возврата и что проверить рассылкой. Связи — не доказательства: каждую проверяет контроль. */
  function insightsBlock(lab) {
    const ins = lab && lab.insights;
    if (!ins || !ins.drivers || !ins.drivers.screens) return null;
    const dr = ins.drivers, box = el('div', 'wb-insights');
    const st = dr.strata || {};
    box.append(el('h3', null, 'Что работает'), el('p', 'wb-line', 'Экранов оплаты за ' + ins.days + ' дней: ' + int(dr.screens)
      + ', оплачено ' + pct(dr.rate) + ' (новички — ' + pct(st['впервые']) + ', уже покупавшие — ' + pct(st['уже покупал'])
      + '). Связи — не доказательства: каждую проверяем рассылкой с контролем.'));
    for (const d of dr.dims) {
      const strong = d.values.filter((v) => v.strong);
      if (!strong.length && d.key !== 'buyer') continue;       // без сильных связей — не загромождаем
      const ul = el('ul', 'wb-drivers');
      for (const v of d.values) {
        const li = el('li', v.strong ? (v.diff > 0 ? 'up' : 'down') : null);
        li.append(el('span', 'wb-drv-what', v.value), el('span', 'wb-drv-rate', pct(v.rate)),
          el('span', 'wb-drv-diff', (v.diff > 0 ? '+' : '') + String(v.diff).replace('.', ',') + ' п.п.'));
        const w = v.within || {};
        const inside = Object.entries(w).map(([k, c]) => (k === 'впервые' ? 'новички ' : 'покупавшие ')
          + (c.diff > 0 ? '+' : '') + String(c.diff).replace('.', ','));
        if (inside.length) li.append(el('span', 'wb-drv-within', inside.join(' · ')));
        ul.append(li);
      }
      box.append(el('h4', null, d.title), ul);
    }
    const cb = ins.comebacks;
    if (cb && cb.abandoned) {
      box.append(el('h4', null, 'Как возвращаются бросившие оплату'), el('p', 'wb-line', 'Бросили ' + int(cb.abandoned)
        + ', купили в течение недели ' + int(cb.returned) + ' (' + pct(cb.rate) + ').'));
      const ul = el('ul', 'wb-drivers paths');
      for (const p of cb.paths) {
        const li = el('li', PATH_NOTE[p.path] ? 'up' : null);
        li.append(el('span', 'wb-drv-what', p.path), el('span', 'wb-drv-rate', int(p.n)),
          el('span', 'wb-drv-diff', pct(p.share) + ' · обычно через ' + String(p.median_hours).replace('.', ',') + ' ч'));
        ul.append(li);
      }
      box.append(ul);
      if (cb.cases && cb.cases.length) {
        const cases = el('ul', 'wb-cases');
        for (const c of cb.cases.slice(0, 6)) {
          cases.append(el('li', null, c.what + ': бросил ' + c.abandoned.slice(5, 10).split('-').reverse().join('.') + ' в '
            + timeOf(c.abandoned) + (c.message_at ? ' → наше сообщение в ' + timeOf(c.message_at) : '')
            + ' → купил ' + (c.paid_at.slice(0, 10) !== c.abandoned.slice(0, 10)
              ? c.paid_at.slice(5, 10).split('-').reverse().join('.') + ' ' : '') + 'в ' + timeOf(c.paid_at) + ' (' + c.path + ')'));
        }
        box.append(el('h4', null, 'Последние возвраты'), cases);
      }
    }
    if (ins.hypotheses && ins.hypotheses.length) {
      const ul = el('ul', 'wb-hyp');
      for (const h of ins.hypotheses) ul.append(el('li', null, h));
      box.append(el('h4', null, 'Что проверить рассылкой'), ul);
    }
    return box;
  }

  function progressBlock(lab) {
    const p = lab && lab.progress, box = el('div', 'wb-progress');
    box.append(overallBlock(lab));
    const safe = safetyLine(lab), hours = hoursBlock(lab);
    if (safe) box.append(safe);
    if (hours) box.append(hours);
    const works = insightsBlock(lab);
    if (works) box.append(works);
    box.append(el('h3', null, 'Прогресс рассылки'));
    if (!p || p.now == null) {
      box.append(el('p', 'wb-line', 'Появится через неделю после первых отправок: смотрим, сколько людей рассылка '
        + 'вернула сверх тех, кто купил бы и так.'));
      return box;
    }
    const nf = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1, signDisplay: 'exceptZero' });
    const head = el('div', 'wb-progress-head');
    head.append(el('span', 'wb-progress-num', nf.format(p.now)),
      el('span', 'wb-progress-unit', 'человека на 100 сообщений возвращает рассылка сверх тех, кто купил бы и так'));
    box.append(head);
    const ch = progressChange(p);
    if (ch) box.append(el('p', 'wb-progress-vs ' + ch.dir, ch.text + ' (было ' + nf.format(p.start) + ')'));
    const weeks = p.weeks;
    if (weeks.length > 1) {
      const H = 64, W = 12, G = 4, max = Math.max(0.5, ...weeks.map((w) => Math.abs(w.per100)));
      const neg = weeks.some((w) => w.per100 < 0), zero = neg ? H / 2 : H;
      const scale = (neg ? H / 2 : H) / max;
      const pic = svg('svg', { viewBox: '0 0 ' + (weeks.length * (W + G) - G) + ' ' + H, preserveAspectRatio: 'none',
        class: 'wb-progress-bars', role: 'img', 'aria-label': 'Сверх тех, кто купил бы и так, по неделям' });
      const pick = el('p', 'wb-line', 'Нажмите на неделю — покажу её цифры');
      weeks.forEach((w, i) => {
        const h = Math.max(1, Math.abs(w.per100) * scale);
        const rect = svg('rect', { x: i * (W + G), y: w.per100 >= 0 ? zero - h : zero, width: W, height: h, rx: 1.5,
          class: w.per100 >= 0 ? 'up' : 'down' });
        const tell = () => {
          pick.textContent = 'Неделя с ' + weekLabel(w.week) + ': ' + nf.format(w.per100) + ' на 100 · писали ' + int(w.sent)
            + ', вернулись ' + pct(w.rate) + ' против ' + pct(w.control_rate) + ' без сообщения';
        };
        rect.addEventListener('click', tell);
        rect.addEventListener('mouseenter', tell);
        pic.append(rect);
      });
      pic.append(svg('line', { x1: 0, x2: weeks.length * (W + G), y1: zero, y2: zero, class: 'zero' }));
      const axis = el('div', 'wb-progress-axis');
      axis.append(el('span', null, 'с ' + weekLabel(weeks[0].week)), el('span', null, 'неделя с ' + weekLabel(weeks[weeks.length - 1].week)));
      box.append(pic, axis, pick);
    }
    return box;
  }

  function journalBlock(lab) {
    const box = el('div', 'wb-journal');
    if (!lab || !lab.journal || !lab.journal.length) return box;
    box.append(el('h3', null, 'Журнал: что поменялось'));
    const list = el('ol');
    for (const item of lab.journal) {
      const li = el('li', 'wb-j ' + item.kind);
      li.append(el('time', null, item.at.slice(8, 10) + '.' + item.at.slice(5, 7) + ' ' + item.at.slice(11, 16)), el('p', null, item.text));
      list.append(li);
    }
    box.append(list);
    return box;
  }

  /** @param {{toast: HTMLElement, reload: function()}} nodes */
  function mount(nodes) { ui = nodes; }

  window.BuddyCampaign = { act, myId, mount, panel, groupBlock, journalBlock, progressBlock, progressChange, variantLine, leader, armLine, scalePos };
})();
