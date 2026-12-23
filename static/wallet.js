/* Баланс USDT (TON) — тихая строка в углу главного экрана: значок и сумма.
   Нажатие раскрывает остаток по каждому кошельку и когда он обновлён. Данные — поле wallet в api/live. */
(() => {
  'use strict';

  const STALE_SECONDS = 3600;               // дольше часа без обновления — цифра бледнее
  const money = new Intl.NumberFormat('ru-RU', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

  function ago(seconds) {
    if (seconds < 60) return 'только что';
    if (seconds < 3600) return Math.floor(seconds / 60) + ' мин назад';
    return Math.floor(seconds / 3600) + ' ч назад';
  }

  function cell(tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  }

  /** @param {HTMLElement} box — <details class="wallet"> @param {?{usdt: number, age: number, rows: Array}} data */
  function render(box, data) {
    box.hidden = !data;
    if (!data) return;
    box.className = data.age > STALE_SECONDS ? 'wallet stale' : 'wallet';
    box.querySelector('.wallet-sum').textContent = money.format(data.usdt);
    box.querySelector('.wallet-rows').replaceChildren(
      ...data.rows.flatMap((row) => [cell('dt', row.name), cell('dd', money.format(row.usdt))]));
    box.querySelector('.wallet-note').textContent = 'USDT в сети TON · обновлено ' + ago(data.age);
  }

  window.BuddyWallet = { render };
})();
