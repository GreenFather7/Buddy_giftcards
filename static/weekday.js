/* Дни недели: названия по-русски («в прошлую среду», «обычно по вторникам») и сравнение дня со всеми такими же днями.
   «Обычный» день — середина последних восьми: один всплеск её не сдвигает, а давние дни были в разы меньше. */
(() => {
  'use strict';

  // с воскресенья, как getUTCDay: [где? когда?, что?, к чему?, к чему — без «прошлый», по каким?, сколько каких?, последний какой?]
  const DAYS = [
    ['прошлое воскресенье', 'прошлое воскресенье', 'прошлому воскресенью', 'к воскресенью', 'воскресеньям', 'воскресений', 'Последнее воскресенье'],
    ['прошлый понедельник', 'прошлый понедельник', 'прошлому понедельнику', 'к понедельнику', 'понедельникам', 'понедельников', 'Последний понедельник'],
    ['прошлый вторник', 'прошлый вторник', 'прошлому вторнику', 'ко вторнику', 'вторникам', 'вторников', 'Последний вторник'],
    ['прошлую среду', 'прошлая среда', 'прошлой среде', 'к среде', 'средам', 'сред', 'Последняя среда'],
    ['прошлый четверг', 'прошлый четверг', 'прошлому четвергу', 'к четвергу', 'четвергам', 'четвергов', 'Последний четверг'],
    ['прошлую пятницу', 'прошлая пятница', 'прошлой пятнице', 'к пятнице', 'пятницам', 'пятниц', 'Последняя пятница'],
    ['прошлую субботу', 'прошлая суббота', 'прошлой субботе', 'к субботе', 'субботам', 'суббот', 'Последняя суббота'],
  ];
  const TITLES = ['Воскресенье', 'Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота'];

  /** @param {string} day '2026-12-15' или '2026-12-15 10:00:00' */
  function dateOf(day) {
    const [y, m, d] = String(day).slice(0, 10).split('-').map(Number);
    return new Date(Date.UTC(y, m - 1, d));
  }
  const forms = (day) => DAYS[dateOf(day).getUTCDay()];
  const short = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short', timeZone: 'UTC' });

  function median(values) {
    const list = values.slice().sort((a, b) => a - b), mid = list.length >> 1;
    return list.length % 2 ? list[mid] : (list[mid - 1] + list[mid]) / 2;
  }

  /** Один день недели из ответа api/weekdays: сегодняшний (или последний такой) день против всех таких же.
   *  Сегодня ещё идёт, поэтому его место считаем к этому же часу (same), остальные дни — целиком.
   *  @param {{today: string, weeks: number, least: number, days: object[]}} rep
   *  @param {number} wd 0 — воскресенье, 1 — понедельник…
   *  @param {string} metric rub, profit, orders или buyers
   *  @returns {?{day, isToday, days, usual: ?number, now, before: ?number, recent: {less, of}, ever: {less, of}}}
   *    usual — обычно за весь день, before — обычно к этому часу; истории мало — null */
  function summary(rep, wd, metric) {
    const days = rep.days.filter((d) => dateOf(d.k).getUTCDay() === wd);
    if (!days.length) return null;
    const last = days[days.length - 1], isToday = last.k === rep.today;
    const done = isToday ? days.slice(0, -1) : days;            // дни, которые уже закончились
    const value = (d) => (isToday ? d.same : d)[metric];
    const usualOf = (pick) => (done.length < rep.least ? null : median(done.slice(-rep.weeks).map(pick)));
    const now = value(last), others = days.slice(0, -1);
    const place = (list) => ({ less: list.filter((d) => value(d) < now).length, of: list.length });
    return { day: last.k, isToday, days, now, usual: usualOf((d) => d[metric]), before: usualOf(value),
      recent: place(isToday ? others.slice(-rep.weeks) : done.slice(-rep.weeks).slice(0, -1)), ever: place(others) };
  }

  /** Место дня словами: «К этому часу лучше, чем 6 из 8 последних вторников. За всё время — лучше, чем 58 из 62.» */
  function rank({ day, isToday, recent, ever }) {
    if (!recent.of) return '';
    const last = recent.of + ' последних ' + forms(day)[5], older = ever.of > recent.of;
    const best = recent.less === recent.of;
    let text = best ? 'лучше всех ' + last : recent.less ? 'лучше, чем ' + recent.less + ' из ' + last : 'слабее всех ' + last;
    if (older && ever.less === ever.of) text += ' и всех ' + ever.of + ' за всё время';
    else if (older) text += '. За всё время — ' + (ever.less ? 'лучше, чем ' + ever.less + ' из ' + ever.of : 'слабее всех ' + ever.of);
    return (isToday ? 'К этому часу ' + text : text[0].toUpperCase() + text.slice(1)) + '.';
  }

  window.BuddyWeekday = {
    TITLES, summary, rank,
    number: (day) => dateOf(day).getUTCDay(),                   // 0 — воскресенье
    usually: (day) => 'обычно по ' + forms(day)[4],             // «обычно по вторникам»
    many: (day) => forms(day)[5],                               // «(восемь) вторников»
    last: (day) => forms(day)[6],                               // «Последний вторник»
    at: (day) => 'в ' + forms(day)[0],                          // «в прошлый вторник»
    name: (day) => forms(day)[1],                               // «прошлый вторник»
    to: (day) => 'к ' + forms(day)[2],                          // «к прошлому вторнику»
    toDate: (day) => forms(day)[3] + ' ' + short.format(dateOf(day)),   // «ко вторнику 15 дек.»
  };
})();
