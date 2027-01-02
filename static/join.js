/* Анкета «Хочу стать партнёром» внутри Telegram. Кто открыл, подтверждает подпись Telegram (initData): её
   проверяет сервер (dashboard/joinform.py), он же решает, приглашён ли человек. */
(function () {
  'use strict';

  const OFFLINE = 'Нет связи. Проверьте интернет и нажмите ещё раз';
  const OUTSIDE = 'Анкета открывается в Telegram, кнопкой из письма';

  const BUYERS = [10, 20, 30, 50, 75, 100, 150, 200, 300, 400, 500, 750, 1000];   // деления ползунка
  // Заработок с одного покупателя в месяц: в среднем он берёт 300 звёзд (октябрь–декабрь 2026: 279–351 на человека),
  // половина прибыли со 100 звёзд — около 14 ₽.
  const PER_BUYER = 42;

  const spaced = (number) => String(number).replace(/\B(?=(\d{3})+$)/g, '\u00a0');

  /** Деление ползунка → {count: «100 человек», money: «≈ 4 200 ₽»}. */
  function earnings(step) {
    const buyers = BUYERS[step];
    return { count: spaced(buyers) + ' человек', money: '≈\u00a0' + spaced(buyers * PER_BUYER) + '\u00a0₽' };
  }

  /** Чего не хватает в ответах: {поле: подсказка}. Сервер проверяет то же самое. */
  function problems(answers) {
    const out = {};
    if (answers.place.replace(/\s+/g, ' ').trim().length < 3) out.place = 'Напишите, где ваши люди';
    if (!answers.size) out.size = 'Выберите, сколько там людей';
    return out;
  }

  async function ask(body) {
    let response;
    try {
      response = await fetch('api/join', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    } catch (error) {
      return { error: OFFLINE };
    }
    const answer = await response.json().catch(() => ({}));
    return response.ok ? answer : { error: answer.error || 'Не получилось. Нажмите ещё раз', status: response.status };
  }

  function start(tg) {
    const $ = (id) => document.getElementById(id);
    const form = $('form');
    const init = (tg && tg.initData) || '';

    function show(id, text) {
      for (const part of ['form', 'done', 'closed']) $(part).hidden = part !== id;
      for (const part of document.querySelectorAll('.pitch')) part.hidden = id !== 'form';   // условия — только над вопросами
      if (text) $('closedText').textContent = text;
    }

    function buzz(kind) {
      if (tg && tg.HapticFeedback) tg.HapticFeedback.notificationOccurred(kind);
    }

    function hint(field, text) {
      $(field + 'Error').textContent = text || '';
      if (field === 'place') $('place').setAttribute('aria-invalid', String(Boolean(text)));
    }

    function theme() {
      if (tg && tg.colorScheme) document.documentElement.dataset.theme = tg.colorScheme;
    }

    function count() {
      const slider = $('buyers');
      const shown = earnings(Number(slider.value));
      if (shown.count === $('count').textContent) return;
      $('count').textContent = shown.count;
      $('money').textContent = shown.money;
      slider.setAttribute('aria-valuetext', shown.count + ', вам ' + shown.money + ' в месяц');
      slider.style.setProperty('--fill', (slider.value / slider.max) * 100 + '%');
      if (tg && tg.HapticFeedback) tg.HapticFeedback.selectionChanged();
    }

    async function send(event) {
      event.preventDefault();
      const data = new FormData(form);
      const answers = { place: data.get('place') || '', size: data.get('size') || '', how: data.get('how') || '' };
      const wrong = problems(answers);
      hint('place', wrong.place);
      hint('size', wrong.size);
      hint('form', '');
      if (wrong.place || wrong.size) {
        buzz('error');
        (wrong.place ? $('place') : form.querySelector('[name="size"]')).focus();
        return;
      }
      $('send').disabled = true;
      $('send').textContent = 'Отправляем…';
      const answer = await ask(Object.assign({ init: init, send: true }, answers));
      $('send').disabled = false;
      $('send').textContent = 'Отправить заявку';
      if (answer.error) {
        buzz('error');
        hint('form', answer.error);
        return;
      }
      buzz('success');
      show('done');
      window.scrollTo(0, 0);
      $('done').focus();
    }

    async function open() {
      if (!init) {
        show('closed', OUTSIDE);
        return;
      }
      const answer = await ask({ init: init });
      if (answer.error) show('closed', answer.error);
      else show(answer.sent ? 'done' : 'form');
    }

    theme();
    if (tg) {
      tg.ready();
      tg.expand();
      if (tg.isVersionAtLeast && tg.isVersionAtLeast('7.7')) tg.disableVerticalSwipes();   // палец ведёт ползунок — анкета не закрывается
      tg.onEvent('themeChanged', theme);
    }
    $('buyers').addEventListener('input', count);
    form.addEventListener('submit', send);
    form.addEventListener('input', (event) => {
      if (event.target.name === 'place') hint('place', '');
      if (event.target.name === 'size') hint('size', '');
    });
    $('again').addEventListener('click', () => show('form'));
    $('close').addEventListener('click', () => { if (tg) tg.close(); });
    open();
  }

  window.BuddyJoin = { problems: problems, earnings: earnings, steps: BUYERS.length };
  if (document.getElementById && document.getElementById('form')) start(window.Telegram && window.Telegram.WebApp);
})();
