/* Баланс USDT (TON) — тихая строка в углу главного экрана: значок и остаток каждого кошелька, под ним — сколько там
   Gram (монета сети TON) на комиссии; мало — красным.
   Нажатие раскрывает, где какой кошелёк, сколько всего и когда обновлено. Данные — поле wallet в api/live. */
(() => {
  'use strict';

  const LOW_USDT = 300;                     // меньше — пора пополнять, сумма красная
  const LOW_GRAM = 2;                        // меньше — комиссии хватит примерно на день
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

  function makeIcon(src, alt, size) {
    const icon = document.createElement('img');
    icon.src = src;
    icon.alt = alt;
    icon.width = icon.height = size;
    return icon;
  }

  /** Один кошелёк в строке: значок и остаток USDT, под ними — значок и остаток Gram. */
  function makeSum() {
    const node = document.createElement('span');
    node.className = 'wallet-one';
    node.append(makeIcon('icons/usdt-ton.svg', 'USDT TON', 16), document.createElement('span'),
      makeIcon('icons/gram.svg', 'Gram', 12), document.createElement('span'));
    return node;
  }

  function showAmount(node, value, low, hint) {
    put(node, 'textContent', money.format(value));
    put(node, 'className', low ? 'low' : '');
    put(node, 'title', low ? hint : '');
  }

  function showSums(holder, rows) {
    if (holder.children.length !== rows.length) holder.replaceChildren(...rows.map(makeSum));
    rows.forEach((row, i) => {
      const [, usdt, tonIcon, ton] = holder.children[i].children, known = typeof row.ton === 'number';
      showAmount(usdt, row.usdt, row.usdt < LOW_USDT, 'Меньше ' + LOW_USDT + ' USDT');
      put(tonIcon, 'hidden', !known);
      put(ton, 'hidden', !known);
      if (known) showAmount(ton, row.ton, row.ton < LOW_GRAM, 'Меньше ' + LOW_GRAM + ' Gram: комиссии хватит примерно на день');
    });
  }

  function showRows(holder, data) {
    // Gram всего — только когда известен по каждому кошельку: сумма без одного из них — неправда
    const tonAll = data.rows.reduce((sum, row) => (typeof row.ton === 'number' ? sum + row.ton : NaN), 0);
    const lines = [...data.rows.map((row) => [row.name, row.usdt, row.ton, row.usdt < LOW_USDT, row.ton < LOW_GRAM]),
      ['всего', data.usdt, tonAll, false, false]];
    if (holder.children.length !== lines.length * 3) {
      holder.replaceChildren(...lines.flatMap(() => ['dt', 'dd', 'dd'].map((tag) => document.createElement(tag))));
    }
    lines.forEach(([name, usdt, ton, usdtLow, tonLow], i) => {
      const known = Number.isFinite(ton);
      put(holder.children[i * 3], 'textContent', name);
      put(holder.children[i * 3 + 1], 'textContent', money.format(usdt));
      put(holder.children[i * 3 + 1], 'className', usdtLow ? 'low' : '');
      put(holder.children[i * 3 + 2], 'textContent', known ? money.format(ton) + ' Gram' : '');
      put(holder.children[i * 3 + 2], 'className', known && tonLow ? 'low' : '');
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
    put(box.querySelector('.wallet-note'), 'textContent', 'USDT и Gram на комиссии · обновлено ' + ago(age));
  }

  window.BuddyWallet = { render };
})();
