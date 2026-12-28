/* Письмо за час до розыгрыша NFT (вкладка «Возвраты», dashboard/raffle.py): как выглядит и сколько людей докупило
   звёзды до розыгрыша — с письмом и без него. */
(() => {
  'use strict';

  const NF = new Intl.NumberFormat('ru-RU');
  const int = (n) => NF.format(Math.round(n || 0));
  const share = (side) => (side.people > 0
    ? new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1 }).format(side.bought / side.people * 100) + '%' : '—');
  const MONTHS = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'];
  const day = (iso) => Number(iso.slice(8, 10)) + ' ' + MONTHS[Number(iso.slice(5, 7)) - 1];
  const STATE = { on: ['active', 'идёт'], paused: ['pending', 'на паузе'], over: ['off', 'закончилось'] };

  /** Итог одного дня словами. */
  function dayLine(d) {
    if (d.error) return day(d.day) + ': не отправляли, ' + d.error;
    if (!d.letter.people && !d.control.people) return day(d.day) + ': ещё не отправляли';
    const late = d.letter.sent < d.letter.people ? ' (ушло ' + int(d.letter.sent) + ')' : '';
    return day(d.day) + ': с письмом купили ' + int(d.letter.bought) + ' из ' + int(d.letter.people) + late
      + ', без письма ' + int(d.control.bought) + ' из ' + int(d.control.people);
  }

  /** Что происходит сейчас. */
  function liveLine(o) {
    const live = o.live || {};
    if (live.state === 'error' && live.error) return { bad: true, text: 'Сбой: ' + live.error };
    if (o.state === 'paused') return { text: 'Письмо на паузе, людям не уходит' };
    if (o.state !== 'on') return null;
    if (live.state === 'sending') return { text: 'Сейчас отправляется' };
    return { text: 'Уходит каждый день в ' + o.hour + ':00, по ' + day(o.last) + ' включительно' };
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
    if (o.state === 'paused') box.append(button('primary', 'Продолжить', () => C.act('raffle', { action: 'start' }, 'Продолжаем')));
    if (o.state === 'on') box.append(button('', 'Пауза', () => C.act('raffle', { action: 'pause' }, 'На паузе')));
    if (o.state !== 'over') {
      box.append(button('ghost', 'Прислать мне', () => {
        const id = C.myId();
        if (id) C.act('test', { chat_id: id, raffle: true }, 'Отправил пример вам в Telegram');
      }));
    }
    return box;
  }

  function sideBlock(cls, side, label) {
    const box = el('div', cls);
    box.append(el('p', 'wb-once-num', share(side)), el('p', 'wb-line', label + ': купили ' + int(side.bought) + ' из ' + int(side.people)));
    return box;
  }

  /** Карточка письма; message — как рисовать пузырь сообщения (из winback.js). Нет письма — null. */
  function card(o, message) {
    if (!o) return null;
    const [cls, label] = STATE[o.state] || STATE.on;
    const box = el('section', 'wb-once ' + cls), meta = el('div', 'wb-var-meta');
    meta.append(el('span', 'wb-chip ' + cls, label), el('span', null, 'Половине подходящих, для сравнения'));
    box.append(meta, el('h3', null, o.title));
    const bubble = message({ text: '🎟 Привет, {имя}!\n' + o.texts[2], button: o.button, grp: 'raffle' });
    const today = [...o.days].reverse().find((d) => d.url);
    const chip = el(today ? 'a' : 'span', 'wb-msg-chip', '🎁 ' + o.capsule);
    if (today) Object.assign(chip, { href: today.url, target: '_blank', rel: 'noopener' });
    bubble.insertBefore(chip, bubble.lastChild);
    const side = el('div', 'wb-once-side'), both = el('div', 'wb-draw');
    both.append(sideBlock('', o.total.letter, 'С письмом'), sideBlock('off', o.total.control, 'Без письма'));
    side.append(both, el('p', 'wb-line', 'Считаем тех, кто купил звёзды до розыгрыша в 20:00'));
    if (o.days.length) {
      const list = el('ul', 'wb-once-waves');
      for (const d of [...o.days].reverse()) list.append(el('li', null, dayLine(d)));
      side.append(list);
    }
    const live = liveLine(o);
    if (live) side.append(el('p', live.bad ? 'wb-few' : 'wb-line', live.text));
    side.append(actions(o));
    const body = el('div', 'wb-once-body');
    body.append(bubble, side);
    box.append(body);
    return box;
  }

  window.BuddyRaffle = { card, dayLine, liveLine, share };
})();
