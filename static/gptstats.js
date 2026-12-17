/* GPT на странице проекта: лимиты (сколько упёрлись, в каких задачах, сколько оплатили после), кто упёрся
   (свежие сверху; нажатие открывает карточку покупателя) и модели (запросы, ошибки, кредиты, себестоимость).
   Данные — api/project (dashboard/gptstats.py); рисование — общими кирпичиками страницы проекта (kit). */
(() => {
  'use strict';

  const TASKS = [['image', 'Картинки'], ['video', 'Видео'], ['chat', 'Чат'], ['music', 'Музыка'], ['voice', 'Голос']];
  const TASK_WORD = { chat: 'чат', image: 'картинки', video: 'видео', music: 'музыка', voice: 'голос' };
  const PEOPLE_PAGE = 20;
  const MODELS_PAGE = 10;
  const opened = { people: {}, models: {} };     // сколько раскрыто по периодам — переживает перерисовку страницы

  const pct = (part, all) => (all ? Math.round(part / all * 100) : 0);
  const usd = (n) => {
    const digits = (n || 0) >= 100 ? 0 : 2;
    return '$' + new Intl.NumberFormat('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(n || 0);
  };

  /** «gpt-luna» → «gpt-luna», «or:anthropic/claude-haiku-5.5» → «claude-haiku-5.5». */
  function modelName(raw) {
    const parts = String(raw || '').replace(/^or:/, '').split('/');
    return parts[parts.length - 1] || String(raw || '');
  }

  /** В чём человек упёрся: «картинки ×2, видео». */
  function taskLine(by) {
    return TASKS.filter(([k]) => by && by[k] > 0).map(([k]) => TASK_WORD[k] + (by[k] > 1 ? ' ×' + by[k] : '')).join(', ');
  }

  /** «50 запросов и 1 фото» — сколько бесплатно в неделю. */
  function freeLine(free, kit) {
    if (!free || free.text == null) return '';
    const text = kit.int(free.text) + ' ' + kit.plural(free.text, 'запрос', 'запроса', 'запросов');
    return free.photo ? text + ' и ' + kit.int(free.photo) + ' фото' : text;
  }

  function moreButton(kit, left, onClick) {
    const btn = kit.el('button', 'btn proj-more', 'Показать ещё ' + kit.int(left));
    btn.type = 'button';
    btn.addEventListener('click', onClick);
    return btn;
  }

  function summary(lim, title, kit) {
    const { el, int, plural, dayShort } = kit;
    const s = lim.summary;
    const box = el('section', 'gpt-block');
    box.append(el('h3', null, 'Лимиты · ' + title));
    const list = [
      ['Упёрлись в лимит', int(s.hit), plural(s.hit, 'человек', 'человека', 'человек') + ' · отказов ' + int(s.refusals)],
      ['Оплатили после упора', int(s.paid_after_first_hit), s.hit ? pct(s.paid_after_first_hit, s.hit) + '% упёршихся' : ''],
      ['Бесплатно в неделю', freeLine(lim.weekly_free, kit) || '—', lim.week_start ? 'неделя с ' + dayShort(lim.week_start) : ''],
    ];
    const tiles = el('dl', 'proj-tiles gpt-tiles');
    for (const [label, value, sub] of list) {
      const tile = el('div', 'proj-tile');
      tile.append(el('dt', null, label), el('dd', null, value), el('dd', 'proj-sub', sub));
      tiles.append(tile);
    }
    box.append(tiles);
    const rows = TASKS.map(([k, label]) => [label, s.by_task[k] || 0]).filter(([, n]) => n > 0).sort((a, b) => b[1] - a[1]);
    if (rows.length) {
      const max = Math.max(1, ...rows.map(([, n]) => n));
      const bars = el('div', 'gpt-tasks');
      bars.append(el('p', 'muted gpt-note', 'В чём упирались — человек по задачам (один мог упереться в несколько)'));
      for (const [label, n] of rows) {
        const row = el('div', 'ai-step');
        const track = el('div', 'track');
        const bar = el('i');
        bar.style.width = (n / max * 100).toFixed(1) + '%';
        track.append(bar);
        row.append(el('span', 'ai-step-name', label), track, el('span', 'ai-step-num', int(n) + ' · ' + pct(n, s.hit) + '%'));
        bars.append(row);
      }
      box.append(bars);
    }
    return box;
  }

  /** Человек, упёршийся в лимит: имя, в чём упёрся, когда, отказов; оплатил после упора, тариф, сколько платил. */
  function personRow(p, kit, now, person) {
    const { el, int, plural, when, who } = kit;
    const li = el('li', 'tap');
    if (person) {
      const open = el('button', 'proj-row-open');
      open.type = 'button';
      open.setAttribute('aria-label', who(p) + ': упёрся в лимит. Открыть покупателя');
      open.addEventListener('click', () => person(p.telegram_id, p.first_name || p.username
        ? { name: p.first_name || '', username: p.username || '' } : null));
      li.append(open);
    }
    const main = el('div', 'proj-last-main');
    main.append(el('span', 'proj-last-title', who(p)),
      el('span', 'proj-last-sum', int(p.refusals) + ' ' + plural(p.refusals, 'отказ', 'отказа', 'отказов')));
    const sub = el('div', 'proj-last-sub');
    if (p.last_hit) sub.append(el('span', null, when(p.last_hit, now)));
    const tasks = taskLine(p.by_task);
    if (tasks) sub.append(el('span', null, tasks));
    if (p.paid_after) sub.append(el('span', 'proj-first', 'оплатил после упора'));
    else if (p.payer) sub.append(el('span', 'proj-nth', 'платил ' + int(p.payments) + ' ' + plural(p.payments, 'раз', 'раза', 'раз')));
    if (p.plan) sub.append(el('span', 'gpt-plan', p.plan));
    li.append(main, sub);
    return li;
  }

  function people(lim, period, kit, now, person) {
    const { el, int } = kit;
    const list = lim.people || [];
    const box = el('section', 'gpt-block');
    box.append(el('h3', null, 'Кто упёрся · ' + int(lim.summary.hit)));
    const ol = el('ol', 'proj-last');
    const count = Math.min(list.length, opened.people[period] || PEOPLE_PAGE);
    for (const p of list.slice(0, count)) ol.append(personRow(p, kit, now, person));
    if (!list.length) ol.append(el('li', 'proj-empty', 'За этот период никто не упёрся'));
    box.append(ol);
    if (count < list.length) {
      box.append(moreButton(kit, Math.min(PEOPLE_PAGE, list.length - count), () => {
        opened.people[period] = count + PEOPLE_PAGE;
        box.replaceWith(people(lim, period, kit, now, person));
      }));
    } else if (list.length < lim.summary.hit) {
      box.append(el('p', 'muted gpt-note', 'Показаны ' + int(list.length) + ' последних — вход отдаёт не больше'));
    }
    return box;
  }

  /** Строка модели: имя и задача, запросов, доля ошибок, людей (за один день), кредиты, себестоимость. */
  function modelRow(m, oneDay, kit) {
    const { el, int, plural } = kit;
    const li = el('li');
    const main = el('div', 'proj-last-main');
    main.append(el('span', 'proj-last-title', modelName(m.model)),
      el('span', 'proj-last-sum', int(m.requests) + ' ' + plural(m.requests, 'запрос', 'запроса', 'запросов')));
    const sub = el('div', 'proj-last-sub');
    sub.append(el('span', 'gpt-plan', TASK_WORD[m.type] || m.type));
    const done = m.completed + m.failed;
    if (m.failed) sub.append(el('span', pct(m.failed, done) >= 5 ? 'gpt-bad' : null, 'ошибок ' + pct(m.failed, done) + '%'));
    if (oneDay && m.users) sub.append(el('span', null, int(m.users) + ' ' + plural(m.users, 'человек', 'человека', 'человек')));
    if (m.credits) sub.append(el('span', null, int(m.credits) + ' ' + plural(m.credits, 'кредит', 'кредита', 'кредитов')));
    if (m.cost != null) sub.append(el('span', null, 'себестоимость ' + usd(m.cost)));
    li.append(main, sub);
    return li;
  }

  function models(rep, kit) {
    const { el, int, plural, dayShort } = kit;
    const list = rep.models || [];
    const box = el('section', 'gpt-block');
    const total = list.reduce((a, m) => a + m.requests, 0);
    const failed = list.reduce((a, m) => a + m.failed, 0), done = list.reduce((a, m) => a + m.completed + m.failed, 0);
    const cost = list.reduce((a, m) => a + (m.cost || 0), 0);
    box.append(el('h3', null, 'Модели · ' + int(total) + ' ' + plural(total, 'запрос', 'запроса', 'запросов')));
    if (total) {
      box.append(el('p', 'muted gpt-note', 'Ошибок ' + pct(failed, done) + '% · себестоимость ' + usd(cost)
        + (rep.models_since && rep.models_since > rep.first ? ' · данные по моделям — с ' + dayShort(rep.models_since) : '')));
    }
    const ol = el('ol', 'proj-last');
    const count = Math.min(list.length, opened.models[rep.period] || MODELS_PAGE);
    for (const m of list.slice(0, count)) ol.append(modelRow(m, rep.one_day, kit));
    if (!list.length) ol.append(el('li', 'proj-empty', 'Запросов к моделям за этот период нет'));
    box.append(ol);
    if (count < list.length) {
      box.append(moreButton(kit, Math.min(MODELS_PAGE, list.length - count), () => {
        opened.models[rep.period] = count + MODELS_PAGE;
        box.replaceWith(models(rep, kit));
      }));
    }
    return box;
  }

  /** Блоки GPT для страницы проекта; данных ещё нет — пусто. */
  function blocks(rep, kit, now, person) {
    const out = [];
    const title = kit.title(rep.period);
    if (rep.limits && rep.limits.summary) out.push(summary(rep.limits, title, kit), people(rep.limits, rep.period, kit, now, person));
    if (rep.models) out.push(models(rep, kit));
    return out;
  }

  window.BuddyGptStats = { blocks, modelName, taskLine, freeLine };
})();
