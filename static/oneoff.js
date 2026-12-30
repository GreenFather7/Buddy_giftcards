/* Разовое письмо всем (вкладка «Возвраты», dashboard/oneoff.py): как выглядит, скольким уйдёт, «Одобрить», пауза,
   ход отправки и сколько человек купили Premium после письма. Решения принимает только владелец. */
(() => {
  'use strict';

  const NF = new Intl.NumberFormat('ru-RU');
  const int = (n) => NF.format(Math.round(n || 0));
  const pct = (part, all) => (all > 0 ? new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1 }).format(part / all * 100) + '%' : '—');
  const STATE = { counting: ['pending', 'считаем людей'], pending: ['pending', 'ждёт «Одобрить»'], on: ['active', 'отправляется'],
    paused: ['pending', 'на паузе'], done: ['active', 'отправлено'], over: ['off', 'закончилось'] };

  function plural(n, one, few, many) {
    const t = Math.abs(n) % 100, u = t % 10;
    if (t > 10 && t < 20) return many;
    return u === 1 ? one : u >= 2 && u <= 4 ? few : many;
  }
  const people = (n) => int(n) + ' ' + plural(n, 'человек', 'человека', 'человек');

  /** Сколько ещё отправлять при скорости rate писем в секунду: «около 7 часов». */
  function howLong(left, rate) {
    const minutes = left / (rate || 1) / 60;
    if (minutes < 1) return 'меньше минуты';
    if (minutes < 60) return 'около ' + Math.round(minutes) + ' ' + plural(Math.round(minutes), 'минуты', 'минут', 'минут');
    const hours = Math.round(minutes / 60);
    return 'около ' + hours + ' ' + plural(hours, 'часа', 'часов', 'часов');
  }

  /** Ход отправки словами. */
  function progressLine(o) {
    const sent = o.main.sent + o.rest.sent, ok = o.main.ok + o.rest.ok, gone = o.main.gone + o.rest.gone;
    if (!sent) return o.state === 'on' ? 'Начинаем отправку' : '';
    return 'Отправлено ' + int(sent) + ', дошло ' + int(ok) + ' (' + pct(ok, ok + gone) + '), закрыли бота ' + int(gone);
  }

  /** Почему сейчас не уходит (ночь, сбой) — или когда закончим. */
  function liveLine(o) {
    const live = o.live || {};
    if (live.state === 'error' && live.error) return { bad: true, text: 'Сбой: ' + live.error };
    if (o.state !== 'on') return null;
    if (live.state === 'hours') return { text: 'Ночью не пишем, продолжим в 10:00. Осталось ' + int(o.left) };
    return { text: 'Осталось ' + int(o.left) + ', это ' + howLong(o.left, o.rate) + ' отправки (с 10:00 до 23:00)' };
  }

  function boughtLine(b) {
    if (!b) return '';
    return 'После письма Premium купили ' + people(b.people) + (b.people ? ' на ' + int(b.rub) + ' ₽, прибыль ' + int(b.profit) + ' ₽' : '')
      + '. Обычно покупают около ' + new Intl.NumberFormat('ru-RU').format(b.usual_day) + ' в день';
  }

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }
  function button(cls, text, onClick) {
    const b = el('button', 'btn small ' + cls, text);
    b.type = 'button';
    b.addEventListener('click', onClick);
    return b;
  }

  function actions(o) {
    const C = window.BuddyCampaign, box = el('div', 'wb-var-acts');
    const decide = (action, done) => C.act('oneoff', { action }, done);
    if (o.state === 'pending') {
      box.append(button('primary', 'Одобрить и отправить', () => {
        if (window.confirm('Отправить письмо? Получат ' + people(o.main.total) + ', по одному разу.')) decide('start', 'Одобрено, начинаем');
      }));
    }
    if (o.state === 'paused') box.append(button('primary', 'Продолжить', () => decide('start', 'Продолжаем')));
    if (o.state === 'on') box.append(button('', 'Пауза', () => decide('pause', 'На паузе')));
    if (o.started && !o.rest_on && o.state !== 'over' && o.rest.total) {
      box.append(button('', 'Отправить и остальным', () => {
        if (window.confirm('Отправить и тем, кто давно молчит? Это ещё ' + people(o.rest.total) + '.')) decide('rest', 'Добавили остальных');
      }));
    }
    if (o.state !== 'over') {
      box.append(button('ghost', 'Прислать мне', () => {
        const id = C.myId();
        if (id) C.act('test', { chat_id: id, oneoff: true }, 'Отправил пример вам в Telegram');
      }));
    }
    return box;
  }

  /** Карточка письма; message — как рисовать пузырь сообщения (из winback.js). Нет письма — null. */
  function card(o, message) {
    if (!o) return null;
    const [cls, label] = STATE[o.state] || STATE.pending;
    const box = el('section', 'wb-once ' + cls), meta = el('div', 'wb-var-meta');
    meta.append(el('span', 'wb-chip ' + cls, label), el('span', null, 'Разовое письмо всем'));
    box.append(meta, el('h3', null, o.title));
    const bubble = message({ text: o.text, button: o.button, grp: 'premium_gift' });
    const picture = el('img', 'wb-once-clip');
    picture.src = 'icons/oneoff-premium.webp';
    picture.alt = 'Анимация: цена Premium растёт в январе';
    picture.width = 720;
    picture.height = 540;
    picture.loading = 'lazy';
    bubble.prepend(picture);
    const side = el('div', 'wb-once-side'), total = o.main.total + (o.rest_on ? o.rest.total : 0);
    side.append(el('p', 'wb-once-num', int(total)), el('p', 'wb-line', plural(total, 'человек получит', 'человека получат', 'человек получат') + ' письмо'));
    if (o.started) {
      const track = el('div', 'wb-once-bar'), fill = el('i');
      fill.style.width = (total ? Math.min(100, (total - o.left) / total * 100) : 0).toFixed(2) + '%';
      track.setAttribute('aria-hidden', 'true');
      track.append(fill);
      side.append(track);
    }
    const list = el('ul', 'wb-once-waves');
    for (const w of o.waves) list.append(el('li', null, int(w.total) + ' ' + w.title));
    list.append(el('li', o.rest_on ? null : 'off', int(o.rest.total) + ' давно молчат' + (o.rest_on ? '' : ', им пока не пишем')));
    side.append(list);
    for (const line of [progressLine(o), boughtLine(o.bought)].filter(Boolean)) side.append(el('p', 'wb-line', line));
    const live = liveLine(o);
    if (live) side.append(el('p', live.bad ? 'wb-few' : 'wb-line', live.text));
    side.append(actions(o));
    const body = el('div', 'wb-once-body');
    body.append(bubble, side);
    box.append(body);
    return box;
  }

  // kit — тем же пользуется карточка новогоднего письма (newyear.js)
  window.BuddyOneoff = { card, howLong, progressLine, liveLine, boughtLine, kit: { el, button, int, pct, people, plural, STATE } };
})();
