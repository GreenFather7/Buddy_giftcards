/* Раздел «Возвраты» (адрес api/winback): кого система выбрала для напоминания, какой текст им уйдёт
   и что из этого вышло. Итог группы — через неделю после выбора: доля купивших среди тех, кому писали,
   против контроля (им не писали). Разница — «вернула рассылка», остальное купили бы и так или писали вхолостую.
   Дни, когда бот не писал, — замер: сколько выбранных возвращаются сами. */
(() => {
  'use strict';

  const NF = new Intl.NumberFormat('ru-RU');
  const int = (n) => NF.format(Math.round(n || 0));
  const rub = (n) => NF.format(Math.round(n || 0)) + ' ₽';
  const pct = (v) => (v == null ? '—' : new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1 }).format(v) + '%');
  const share = (part, all) => (all > 0 ? Math.round(part / all * 100) + '%' : '—');
  // Что бот подставит каждому своё: подписи для плашек в тексте
  const SLOTS = { 'звёзды': 'сколько брал', 'дата': 'дата конца', 'имя': 'имя', gram: 'сколько Gram брал',
    'сервис': 'что пополнял', 'что': 'что выбирал', 'баланс': 'баланс в USDT',
    'друзья': 'сколько друзей привёл', 'где': 'где взять звёзды или Premium…', 'раз': 'сколько раз покупал', 'тариф': 'Plus или Pro',
    'покупка': 'что брал последним', 'остаток': 'что осталось' };

  function plural(n, one, few, many) {
    const t = Math.abs(n) % 100, u = t % 10;
    if (t > 10 && t < 20) return many;
    return u === 1 ? one : u >= 2 && u <= 4 ? few : many;
  }
  const people = (n) => int(n) + ' ' + plural(Math.round(n || 0), 'человек', 'человека', 'человек');

  /** '2026-12-16' → «16 дек.» */
  function dayLabel(day) {
    const [y, m, d] = String(day).split('-').map(Number);
    return new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short', timeZone: 'UTC' }).format(Date.UTC(y, m - 1, d));
  }

  /** Текст сообщения → куски: обычный текст и то, что бот подставит каждому своё ({звёзды}, {дата}). */
  const SLOTS_OF = { vpn_past: { 'дата': 'в каком месяце' } };   // у этой группы {дата} — когда человек пользовался VPN

  function parts(text, grp) {
    const own = SLOTS_OF[grp] || {};
    return String(text).split(/(\{[^}]+\})/).filter(Boolean).map((piece) => {
      const slot = /^\{([^}]+)\}$/.exec(piece);
      return slot ? { slot: slot[1], label: own[slot[1]] || SLOTS[slot[1]] || slot[1] } : { text: piece };
    });
  }

  /** Итог группы словами и долями для полоски. Без контроля «вернула» не посчитать — только купили. */
  function verdict(res) {
    if (!res || !res.send) return null;
    const known = res.extra != null;
    const extra = known ? Math.max(0, res.extra) : 0;
    const anyway = known ? res.anyway : res.bought;
    return {
      known, extra, anyway, idle: res.idle, helped: known && res.extra > 0,
      bar: [extra / res.send, anyway / res.send, res.idle / res.send],
      line: 'Писали ' + people(res.send) + ', купили ' + share(res.bought, res.send)
        + (res.control ? '; кому не писали — ' + share(res.control_bought, res.control) : ''),
    };
  }

  // ---------- рисование ----------
  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }

  function bar(fractions) {
    const track = el('div', 'wb-bar');
    track.setAttribute('aria-hidden', 'true');
    ['extra', 'anyway', 'idle'].forEach((kind, i) => {
      const seg = el('i', kind);
      seg.style.width = (Math.max(0, fractions[i]) * 100).toFixed(2) + '%';
      track.append(seg);
    });
    return track;
  }

  // Крупно — только число: «человек» и рубли — строкой ниже, чтобы три колонки влезали в телефон.
  function numbers(v, res, big) {
    const box = el('dl', big ? 'wb-nums big' : 'wb-nums');
    const word = (n) => plural(Math.round(n || 0), 'человек', 'человека', 'человек');
    const add = (cls, label, n, sub) => {
      const item = el('div', 'wb-num ' + cls);
      item.append(el('dt', null, label), el('dd', null, int(n)), el('dd', 'wb-num-sub', sub));
      box.append(item);
    };
    if (v.known) {
      add('extra', 'Вернула рассылка', v.extra, v.helped
        ? word(v.extra) + (res.extra_rub > 0 ? ' · +' + rub(res.extra_rub) : '') : 'не помогла');
      add('anyway', 'Купили бы и так', v.anyway, word(v.anyway));
    } else {
      add('anyway', 'Купили', res.bought, word(res.bought) + ' · сравнить не с кем');
    }
    add('idle', 'Вхолостую', v.idle, word(v.idle) + ' не купили');
    return box;
  }

  const HEAD_EMOJI = { premium: '⭐', premium_gift: '⭐', rhythm: '⭐', second: '⭐', first: '⭐', cart: '⭐',
    ref_invite: '🎁', ref_active: '🎁' };   // как campaign.HEAD_EMOJI
  const PRODUCT_HEAD = { gift: '🎁', topup: '💰' };   // у подарков в Telegram — значок того подарка, что человек дарил
  // Steam-бот — значок раздела товара (campaign.STEAM_HEAD), Gram-бот — значок Gram (campaign.GRAM_HEAD).
  const STEAM_HEAD = { appstore: '🍏', steam: '🎮', playstation: '🎮', roblox: '🎮' };

  const isFriend = (grp) => /_friend$/.test(grp);            // «Посоветуйте другу» трёх ботов (reffriend.GROUPS)

  function headIcon(grp, product) {
    if (grp.startsWith('steam_') || product === 'games') return '';   // у игр и карт — логотип сервиса (serviceLogo)
    if (grp.startsWith('gram_')) return '💎';
    if (grp === 'cart' && product === 'bear') return '🧸';      // медведя ещё не дарили: медведь в подарок
    if (isFriend(grp) || grp.startsWith('vpn_') || grp === 'gpt_regular') return '';     // анимированный значок картинкой (pictureIcon)
    return PRODUCT_HEAD[product] || HEAD_EMOJI[grp] || '';
  }

  /** Игры и карты (Steam-бот и раздел игр бота звёзд): в Telegram перед заголовком — анимированный значок сервиса
   *  (campaign.SERVICE_HEAD), здесь — его логотип. У «других карт» и игр бота звёзд значок того, что человек
   *  пополнял, поэтому в превью — общая карта. */
  function serviceLogo(grp, product) {
    const Logos = window.BuddyLogos;
    if (!Logos || !(grp.startsWith('steam_') || product === 'games')) return null;
    const name = STEAM_HEAD[product] ? product : grp === 'steam_first' ? 'steam' : 'other';   // новичкам Steam-бота — Steam
    const tile = el('span', 'feed-ico wb-head-ico');
    tile.setAttribute('data-logo', Logos.kind(name));
    tile.title = name === 'other' ? 'В Telegram — значок того, что человек пополнял (Steam, App Store, Google Play…)'
      : 'В Telegram — анимированный значок сервиса';
    tile.append(Logos.svg(Logos.kind(name)));
    return tile;
  }

  // Письма по списку всех людей VPN берут рисунки других писем (vpngroups.LIKE).
  const VPN_LIKE = { join: 'cart', help: 'outage', free: 'invite', week: 'invite', month_new: 'invite', month_paid: 'invite', month_tried: 'soon_holiday', past: 'trial', old: 'many', lost_friend: 'invite', lost_price: 'noapp', cart_first: 'cart', cart_again: 'cart' };

  /** «Посоветуйте другу», «постоянные» GPT-бота (gptgroups.HEAD) и письма VPN-бота: в Telegram перед заголовком анимированный значок (reffriend.ICONS,
   *  vpngroups.HEAD), здесь — он же картинкой. */
  function pictureIcon(grp, product, label) {
    const name = grp.startsWith('vpn_') && label === 'Купить и получить подарок' ? 'vpn-invite' :      // vpngroups.GIFT_BUTTON
      isFriend(grp) ? 'friend-' + (['inviter', 'came', 'fresh'].includes(product) ? product : 'regular')
      : grp === 'gpt_regular' ? 'gpt-' + (product || 'regular_photo')
      : grp.startsWith('vpn_') ? 'vpn-' + (VPN_LIKE[product] || product || VPN_LIKE[grp.slice(4)] || grp.slice(4)) : '';      // vpngroups.HEAD
    if (!name) return null;
    const img = el('img', 'wb-head-emoji');
    img.src = 'icons/' + name + '.webp';
    img.alt = '';
    img.width = 34;
    img.height = 34;
    img.loading = 'lazy';
    return img;
  }

  /** Одна строка сообщения: **так** — жирным, подстановки — плашками ({имя} — имя из профиля). */
  function line(source, cls, grp) {
    const text = el('p', cls);
    for (const seg of source.split(/(\*\*.+?\*\*)/).filter(Boolean)) {
      const bold = /^\*\*.+\*\*$/.test(seg);
      const host = bold ? el('b') : text;
      for (const piece of parts(bold ? seg.slice(2, -2) : seg, grp)) {
        if (piece.text) { host.append(piece.text); continue; }
        const slot = el('span', 'wb-slot', piece.label);
        slot.title = 'Бот подставит каждому своё';
        host.append(slot);
      }
      if (bold) text.append(host);
    }
    return text;
  }

  /** Сообщение как Rich Message в Telegram: первая строка — заголовок-приветствие (если строк больше одной),
   *  дальше абзацы, кнопка — внутри того же пузыря, как в меню бота: нажатие сразу открывает раздел
   *  (Premium, звёзды или меню). ⭐ 👑 🎁 🔄 в Telegram придут анимированными эмодзи бота. */
  function message(group) {
    const bubble = el('div', 'wb-msg');
    bubble.title = '⭐ 👑 🎁 🔄 в Telegram — анимированные эмодзи бота';
    const lines = String(group.text).split('\n').map((s) => s.trim()).filter(Boolean);
    const grp = String(group.key || group.grp || '');
    const head = headIcon(grp, group.product);   // значок в начале заголовка
    if (head && lines.length) {               // звезда уже в заголовке — из текста её убираем, как при отправке
      if ((grp === 'rhythm' || grp === 'second') && !PRODUCT_HEAD[group.product]) {
        for (let i = 0; i < lines.length; i += 1) lines[i] = lines[i].replace(/[ \t]*⭐\uFE0F?/g, '');
      }
      lines[0] = head + ' ' + lines[0];
    }
    lines.forEach((source, i) => bubble.append(line(source, i === 0 && lines.length > 1 ? 'wb-msg-head' : 'wb-msg-text', grp)));
    const logo = pictureIcon(grp, group.product, group.button) || serviceLogo(grp, group.product);
    if (logo && bubble.firstChild) bubble.firstChild.prepend(logo);
    if (grp === 'cart' && group.product === 'stars_regular') {   // сначала — подписка на канал скидки
      const sub = el('span', 'wb-msg-btn', 'Подписаться на канал');
      sub.title = 'Ссылка на канал «Звёзды • Buddy»: подписчикам звёзды дешевле';
      bubble.append(sub);
    }
    const btn = el('span', 'wb-msg-btn', group.button);
    btn.title = isFriend(grp) || grp === 'vpn_invite' || group.product === 'lost_friend' ? 'Кнопка открывает выбор друга: сообщение со ссылкой уже готово'
      : grp === 'gpt_regular' ? 'Кнопка сразу открывает в GPT-боте тариф Plus'
      : grp.startsWith('gpt_') ? 'Кнопка открывает GPT-бота (он получит /start и покажет своё меню)'
      : grp === 'vpn_free' || group.product === 'silent' ? 'Кнопка открывает VPN-бота: он спросит, есть ли приложение, и включит 3 дня'
      : grp.startsWith('vpn_') ? 'Кнопка открывает VPN-бота: ' + (group.product === 'noapp' ? 'как установить приложение'
        : grp === 'vpn_help' ? 'сразу его ключ' : grp === 'vpn_join' || grp === 'vpn_week' ? 'он покажет, как подключиться' : 'выбор срока и оплату')
      : 'Кнопка как в меню бота: сразу открывает раздел';
    bubble.append(btn);
    return bubble;
  }

  /** Письма про друзей: успех — приведённый друг, а не покупка (как считает сервер), и доли маленькие — с десятыми. */
  function friendsLine(res) {
    const part = (n, all) => (all > 0 ? pct(n / all * 100) : '—');
    return 'Писали ' + people(res.send) + ', привели друга ' + part(res.bought, res.send)
      + (res.control ? '; кому не писали — ' + part(res.control_bought, res.control) : '');
  }

  /** VPN: кто кого привёл, не видно, — сколько друзей приходит в день до писем и с ними. */
  function perDayLine(f) {
    const n = (x) => new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1 }).format(x);
    if (f.before == null) return 'Сколько друзей приходит по приглашениям, пока не знаем';
    if (f.now == null) return 'Друзей по приглашениям сейчас: ' + n(f.before) + ' в день. После первых писем сравним с этим';
    return 'Друзей по приглашениям в день: ' + n(f.now) + ' с письмом, ' + n(f.before) + ' до него';
  }

  /** VPN, письма тем, кто не подключился: подключились ли после письма — видно через пару дней, раньше оплат. */
  function joinedLine(j) {
    const part = (n, all) => (all > 0 ? pct(n / all * 100) + ' (' + int(n) + ' из ' + int(all) + ')' : '—');
    return 'Подключились к VPN после письма: ' + part(j.send_joined, j.send)
      + (j.control ? '; кому не писали: ' + part(j.control_joined, j.control) : '');
  }

  function groupResult(group, sending) {
    const box = el('div', 'wb-result');
    if (group.joined) box.append(el('p', 'wb-line', joinedLine(group.joined)));
    if (group.friends) {
      box.append(el('p', 'wb-line', perDayLine(group.friends)));
      return box;
    }
    if (group.arrived != null) {                  // боты Steam и Gram: кто кого позвал, не видно, но метка у друзей общая
      box.append(el('p', 'wb-base', 'Друзей пришло по ссылке: '), el('p', 'wb-base-num', int(group.arrived)));
      return box;
    }
    const v = verdict(group.result);
    if (v && /^ref_/.test(group.key)) {
      box.append(el('p', 'wb-line', friendsLine(group.result)));
      if (v.known && group.result.few) box.append(el('p', 'wb-few', 'Мало людей без письма — цифра пока неточная'));
    } else if (v) {
      box.append(bar(v.bar), numbers(v, group.result, false), el('p', 'wb-line', v.line));
      if (v.known && group.result.few) box.append(el('p', 'wb-few', 'Мало людей без сообщения — цифра пока неточная'));
      if (v.known && !v.helped) box.append(el('p', 'wb-few', 'Пока не видно пользы: без сообщения покупают не реже'));
    } else if (group.baseline) {
      const b = group.baseline;
      box.append(el('p', 'wb-base', 'Без сообщения за неделю купили сами: '),
        el('p', 'wb-base-num', share(b.bought, b.n) + ' · ' + int(b.bought) + ' из ' + int(b.n)));
    } else {
      box.append(el('p', 'wb-line', sending ? 'Итог появится через неделю после первой отправки'
        : 'Итог появится через неделю после выбора'));
    }
    if (group.waiting) box.append(el('p', 'wb-line', 'Ждём неделю: ' + people(group.waiting)));
    return box;
  }

  /** Проверка «когда просить»: строка половины — сколько людей, кто привёл друга и кто купил у нас снова. */
  function testLine(a) {
    if (!a.n) return a.all ? 'в проверке ' + people(a.all) : 'пока никого';
    return 'привели друга ' + pct(a.rate) + ' из ' + int(a.n) + ' · купили снова ' + pct(a.again_rate);
  }

  /** Вывод проверки одной фразой: пока рано — когда ждать, потом — кто лучше. */
  function testVerdict(t) {
    if (t.state === 'soon') return 'Начнём ' + dayLabel(t.start);
    if (t.state === 'waiting') return 'Первые цифры появятся ' + dayLabel(t.first_results);
    if (t.state === 'early') return 'Рано судить: нужно хотя бы по ' + int(t.min) + ' человек в каждой половине';
    const best = t.arms.find((a) => a.arm === t.leader);
    return best ? 'Лучше всего работает: ' + best.title : 'Разницы пока не видно';
  }

  function testBlock(t) {
    const box = el('div', 'wb-lab'), list = el('dl', 'wb-arms');
    t.arms.forEach((a) => {
      const row = el('div');
      row.append(el('dt', null, a.title.charAt(0).toUpperCase() + a.title.slice(1)),
        el('dd', 'wb-arm-share', Math.round(a.share * 100) + '% людей'), el('dd', 'wb-arm-line', testLine(a)));
      list.append(row);
    });
    box.append(el('h4', null, 'Проверка: когда просить'), list, el('p', 'wb-line', testVerdict(t)));
    return box;
  }

  // Проекты: у каждого бота свой блок с группами — по порядку, с подписью и значком плитки (logos.js)
  const PROJECTS = [
    { bot: 'stars', title: 'Бот звёзд', logo: 'stars' },
    { bot: 'steam', title: 'Steam-бот', logo: 'steam' },
    { bot: 'gram', title: 'Gram-бот', logo: 'gram' },
    { bot: 'gpt', title: 'GPT-бот', logo: null },
    { bot: 'vpn', title: 'VPN-бот', logo: null },
  ];
  const TITLE_PREFIX = /^(Steam-бот|Gram-бот|GPT|VPN):\s*/;

  /** Группы по проектам: [{bot, title, logo, groups}] в порядке PROJECTS, незнакомые боты — в конце
   *  (подпись — из titles). Группа без bot — бота звёзд. */
  function projectsOf(groups, titles) {
    const byBot = new Map();
    groups.forEach((g) => {
      const bot = g.bot || 'stars';
      byBot.set(bot, [...(byBot.get(bot) || []), g]);
    });
    const known = PROJECTS.map((p) => p.bot);
    const extra = [...byBot.keys()].filter((bot) => !known.includes(bot))
      .map((bot) => ({ bot, title: (titles || {})[bot] || bot, logo: null }));
    return [...PROJECTS, ...extra].filter((p) => byBot.has(p.bot)).map((p) => ({ ...p, groups: byBot.get(p.bot) }));
  }

  /** Название группы в блоке своего проекта — без приставки бота: «GPT: упёрся в лимит» → «Упёрся в лимит». */
  function shortTitle(title) {
    const rest = String(title).replace(TITLE_PREFIX, '');
    return rest.charAt(0).toUpperCase() + rest.slice(1);
  }

  function projectIcon(p) {
    const tile = el('span', 'feed-ico wb-project-ico');
    tile.setAttribute('aria-hidden', 'true');
    const Logos = window.BuddyLogos;
    if (p.logo && Logos) {
      tile.setAttribute('data-logo', p.logo);
      tile.append(Logos.svg(p.logo));
    } else {
      tile.setAttribute('data-logo', 'ai');
      tile.append(el('b', 'wb-project-glyph', { gpt: 'AI', vpn: 'VPN' }[p.bot] || String(p.title).charAt(0)));
    }
    return tile;
  }

  /** Пишет ли бот проекта: токен введён, рассылка включена, нет сбоя (lab.sending с сервера). */
  function projectState(p, sending) {
    if (!sending) return null;
    const failed = ((sending.bot_state || {})[p.bot] || {}).state === 'error';
    const [cls, text] = !(sending.bots || []).includes(p.bot) ? ['pending', 'нет токена, не пишет']
      : failed ? ['bad', 'сбой отправки'] : sending.on ? ['active', 'пишет'] : ['pending', 'рассылка выключена'];
    return el('span', 'wb-chip ' + cls, text);
  }

  function projectSummary(p, data) {
    const picked = p.groups.reduce((n, g) => n + g.last.send + g.last.control, 0);
    const bits = [int(p.groups.length) + ' ' + plural(p.groups.length, 'группа', 'группы', 'групп')];
    if (data.last_day) bits.push('выбрано ' + dayLabel(data.last_day) + ': ' + people(picked));
    if (p.groups.some((g) => g.ready != null)) {
      bits.push('сейчас подходят: ' + people(p.groups.reduce((n, g) => n + (g.ready || 0), 0)));
    }
    return el('p', 'wb-project-sum', bits.join(' · '));
  }

  function projectSection(p, data, lab) {
    const sec = el('section', 'wb-project');
    sec.id = 'wb-p-' + p.bot;
    const head = el('header', 'wb-project-head');
    const title = el('div', 'wb-project-title');
    const h = el('h3', null, p.title);
    h.id = sec.id + '-t';
    sec.setAttribute('aria-labelledby', h.id);
    const state = projectState(p, lab && lab.sending);
    title.append(h, ...(state ? [state] : []));
    const name = el('div', 'wb-project-name');
    name.append(title, projectSummary(p, data));
    head.append(projectIcon(p), name);
    const grid = el('div', 'wb-groups');
    grid.append(...p.groups.map((g) => groupCard(g, data.sending, data.last_day, data.pick_hour, lab)),
      ...(p.bot === 'gpt' ? [botMailCard(data.gpt_bot)].filter(Boolean) : []));
    sec.append(head, grid);
    return sec;
  }

  /** Быстрый переход к проекту: на телефоне блок GPT далеко внизу. */
  function jumpNav(projects) {
    const nav = el('nav', 'wb-jump');
    nav.setAttribute('aria-label', 'Проекты');
    const still = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    projects.forEach((p) => {
      const btn = el('button', 'wb-jump-btn');
      btn.type = 'button';
      btn.append(projectIcon(p), el('span', null, p.title), el('span', 'wb-jump-n', int(p.groups.length)));
      btn.addEventListener('click', () => {
        const target = document.getElementById('wb-p-' + p.bot);
        if (target) target.scrollIntoView({ behavior: still ? 'auto' : 'smooth', block: 'start' });
      });
      nav.append(btn);
    });
    return nav;
  }

  function groupCard(group, sending, lastDay, pickHour, labData) {
    const card = el('article', 'wb-group');
    const head = el('div', 'wb-group-head');
    head.append(el('h4', null, shortTitle(group.title)));
    const picked = group.last.send + group.last.control;
    const today = el('p', 'wb-today');
    if (lastDay) {
      today.append('Выбрано ' + dayLabel(lastDay) + ': ', el('b', null, int(picked)),
        ' ' + plural(picked, 'человек', 'человека', 'человек')
        + (group.last.control ? ', из них ' + int(group.last.control) + ' без сообщения' : ''));
    } else {
      today.textContent = 'Первый выбор — в ' + pickHour + ':00';
    }
    head.append(today);
    if (group.ready != null) {                    // GPT: сколько людей подходит сейчас — видно и до включения рассылки
      head.append(el('p', 'wb-today', 'Сейчас подходят: ' + int(group.ready) + ' ' + plural(group.ready, 'человек', 'человека', 'человек')));
    }
    if (group.own_mail) head.append(el('p', 'wb-few', 'Этим людям сейчас пишет сам VPN-бот. Наши письма им не уходят, чтобы не было двух подряд'));
    // Варианты текста и сроки (умные рассылки, campaign.js); у старого сервера их нет — один текст группы.
    const lab = window.BuddyCampaign && window.BuddyCampaign.groupBlock(group.key, labData, message);
    card.append(head, el('p', 'wb-who', group.who), lab || message(group), ...(group.test ? [testBlock(group.test)] : []),
      groupResult(group, sending));
    return card;
  }

  function totalBlock(data) {
    const box = el('div', 'wb-total');
    const v = verdict(data.total);
    if (v) {
      box.append(el('h3', null, 'Итог за ' + data.result_days + ' дней'), bar(v.bar), numbers(v, data.total, true),
        el('p', 'wb-line', v.line + '. Считаем покупки за ' + data.window_days + ' дней после выбора.'));
      return box;
    }
    const base = data.groups.reduce((acc, g) => (g.baseline ? [acc[0] + g.baseline.n, acc[1] + g.baseline.bought] : acc), [0, 0]);
    if (base[0]) {
      box.append(el('h3', null, 'Сами возвращаются за неделю'),
        el('p', 'wb-total-num', share(base[1], base[0])),
        el('p', 'wb-line', int(base[1]) + ' из ' + int(base[0]) + ' выбранных купили без всякого сообщения. С этим сравним рассылку.'));
      return box;
    }
    const waiting = data.groups.reduce((acc, g) => acc + g.waiting, 0);
    box.append(el('h3', null, 'Первые итоги — через неделю'),
      el('p', 'wb-line', waiting ? 'Выбрано ' + people(waiting) + ': смотрим, кто из них купит за ' + data.window_days + ' дней.'
        : 'Система выбирает людей каждый день в ' + data.pick_hour + ':00.'));
    return box;
  }

  // Что GPT-бот рассылает сам (его письма) и его своя система возврата — с входа GPT (gptjourney.bot_mail)
  const LETTERS = { 'd1-all': '1-й день', 'd4-photo': '4-й день, фото', 'd10-alive': '10-й день',
    't-3days': 'за 3 дня до конца тарифа', 't-last': 'последний день тарифа' };

  function botMailCard(b) {
    if (!b || (!(b.letters || []).length && !b.retention)) return null;
    const card = el('article', 'wb-group wb-botmail');
    const head = el('div', 'wb-group-head');
    head.append(el('h4', null, 'Что GPT-бот пишет сам'),
      el('p', 'wb-today', 'За ' + b.days + ' дней. Кому бот сам писал на этой неделе, наше сообщение не уходит.'));
    card.append(head);
    if ((b.letters || []).length) {
      const table = el('table', 'wb-botmail-table');
      const tr = (cells, tag) => { const row = el('tr'); cells.forEach((c, i) => row.append(el(tag, i ? null : 'l', c))); return row; };
      const thead = el('thead');
      thead.append(tr(['Письмо', 'Отправил', 'Нажали', 'Запрос за сутки', 'Купили за сутки'], 'th'));
      const body = el('tbody');
      b.letters.forEach((l) => body.append(tr([(LETTERS[l.letter] || l.letter) + ' · ' + l.letter + (l.free ? ' · дарит бесплатное' : ''),
        int(l.sent), int(l.pressed) + ' · ' + share(l.pressed, l.sent), int(l.succeeded) + ' · ' + share(l.succeeded, l.mature),
        int(l.purchased)], 'td')));
      table.append(thead, body);
      const wrap = el('div', 'table-wrap');
      wrap.append(table);
      card.append(wrap);
    }
    const r = b.retention;
    if (r) {
      card.append(el('h5', null, 'Своя система возврата у бота'),
        el('p', 'wb-who', (r.mode === 'shadow' ? 'В тени: считает, кому написала бы, но не пишет.' : 'Режим: ' + r.mode + '.')
          + (r.share != null ? ' Доля, кому пишет: ' + Math.round(r.share * 100) + '%.' : '')
          + (r.eligible != null ? ' Подходят ' + dayLabel(r.day) + ': ' + people(r.eligible) + '.' : '')));
      const list = el('ul', 'wb-botmail-list');
      (r.segments || []).forEach((s) => {
        const item = el('li');
        item.append(el('b', null, s.segment + ' · ' + s.variant + ' · ' + people(s.people)), document.createTextNode(': '),
          el('span', null, s.example || '—'));
        list.append(item);
      });
      card.append(list);
    }
    return card;
  }

  // ---------- раздел на странице ----------
  let ui = null, shown = '';

  /** @param {{card: HTMLElement, asOf: HTMLElement, note: HTMLElement, total: HTMLElement, groups: HTMLElement,
   *           send: ?HTMLElement, progress: ?HTMLElement, journal: ?HTMLElement}} nodes */
  function mount(nodes) { ui = nodes; }

  /** Ответ api/winback. Ошибку (данные ещё грузятся) не показываем — раздел останется как был. */
  function show(data) {
    if (!ui || !data || !Array.isArray(data.groups)) return;
    const key = JSON.stringify([data.groups, data.total, data.sending, data.last_day, data.lab, data.gpt_bot]);
    if (key === shown) return;                                 // те же цифры — ничего не перерисовываем
    ui.asOf.textContent = 'Выбор каждый день в ' + data.pick_hour + ':00'
      + (data.last_day ? ' · последний ' + dayLabel(data.last_day) : '');
    const C = window.BuddyCampaign, lab = data.lab;
    ui.note.hidden = !!lab || data.sending;
    ui.note.textContent = 'Бот пока не отправляет эти сообщения. До тех пор система каждый день выбирает людей '
      + 'и смотрит, сколько из них вернутся сами.';
    const once = lab && window.BuddyOneoff ? window.BuddyOneoff.card(lab.oneoff, message) : null;   // разовое письмо всем
    const holiday = lab && window.BuddyNewYear ? window.BuddyNewYear.card(lab.newyear) : null;      // новогоднее письмо GPT-бота
    const draw = lab && window.BuddyRaffle ? window.BuddyRaffle.card(lab.raffle, message) : null;   // за час до розыгрыша NFT
    if (ui.oneoff) ui.oneoff.replaceChildren(...[holiday, draw, once].filter(Boolean));
    if (ui.send) ui.send.replaceChildren(...(lab && C ? [C.panel(lab)] : []));
    if (ui.progress) ui.progress.replaceChildren(...(lab && C ? [C.progressBlock(lab)] : []));
    ui.total.replaceChildren(totalBlock(data));
    const projects = projectsOf(data.groups, lab && lab.sending && lab.sending.titles);
    const orphanMail = projects.some((p) => p.bot === 'gpt') ? [] : [botMailCard(data.gpt_bot)].filter(Boolean);
    ui.groups.replaceChildren(...(projects.length > 1 ? [jumpNav(projects)] : []),
      ...projects.map((p) => projectSection(p, data, lab)), ...orphanMail);
    if (ui.journal) ui.journal.replaceChildren(...(lab && C ? [C.journalBlock(lab)] : []));
    shown = key;                                               // только после удачной отрисовки
  }

  window.BuddyWinback = { mount, show, parts, verdict, dayLabel, message, projectsOf, shortTitle, testLine, testVerdict, friendsLine, perDayLine, joinedLine };
})();
