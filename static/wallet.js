/* Баланс USDT (TON) — тихая строка в углу главного экрана: значок и остаток каждого кошелька, мало — красным.
   Нажатие раскрывает, где какой кошелёк, сколько всего и когда обновлено. Данные — поле wallet в api/live. */
(() => {
  'use strict';

  const LOW_USDT = 300;                     // меньше — пора пополнять, сумма красная
  const STALE_SECONDS = 3600;               // дольше часа без обновления — цифра бледнее
  const money = new Intl.NumberFormat('ru-RU', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

  function ago(seconds) {
    if (seconds < 60) return 'только что';
    if (seconds < 3600) return Math.floor(seconds / 60) + ' мин назад';
    return Math.floor(seconds / 3600) + ' ч назад';
  }

  function cell(tag, text, className) {
    const node = document.createElement(tag);
    node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  const lowClass = (usdt) => (usdt < LOW_USDT ? 'low' : '');

  /** Один кошелёк в строке: значок и остаток. */
  function sum(row) {
    const node = cell('span', '', ('wallet-one ' + lowClass(row.usdt)).trim());
    const icon = document.createElement('img');
    icon.src = 'icons/usdt-ton.svg';
    icon.alt = 'USDT TON';
    icon.width = icon.height = 16;
    if (row.usdt < LOW_USDT) node.title = 'Меньше ' + LOW_USDT + ' USDT';
    node.append(icon, cell('span', money.format(row.usdt)));
    return node;
  }

  /** @param {HTMLElement} box — <details class="wallet"> @param {?{usdt: number, age: number, rows: Array}} data */
  function render(box, data) {
    box.hidden = !data;
    if (!data) return;
    box.className = data.age > STALE_SECONDS ? 'wallet stale' : 'wallet';
    box.querySelector('.wallet-sums').replaceChildren(...data.rows.map(sum));
    box.querySelector('.wallet-rows').replaceChildren(
      ...data.rows.flatMap((row) => [cell('dt', row.name), cell('dd', money.format(row.usdt), lowClass(row.usdt))]),
      cell('dt', 'всего'), cell('dd', money.format(data.usdt)));
    box.querySelector('.wallet-note').textContent = 'USDT в сети TON · обновлено ' + ago(data.age);
  }

  window.BuddyWallet = { render };
})();
