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

  // Живой экран обновляется каждые 10 секунд. Узлы создаём один раз и дальше меняем только то, что изменилось:
  // пересозданный значок Safari скачивает заново, и пока он грузится, на его месте пусто.
  function put(node, name, value) {
    if (node[name] !== value) node[name] = value;
  }

  /** Один кошелёк в строке: значок и место под остаток. */
  function makeSum() {
    const node = document.createElement('span'), icon = document.createElement('img');
    icon.src = 'icons/usdt-ton.svg';
    icon.alt = 'USDT TON';
    icon.width = icon.height = 16;
    node.append(icon, document.createElement('span'));
    return node;
  }

  function showSums(holder, rows) {
    if (holder.children.length !== rows.length) holder.replaceChildren(...rows.map(makeSum));
    rows.forEach((row, i) => {
      const node = holder.children[i], low = row.usdt < LOW_USDT;
      put(node, 'className', low ? 'wallet-one low' : 'wallet-one');
      put(node, 'title', low ? 'Меньше ' + LOW_USDT + ' USDT' : '');
      put(node.children[1], 'textContent', money.format(row.usdt));
    });
  }

  function showRows(holder, data) {
    const lines = [...data.rows.map((row) => [row.name, row.usdt, row.usdt < LOW_USDT]), ['всего', data.usdt, false]];
    if (holder.children.length !== lines.length * 2) {
      holder.replaceChildren(...lines.flatMap(() => [document.createElement('dt'), document.createElement('dd')]));
    }
    lines.forEach(([name, usdt, low], i) => {
      put(holder.children[i * 2], 'textContent', name);
      put(holder.children[i * 2 + 1], 'textContent', money.format(usdt));
      put(holder.children[i * 2 + 1], 'className', low ? 'low' : '');
    });
  }

  let last = null;                          // {data, at}: что показали и когда этот остаток узнали

  /** @param {HTMLElement} box — <details class="wallet">
   *  @param {?{usdt: number, age: number, rows: Array}} data — null: сервер остатка (ещё) не знает, например после
   *  перезапуска; показанную раньше сумму не прячем, растёт только её возраст */
  function render(box, data) {
    if (data) last = { data, at: Date.now() - data.age * 1000 };
    put(box, 'hidden', !last);
    if (!last) return;
    const age = Math.round((Date.now() - last.at) / 1000);
    put(box, 'className', age > STALE_SECONDS ? 'wallet stale' : 'wallet');
    showSums(box.querySelector('.wallet-sums'), last.data.rows);
    showRows(box.querySelector('.wallet-rows'), last.data);
    put(box.querySelector('.wallet-note'), 'textContent', 'USDT в сети TON · обновлено ' + ago(age));
  }

  window.BuddyWallet = { render };
})();
