/* Раздел smartAIbot: активность другого проекта по сводному отчёту его статистики (адрес api/ai).
   В отчёте только суммы по дням и группы последних действий — личных данных нет. «Активных за день»
   за неделю складывать нельзя (один человек приходит в разные дни), поэтому плитки показывают среднее. */
(() => {
  'use strict';

  const SVGNS = 'http://www.w3.org/2000/svg';
  const NF = new Intl.NumberFormat('ru-RU');
  const STALE_SECONDS = 30 * 60;                 // отчёт старше — говорим, что данные не свежие
  const BAR = { w: 8, gap: 3, h: 34 };
  // Подписи короткие: на телефоне плитка в полэкрана. Что цифра — среднее за день, сказано в шапке раздела.
  const METRICS = [
    { key: 'active', label: 'Активные', sub: 'человек в день' },
    { key: 'writers', label: 'Писали', sub: 'сообщения и медиа' },
    { key: 'requests', label: 'Запуски', sub: 'генераций в день' },
    { key: 'completed', label: 'Генерации', sub: 'готовых в день' },
  ];
  const STEPS = { other_action: 'Другое действие', message: 'Сообщение', command: 'Команда', menu: 'Меню', payment_screen: 'Экран оплаты' };

  const int = (n) => NF.format(Math.round(n || 0));
  const pct = (part, all) => (all > 0 ? Math.round((part || 0) / all * 1000) / 10 : 0);
  const pctText = (p) => String(p).replace('.', ',') + '%';
  const stepLabel = (step) => STEPS[step] || String(step).replace(/_/g, ' ');

  /** '2026-12-07' → «пн, 7 дек.»; short — «7 дек.» (подписи под столбиками на узком экране) */
  function dayLabel(day, short) {
    const [y, m, d] = String(day).split('-').map(Number);
    const parts = short ? { day: 'numeric', month: 'short' } : { weekday: 'short', day: 'numeric', month: 'short' };
    return new Intl.DateTimeFormat('ru-RU', { ...parts, timeZone: 'UTC' }).format(Date.UTC(y, m - 1, d));
  }
  /** Время отчёта по часам проекта (у smartAIbot — Москва). */
  function clock(iso, zone) {
    const when = new Date(iso);
    if (Number.isNaN(when.getTime())) return '';
    const format = (tz) => new Intl.DateTimeFormat('ru-RU', { hour: '2-digit', minute: '2-digit', timeZone: tz }).format(when);
    try { return format(zone || 'Europe/Moscow'); } catch (err) { return format('Europe/Moscow'); }
  }

  /** Сводка для раздела: по каждому показателю среднее за полный день, сумма, сегодня и столбики по дням;
   *  доля доведённых до конца генераций; затихшие и их последние действия с долями. */
  function summary(report) {
    const days = Array.isArray(report.daily) ? report.daily : [];
    const sum = (key) => days.reduce((acc, day) => acc + (day[key] || 0), 0);
    const quiet = report.inactivity || {};
    return {
      days: days.length,
      first: days.length ? days[0].day : null,
      last: days.length ? days[days.length - 1].day : null,
      done: pct(sum('completed'), sum('requests')),
      metrics: METRICS.map((m) => ({
        key: m.key, label: m.label, sub: m.sub, total: sum(m.key), avg: days.length ? sum(m.key) / days.length : 0,
        today: report.today ? report.today[m.key] : null,
        bars: days.map((day) => ({ day: day.day, value: day[m.key] || 0 })),
      })),
      quiet: { people: quiet.inactive_7d || 0, of: quiet.observed_30d || 0, share: pct(quiet.inactive_7d, quiet.observed_30d) },
      steps: (report.inactive_steps || []).map((s) => ({ step: s.step, label: stepLabel(s.step), people: s.people, share: pct(s.people, quiet.inactive_7d) })),
    };
  }

  // ---------- рисование ----------
  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }
  function svg(tag, attrs) {
    const node = document.createElementNS(SVGNS, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, String(value));
    return node;
  }

  function bars(metric) {
    const max = Math.max(1, ...metric.bars.map((b) => b.value));
    const width = Math.max(1, metric.bars.length * (BAR.w + BAR.gap) - BAR.gap);
    const said = metric.bars.map((b) => dayLabel(b.day) + ' — ' + int(b.value)).join('; ');
    const box = svg('svg', { class: 'ai-bars', viewBox: '0 0 ' + width + ' ' + BAR.h, preserveAspectRatio: 'none', role: 'img',
      'aria-label': metric.label + ' по дням: ' + said });
    metric.bars.forEach((b, i) => {
      const h = Math.max(2, b.value / max * BAR.h);
      const rect = svg('rect', { x: i * (BAR.w + BAR.gap), y: BAR.h - h, width: BAR.w, height: h, rx: 1.5 });
      const title = svg('title', {});
      title.textContent = dayLabel(b.day) + ' — ' + int(b.value);
      rect.append(title);
      box.append(rect);
    });
    return box;
  }

  function tile(metric, sum) {
    const node = el('div', 'tile ai-tile');
    const axis = el('span', 'ai-axis');
    axis.append(el('span', null, sum.first ? dayLabel(sum.first, true) : ''), el('span', null, sum.last ? dayLabel(sum.last, true) : ''));
    node.append(
      el('span', 'tile-label', metric.label),
      el('span', 'tile-value', int(metric.avg)),
      el('span', 'tile-sub', metric.key === 'completed' ? pctText(sum.done) + ' запусков' : metric.sub),
      bars(metric), axis,
      el('span', 'tile-sub ai-today', metric.today == null ? '' : 'Сегодня — ' + int(metric.today)));
    return node;
  }

  function quietBlock(sum) {
    const box = el('div', 'ai-quiet-in');
    const head = el('div', 'ai-quiet-head');
    head.append(el('h3', null, 'Затихли'), el('span', 'ai-quiet-num', int(sum.quiet.people) + ' из ' + int(sum.quiet.of)));
    const meter = el('div', 'track ai-meter');
    const fill = el('i');
    fill.style.width = Math.min(100, sum.quiet.share) + '%';
    meter.append(fill);
    box.append(head, meter,
      el('p', 'muted', pctText(sum.quiet.share) + ' тех, кого видели за 30 дней, ничего не делали последние 7 дней.'));

    const steps = el('div', 'ai-steps');
    steps.append(el('h3', null, 'Последнее действие перед паузой'));
    const max = Math.max(1, ...sum.steps.map((s) => s.people));
    for (const s of sum.steps) {
      const row = el('div', 'ai-step');
      const track = el('div', 'track');
      const bar = el('i');
      bar.style.width = (s.people / max * 100).toFixed(1) + '%';
      track.append(bar);
      row.append(el('span', 'ai-step-name', s.label), track, el('span', 'ai-step-num', int(s.people) + ' · ' + pctText(s.share)));
      steps.append(row);
    }
    steps.append(el('p', 'muted', 'Это последнее, что человек сделал, а не причина, по которой он ушёл.'));
    return [box, steps];
  }

  // ---------- раздел на странице ----------
  let ui = null, shown = '';

  /** @param {{card: HTMLElement, tab: ?HTMLElement, asOf: HTMLElement, warn: HTMLElement, tiles: HTMLElement, quiet: HTMLElement}} nodes */
  function mount(nodes) { ui = nodes; }

  /** Ответ api/ai: {enabled, state, error, age, report}. Без ключа раздел и кнопка в меню скрыты. */
  function show(data) {
    if (!ui) return;
    const on = !!(data && data.enabled);
    ui.card.hidden = !on;
    if (ui.tab) ui.tab.hidden = !on;
    if (!on) return;
    const report = data.report;
    const stale = report && (data.age == null || data.age > STALE_SECONDS);
    ui.warn.hidden = !(data.error || stale);
    ui.warn.textContent = data.error ? 'Нет свежих данных: ' + data.error : 'Отчёт не обновлялся больше 30 минут';
    const key = JSON.stringify(report);
    if (key === shown) return;                                 // те же цифры — ничего не перерисовываем
    shown = key;
    if (!report) {
      ui.asOf.textContent = 'Отчёт ещё не получен';
      ui.tiles.replaceChildren();
      ui.quiet.replaceChildren();
      return;
    }
    const at = clock(report.as_of, report.time_zone);
    const sum = summary(report);
    const zone = report.time_zone === 'Europe/Moscow' ? ' МСК' : '';
    ui.asOf.textContent = 'Данные на ' + at + zone + ' · в среднем за день, ' + sum.days + ' полных дней';
    ui.tiles.replaceChildren(...sum.metrics.map((metric) => tile(metric, sum)));
    ui.quiet.replaceChildren(...quietBlock(sum));
  }

  window.BuddyAI = { mount, show, summary, dayLabel, clock, stepLabel };
})();
