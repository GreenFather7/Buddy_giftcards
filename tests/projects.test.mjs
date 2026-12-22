// Проверка вкладки «Проекты» (static/projects.js): суммы по валютам, сравнение со вчера и время оплат.
// Запуск: node --test tests/projects.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');
const plain = (text) => text.replace(/\s/g, ' ');

function load(file = 'projects.js', name = 'BuddyProjects') {
  const context = vm.createContext({ window: {}, document: {}, Intl, Date, Number, Math, JSON, String, Array, Object });
  for (const f of ['weekday.js', file]) vm.runInContext(readFileSync(join(STATIC, f), 'utf8'), context, { filename: f });
  return context.window[name];
}
const loadPage = () => load('project.js', 'BuddyProject');

test('суммы: главная валюта первой, нули не показываем', () => {
  const P = load();
  assert.equal(plain(P.amountsText({ XTR: 90, RUB: 1639 }, 'RUB')), '1 639 ₽ + 90 ⭐');
  assert.equal(plain(P.amountsText({ VPN_UNITS: 200 }, 'VPN_UNITS')), '200 ⭐');
  assert.equal(plain(P.amountsText({}, 'RUB')), '0 ₽');
});

test('сравнение со вчера к этому времени', () => {
  const P = load();
  assert.equal(P.change(150, 100).text, '▲ +50% к вчера в это время');
  assert.equal(P.change(50, 100).dir, 'down');
  assert.equal(P.change(0, 0), null);
});

test('время оплаты по Москве: сегодня, вчера, раньше', () => {
  const P = loadPage();
  const now = new Date('2026-12-16T09:00:00Z');
  assert.equal(P.when('2026-12-16 08:14:32', now), '11:14');
  assert.equal(P.when('2026-12-15 18:30:00', now), 'вчера 21:30');
  assert.equal(plain(P.when('2026-12-14 06:00:00', now)), '14 дек. 09:00');
});

test('сводка VPN: база и истекающие платные', () => {
  const s = load().summary({
    product: 'vpn', today: { payments: 2, payers: 2, first: 0, amounts: { VPN_UNITS: 200 } },
    yesterday_same: { payments: 1, payers: 1, first: 0, amounts: { VPN_UNITS: 100 } },
    daily: [{ day: '2026-12-16', registrations: 28, payments: 2, amounts: { VPN_UNITS: 200 } }],
    overview: { users: 76567, unexpired_paid_or_granted: 627, unexpired_trials: 210 },
    subscriptions: [{ tariff: 'basic', trial: false, expiring_7d: 134 }, { tariff: 'basic', trial: true, expiring_7d: 50 }],
  });
  assert.equal(s.main, 'VPN_UNITS');
  assert.equal(s.delta.dir, 'up');
  assert.deepEqual(JSON.parse(JSON.stringify(s.base)), [['Пользователей', 76567], ['Действует платных', 627],
    ['Пробных сейчас', 210], ['Платных истекает за неделю', 134]]);
  assert.equal(s.tiles[3][1], 28);
});

test('Buddy Pay: сегодня по его часам, звёзды из подсчёта сервера, итоги за 30 дней', () => {
  const s = load().paySummary({
    name: 'Buddy Pay',
    stats: {
      server_time: '2026-12-16 12:35:04', people_with_active_bot_pro_now: 462,
      by_day: [{ day: '2026-12-15', bots_created: 137, bots_deleted: 99, bot_pro_granted: 123, bot_pro_revoked: 73, start_clicks: 3202 },
        { day: '2026-12-16', bots_created: 47, bots_deleted: 31, bot_pro_granted: 40, bot_pro_revoked: 34, start_clicks: 1023 }],
      pro_granted: { for_bot: { grants: 842, people: 806 }, stars: { payments: 300, stars: 44400 } },
      pro_removed: { bot_deleted: { grants: 380, avg_hours_after_grant: 24.3 } },
      bots_created: { bots: 902, owners: 800, deleted_by_now: 451, by_status_now: { active: 343, waiting: 108, failed: 0 },
        by_project: [{ project: 'gpt', bots: 162, deleted_by_now: 3 }],
        by_source: [{ source: 'Buddy_musicbot_subscribe', bots: 194 }],
        owners_by_bot_count: [{ bots: 1, owners: 760 }, { bots: 3, owners: 40 }] },
      bots_deleted: { bots: 460, had_pro: 440, median_hours_after_create: 25.5,
        by_hours_after_create: [{ hours: '0–1', bots: 20 }, { hours: '1–6', bots: 0 }, { hours: '24–72', bots: 440 }] },
      start_clicks: { clicks: 18563, people_created_bot_within_24h: 682 },
    },
    stars_by_day: { '2026-12-16': { payments: 5, stars: 900 }, '2026-12-15': { payments: 6, stars: 1100 } },
  });
  assert.equal(plain(s.sum), '900 ⭐');
  assert.equal(plain(s.vs), 'оплат 5 · вчера за весь день 1 100 ⭐');
  assert.deepEqual(JSON.parse(JSON.stringify(s.tiles.map((t) => t[1]))), [47, 31, 40, 462]);
  assert.equal(plain(s.tiles[1][2]), 'вчера 99');                                  // удалено вчера
  const totals = Object.fromEntries(s.bots.totals.map(([k, v]) => [k, plain(v)]));
  assert.equal(totals['Создано'], '902 · 800 чел.');
  assert.equal(totals['Удалено из них'], '451 · 50%');
  assert.equal(totals['Живы сейчас'], '343');
  assert.equal(totals['Ждут установки (первые сутки)'], '108');
  assert.equal(totals['Сбой установки'], undefined);                              // ноль не показываем
  assert.equal(totals['Удаляют обычно через'], '26 ч после создания');
  assert.deepEqual(JSON.parse(JSON.stringify(s.bots.when.map(([k, v]) => [k, plain(v)]))),
    [['0–1 ч', '20 · 4%'], ['24–72 ч', '440 · 96%']]);                           // пустые корзины пропускаем
  assert.deepEqual(JSON.parse(JSON.stringify(s.bots.perOwner.map(([k, v]) => [k, plain(v)]))),
    [['1 бот', '760 чел.'], ['3 бота', '40 чел.']]);
  assert.deepEqual(JSON.parse(JSON.stringify(s.bots.days)), [{ day: '2026-12-15', made: 137, gone: 99 },
    { day: '2026-12-16', made: 47, gone: 31 }]);
  assert.equal(plain(s.base[2][1]), '300 на 44 400 ⭐');
  assert.deepEqual(JSON.parse(JSON.stringify(s.projects)), [['GPT', '162 · удалено 3 (2%)']]);
  assert.equal(s.clock, '12:35');
  assert.equal(s.bars[1].value, 900);
});

test('Buddy Pay: общая динамика ботов — живых по дням и неделя к прошлой (сегодняшний неполный день не в счёт)', () => {
  const day = (d, created, deleted, alive) => ({ day: '2026-12-' + String(d).padStart(2, '0'), created, deleted, alive });
  const history = [];
  for (let d = 1; d <= 16; d += 1) history.push(day(d, d <= 8 ? 10 : 20, 5, 100 + d));
  history[15] = day(16, 3, 1, 120);                                                 // сегодня, 16-е, — неполный
  const t = load().botsTrend({ server_time: '2026-12-16 12:35:04' }, history);
  assert.equal(t.alive, 120);
  assert.equal(t.line.length, 16);
  assert.deepEqual(JSON.parse(JSON.stringify(t.line[0])), { day: '2026-12-01', value: 101 });
  const rows = Object.fromEntries(t.rows.map(([k, v]) => [k, plain(v)]));
  assert.equal(rows['Не удалено сейчас'], '120 · за неделю +11');                   // 120 против 109 на конец 9-го
  assert.equal(rows['Создано за неделю'], '140 · было 70 · ▲ +100%');                // 9–15-е против 2–8-го
  assert.equal(rows['Удалено за неделю'], '35 · было 35 · ≈ так же');
  assert.equal(load().botsTrend({}, []), null);                                     // истории ещё нет — блока нет
  const short = load().botsTrend({ server_time: '2026-12-02 10:00:00' }, [day(1, 4, 1, 3), day(2, 1, 0, 4)]);
  assert.equal(plain(Object.fromEntries(short.rows)['Создано за неделю']), '4');      // сравнить пока не с чем
});

test('кометы проектов: при открытии — без комет, потом только новые, от ранней к поздней', () => {
  const P = load();
  const row = (product, id, amount, currency) => ({ product, id, paid_at: '2026-12-16 08:5' + id + ':00', amount, currency });
  const first = P.arrivals(null, { feed: [row('ai', '1', 299, 'RUB')] });
  assert.equal(first.fresh.length, 0);
  const next = P.arrivals(first.seen, { star_rub: 1.31, feed: [row('vpn', '1', 100, 'VPN_UNITS'), row('ai', '2', 90, 'XTR'), row('ai', '1', 299, 'RUB')] });
  assert.equal(JSON.stringify(next.fresh.map((a) => [a.kind, plain(a.text)])),
    JSON.stringify([['ai', '+118 ₽ · GPT'], ['vpn', '+131 ₽ · VPN']]));
  assert.equal(P.arrivals(next.seen, { feed: [row('vpn', '1', 100, 'VPN_UNITS')] }).fresh.length, 0);
  assert.equal(P.arrivals(next.seen, null).fresh.length, 0);
});

test('строка под глобусом: магазин и проекты за сегодня — всё в рублях, звёзды по курсу', () => {
  const P = load();
  const items = P.legend({ star_rub: 1.31, today: { ai: { RUB: 1450, XTR: 90 }, vpn: { VPN_UNITS: 270 }, x: {} } }, 359413);
  assert.equal(JSON.stringify(items.map((it) => [it.kind, it.name, plain(it.sum)])),
    JSON.stringify([['stars', 'Звёзды', '359 413 ₽'], ['ai', 'GPT', '1 568 ₽'], ['vpn', 'VPN', '354 ₽']]));
  assert.equal(Math.round(P.inRub({ RUB: 10, XTR: 100, USD: 5 }, 1.3)), 140);   // незнакомая валюта не в счёт
  assert.equal(plain(P.legend({ today: { ai: { XTR: 10 } } }, null)[1].sum), '13 ₽');  // курса нет — 1,3 ₽
  const pro = P.legend({ star_rub: 1.3, today: { ai: { RUB: 100 }, vpn: {}, pro: { XTR: 1900 } } }, 10);
  assert.equal(JSON.stringify(pro.slice(-1).map((it) => [it.kind, it.name, plain(it.sum)])),
    JSON.stringify([['pro', 'Pro', '2 470 ₽']]));                            // Pro — звёзды Buddy Pay по курсу
  const pro2 = P.arrivals(new Set(), { star_rub: 1.3, feed: [{ product: 'pro', id: '12', amount: 100, currency: 'XTR' }] });
  assert.equal(JSON.stringify(pro2.fresh.map((f) => [f.kind, plain(f.text)])), JSON.stringify([['pro', '+130 ₽ · Pro']]));   // комета Pro
});

test('страница проекта: сравнение с прошлым периодом и без истории', () => {
  const P = loadPage();
  const rep = (period, now, before) => ({ period, total: { rub: now }, prev: before == null ? null : { rub: before } });
  assert.equal(P.versus(rep('7d', 150, 100)).text, '▲ +50% к прошлым 7 дням');
  assert.equal(P.versus(rep('today', 50, 100)).text, '▼ −50% к вчера в это время');
  assert.equal(P.versus(rep('yesterday', 100, 100)).text, '≈ как позавчера');
  assert.equal(P.versus(rep('30d', 10, 0)).text, 'в прошлые 30 дней оплат не было');
  assert.equal(P.versus(rep('90d', 10, null)), null);                 // история не дотягивается — не сравниваем
});

test('страница проекта: день — ещё и с тем же днём прошлой недели', () => {
  const P = loadPage();
  const rep = (period, now, day, before) => ({ period, total: { rub: now }, week: before == null ? null : { day, rub: before } });
  const say = (r) => { const v = P.weekly(r); return v && [v.dir, plain(v.text)].join(' '); };
  assert.equal(say(rep('today', 150, '2026-12-15', 100)), 'up ▲ +50% к прошлому вторнику в это время');
  assert.equal(say(rep('today', 50, '2026-12-13', 100)), 'down ▼ −50% к прошлому воскресенью в это время');
  assert.equal(say(rep('yesterday', 80, '2026-12-14', 100)), 'down ▼ −20% к понедельнику 14 дек.');
  assert.equal(say(rep('today', 100, '2026-12-15', 100)), 'flat ≈ как в прошлый вторник в это время');
  assert.equal(say(rep('today', 100, '2026-12-15', 0)), 'up в прошлый вторник в это время оплат не было');
  assert.equal(say(rep('today', 0, '2026-12-15', 0)), null);
  assert.equal(say(rep('7d', 100, null, null)), null);
});

test('страница проекта: из чего сумма, подписи столбиков и активность', () => {
  const P = loadPage();
  assert.equal(plain(P.parts({ amounts: { XTR: 90, RUB: 1450 } }, 1.307)), '1 450 ₽ + 90 ⭐ · звезда по 1,31 ₽');
  assert.equal(P.parts({ amounts: { RUB: 1450 } }, 1.3), '');           // только рубли — пояснять нечего
  assert.equal(P.bucketLabel(9, 'hour'), '09:00–10:00');
  assert.equal(plain(P.bucketLabel('2026-12-14', 'week')), 'неделя с 14 дек.');
  const week = { grain: 'day', last: '2026-12-16', series: [{ key: '2026-12-10' }, { key: '2026-12-16' }] };
  assert.equal(JSON.stringify(P.axis(week, '2026-12-16').map(plain)), JSON.stringify(['10 дек.', 'сегодня']));
  const weeks = { grain: 'week', last: '2026-12-16', series: [{ key: '2026-09-14' }, { key: '2026-12-14' }] };
  assert.equal(JSON.stringify(P.axis(weeks, '2026-12-16').map(plain)), JSON.stringify(['с 14 сент.', 'эта неделя']));
  const act = P.activity([{ registrations: 100, active: 1700 }, { registrations: 50, active: 1800, generations: 9 }]);
  assert.equal(JSON.stringify(act), JSON.stringify([['Регистраций', 150], ['Активны за день, в среднем', 1750], ['Генераций', 9]]));
});
