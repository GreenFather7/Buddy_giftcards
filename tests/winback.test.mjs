// Проверка раздела «Возвраты» (static/winback.js): текст сообщения с подстановками и итог группы.
// Запуск: node --test tests/winback.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');
const plain = (text) => text.replace(/\s/g, ' ');

function load() {
  const context = vm.createContext({ window: {}, document: {}, Intl, Date, Number, Math, JSON, String, Array, Object });
  vm.runInContext(readFileSync(join(STATIC, 'winback.js'), 'utf8'), context, { filename: 'winback.js' });
  return context.window.BuddyWinback;
}

test('текст: подстановки бота отделены от обычного текста', () => {
  assert.equal(load().parts('Пробовали {дата}', 'vpn_past')[1].label, 'в каком месяце');
  const parts = load().parts('Повторить — {звёзды} ⭐ до {дата}.');
  assert.deepEqual(JSON.parse(JSON.stringify(parts)), [
    { text: 'Повторить — ' }, { slot: 'звёзды', label: 'сколько брал' }, { text: ' ⭐ до ' },
    { slot: 'дата', label: 'дата конца' }, { text: '.' },
  ]);
});

test('итог: вернула рассылка, купили бы и так, вхолостую — и доли для полоски', () => {
  const v = load().verdict({ send: 100, bought: 30, control: 20, control_bought: 4, extra: 10, anyway: 20, idle: 70, extra_rub: 3000 });
  assert.equal(v.known, true);
  assert.equal(v.helped, true);
  assert.deepEqual([v.extra, v.anyway, v.idle], [10, 20, 70]);
  assert.deepEqual(Array.from(v.bar), [0.1, 0.2, 0.7]);
  assert.equal(plain(v.line), 'Писали 100 человек, купили 30%; кому не писали — 20%');
});

test('итог: рассылка не помогла — «вернула» ноль, все купившие — «купили бы и так»', () => {
  const v = load().verdict({ send: 50, bought: 5, control: 50, control_bought: 8, extra: -3, anyway: 5, idle: 45 });
  assert.equal(v.helped, false);
  assert.deepEqual([v.extra, v.anyway, v.idle], [0, 5, 45]);
});

test('итог без контроля: только «купили», сравнить не с чем', () => {
  const v = load().verdict({ send: 3, bought: 1, control: 0, control_bought: 0, extra: null, anyway: null, idle: 2 });
  assert.equal(v.known, false);
  assert.equal(v.anyway, 1);
  assert.equal(load().verdict({ send: 0, bought: 0, control: 4, control_bought: 1 }), null);
});

test('дата выбора: «16 дек.»', () => {
  assert.equal(plain(load().dayLabel('2026-12-16')), '16 дек.');
});

test('проекты: группы разложены по ботам — звёзды, Steam, Gram, GPT, VPN, незнакомый бот в конце', () => {
  const groups = [{ key: 'gpt_first', bot: 'gpt' }, { key: 'rhythm', bot: 'stars' }, { key: 'gram_first', bot: 'gram' },
    { key: 'cart', bot: 'stars' }, { key: 'x_one', bot: 'new' }, { key: 'steam_first', bot: 'steam' }, { key: 'old' }];
  const out = JSON.parse(JSON.stringify(load().projectsOf([...groups, { key: 'vpn_back', bot: 'vpn' }], { new: 'Новый бот' })));
  assert.deepEqual(out.map((p) => [p.bot, p.title, p.groups.map((g) => g.key)]), [
    ['stars', 'Бот звёзд', ['rhythm', 'cart', 'old']], ['steam', 'Steam-бот', ['steam_first']],
    ['gram', 'Gram-бот', ['gram_first']], ['gpt', 'GPT-бот', ['gpt_first']], ['vpn', 'VPN-бот', ['vpn_back']],
    ['new', 'Новый бот', ['x_one']]]);
});

test('название группы в блоке проекта — без приставки бота', () => {
  const { shortTitle } = load();
  assert.equal(shortTitle('GPT: упёрся в лимит'), 'Упёрся в лимит');
  assert.equal(shortTitle('Steam-бот: новички'), 'Новички');
  assert.equal(shortTitle('VPN: не оплатил'), 'Не оплатил');
  assert.equal(shortTitle('Gram-бот: пора пополнить'), 'Пора пополнить');
  assert.equal(shortTitle('Рефералка: пригласи друзей'), 'Рефералка: пригласи друзей');
});

test('проверка «когда просить»: пока рано — говорим, когда ждать, потом — кто лучше', () => {
  const { testLine, testVerdict } = load();
  const plain = (text) => text.replace(/\s/g, ' ');
  const arms = [{ arm: 'now', title: 'через 10 минут после покупки' }, { arm: 'day', title: 'на следующий день' }];
  assert.equal(plain(testLine({ all: 0, n: 0 })), 'пока никого');
  assert.equal(plain(testLine({ all: 21, n: 0 })), 'в проверке 21 человек');
  assert.equal(plain(testLine({ all: 900, n: 400, rate: 4.25, again_rate: 31 })), 'привели друга 4,3% из 400 · купили снова 31%');
  assert.match(plain(testVerdict({ state: 'soon', start: '2026-12-23', arms })), /^Начнём .*23/);
  assert.match(plain(testVerdict({ state: 'waiting', first_results: '2026-12-31', arms })), /31/);
  assert.equal(plain(testVerdict({ state: 'early', min: 300, arms })), 'Рано судить: нужно хотя бы по 300 человек в каждой половине');
  assert.equal(testVerdict({ state: 'even', leader: null, arms }), 'Разницы пока не видно');
  assert.equal(testVerdict({ state: 'sure', leader: 'now', arms }), 'Лучше всего работает: через 10 минут после покупки');
});

test('письма про друзей: считаем приведённых друзей, а не покупки', () => {
  const plain = (text) => text.replace(/\s/g, ' ');
  assert.equal(plain(load().friendsLine({ send: 1000, bought: 14, control: 200, control_bought: 2 })),
    'Писали 1 000 человек, привели друга 1,4%; кому не писали — 1%');
  assert.equal(plain(load().perDayLine({ before: 6.7, now: null, days: 0 })), 'Друзей по приглашениям сейчас: 6,7 в день. После первых писем сравним с этим');
  assert.equal(plain(load().perDayLine({ before: 6.7, now: 9, days: 3 })), 'Друзей по приглашениям в день: 9 с письмом, 6,7 до него');
  assert.equal(plain(load().joinedLine({ send: 510, send_joined: 12, control: 90, control_joined: 1 })),
    'Подключились к VPN после письма: 2,4% (12 из 510); кому не писали: 1,1% (1 из 90)');
  assert.equal(plain(load().joinedLine({ send: 4, send_joined: 0, control: 0, control_joined: 0 })), 'Подключились к VPN после письма: 0% (0 из 4)');
});
