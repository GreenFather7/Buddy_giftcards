/* Новогоднее письмо GPT-бота (вкладка «Возвраты», dashboard/newyear.py): как выглядит, скольким и когда уйдёт, «Одобрить»,
   пауза, ход отправки и сравнение половин. Отправка, шкала и подписи — общие с разовым письмом (oneoff.js). */
(() => {
  'use strict';

  const { el, button, int, pct, people, plural, STATE } = window.BuddyOneoff.kit;
  const { howLong, progressLine } = window.BuddyOneoff;

  /** Что происходит сейчас или когда начнём. */
  function liveLine(o) {
    const live = o.live || {};
    if (live.state === 'error' && live.error) return { bad: true, text: 'Сбой: ' + live.error };
    if (o.state === 'pending') return { text: 'Без вашего «Одобрить» письмо не уйдёт никому' };
    if (o.state !== 'on') return null;
    if (live.state === 'hours' && !o.main.sent) return { text: 'Одобрено. Начнём 31 декабря в ' + o.waves[0].at };
    if (live.state === 'soon') return { text: 'Вторая половина начнёт получать письмо в ' + o.waves[1].at };
    if (live.state === 'held') return { text: 'Остались ' + people(o.left) + ': им за сутки писал другой наш бот, ждём, пока сутки пройдут' };
    if (live.state === 'sending') return { text: 'Отправляем. Одна половина уходит за ' + howLong(o.waves[0].total, o.rate).replace('около ', '') };
    return null;
  }

  function boughtLine(b) {
    if (!b) return '';
    return 'После письма GPT-боту заплатили ' + people(b.people) + (b.people ? ' на ' + int(b.rub) + ' ₽' : '')
      + '. Обычно платят около ' + new Intl.NumberFormat('ru-RU').format(b.usual_day) + ' в день';
  }

  /** С письмом и без него, пока вторая половина ждала. */
  function effectLines(e) {
    if (!e) return [];
    const [a, b] = e.halves;
    return ['С ' + e.from + ' до ' + e.to + ' что-то сделали в боте: с письмом ' + pct(a.did, a.total) + ', без письма ' + pct(b.did, b.total),
      'Заплатили: с письмом ' + int(a.paid) + ', без письма ' + int(b.paid)];
  }

  function bubble(o) {
    const box = el('div', 'wb-msg'), picture = el('img', 'wb-once-clip');
    picture.src = 'icons/newyear-gpt.webp';
    picture.alt = 'Анимация: видео от Деда Мороза, ожившее фото и смешное поздравление';
    picture.width = 720;
    picture.height = 540;
    picture.loading = 'lazy';
    const btn = el('span', 'wb-msg-btn', o.button);
    btn.title = 'Кнопка сразу открывает в GPT-боте раздел «Поздравление»';
    box.append(picture, el('p', 'wb-msg-head', '🎄 ' + o.head), el('p', 'wb-msg-text', o.thanks), el('p', 'wb-msg-text', o.text), btn);
    return box;
  }

  function actions(o) {
    const C = window.BuddyCampaign, box = el('div', 'wb-var-acts');
    const decide = (action, done) => C.act('newyear', { action }, done);
    if (o.state === 'pending') {
      box.append(button('primary', 'Одобрить', () => {
        if (window.confirm('Отправить новогоднее письмо GPT-бота? Получат ' + people(o.main.total) + ', по одному разу.')) decide('start', 'Одобрено');
      }));
    }
    if (o.state === 'paused') box.append(button('primary', 'Продолжить', () => decide('start', 'Продолжаем')));
    if (o.state === 'on') box.append(button('', 'Пауза', () => decide('pause', 'На паузе')));
    if (o.state !== 'over') {
      box.append(button('ghost', 'Прислать мне', () => {
        const id = C.myId();
        if (id) C.act('test', { chat_id: id, newyear: true }, 'Отправил пример вам в Telegram');
      }));
    }
    return box;
  }

  /** Карточка письма; нет письма — null. */
  function card(o) {
    if (!o) return null;
    const [cls, label] = STATE[o.state] || STATE.pending;
    const box = el('section', 'wb-once ' + cls), meta = el('div', 'wb-var-meta');
    meta.append(el('span', 'wb-chip ' + cls, label), el('span', null, 'GPT-бот, письмо на 31 декабря'));
    const side = el('div', 'wb-once-side'), total = o.main.total;
    side.append(el('p', 'wb-once-num', int(total)), el('p', 'wb-line', plural(total, 'человек получит', 'человека получат', 'человек получат') + ' письмо'));
    if (o.started) {
      const track = el('div', 'wb-once-bar'), fill = el('i');
      fill.style.width = (total ? o.main.sent / total * 100 : 0).toFixed(2) + '%';
      track.setAttribute('aria-hidden', 'true');
      track.append(fill);
      side.append(track);
    }
    const list = el('ul', 'wb-once-waves');
    for (const w of o.waves) list.append(el('li', null, int(w.total) + ' с ' + w.at));
    side.append(list);
    for (const line of [progressLine(o), ...effectLines(o.effect), boughtLine(o.bought)].filter(Boolean)) side.append(el('p', 'wb-line', line));
    const live = liveLine(o);
    if (live) side.append(el('p', live.bad ? 'wb-few' : 'wb-line', live.text));
    side.append(actions(o));
    const body = el('div', 'wb-once-body');
    body.append(bubble(o), side);
    box.append(meta, el('h3', null, o.title), body);
    return box;
  }

  window.BuddyNewYear = { card, liveLine, boughtLine, effectLines };
})();
