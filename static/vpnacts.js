/* VPN на странице проекта: что люди делают (журнал действий входа Green Live, пишется с 21.12.2026) —
   сколько людей и действий за период, что делают чаще и свежие действия (нажатие открывает карточку человека).
   Данные — api/project (dashboard/vpnactions.py); рисование — общими кирпичиками страницы проекта (kit). */
(() => {
  'use strict';

  const LAST_PAGE = 15;
  const opened = {};             // сколько свежих действий раскрыто по периодам — переживает перерисовку страницы

  /** «12 человек · 40 действий · оплатили 3». */
  function summaryLine(a, kit) {
    const { int, plural } = kit;
    const parts = [int(a.people) + ' ' + plural(a.people, 'человек', 'человека', 'человек'),
      int(a.actions) + ' ' + plural(a.actions, 'действие', 'действия', 'действий')];
    if (a.paid) parts.push('оплатили ' + int(a.paid));
    return parts.join(' · ');
  }

  function top(a, kit) {
    const { el, int, plural } = kit;
    const box = el('div', 'gpt-tasks vpn-top');
    box.append(el('p', 'muted gpt-note', 'Что делают чаще — сколько раз и сколько человек'));
    const max = Math.max(1, ...a.top.map((t) => t.count));
    for (const t of a.top) {
      const row = el('div', 'ai-step');
      const track = el('div', 'track');
      const bar = el('i');
      bar.style.width = (t.count / max * 100).toFixed(1) + '%';
      track.append(bar);
      row.append(el('span', 'ai-step-name', t.text), track,
        el('span', 'ai-step-num', int(t.count) + ' ' + plural(t.count, 'раз', 'раза', 'раз') + ' · ' + int(t.people) + ' чел.'));
      box.append(row);
    }
    return box;
  }

  /** Свежее действие: что сделал и где, кто; пометка — пауза после или жалоба. */
  function row(x, kit, now, person) {
    const { el, when, who } = kit;
    const li = el('li', person ? 'tap' : '');
    const name = x.first_name || x.username ? who(x) : 'ID ' + x.telegram_id;
    if (person) {
      const open = el('button', 'proj-row-open');
      open.type = 'button';
      open.setAttribute('aria-label', name + ': ' + x.text + '. Открыть человека');
      open.addEventListener('click', () => person(x.telegram_id, x.first_name || x.username
        ? { name: x.first_name || '', username: x.username || '' } : null));
      li.append(open);
    }
    const main = el('div', 'proj-last-main');
    main.append(el('span', 'proj-last-title', x.text), el('span', 'proj-last-who', name));
    const sub = el('div', 'proj-last-sub');
    sub.append(el('span', null, when(x.ts, now)), el('span', 'proj-nth', x.bot));
    if (x.mark) sub.append(el('span', null, x.mark));
    li.append(main, sub);
    return li;
  }

  function recent(a, period, kit, now, person) {
    const { el } = kit;
    const box = el('section', 'gpt-block');
    box.append(el('h3', null, 'Свежие действия'));
    const ol = el('ol', 'proj-last');
    const count = Math.min(a.last.length, opened[period] || LAST_PAGE);
    for (const x of a.last.slice(0, count)) ol.append(row(x, kit, now, person));
    box.append(ol);
    if (count < a.last.length) {
      const more = el('button', 'btn proj-more', 'Показать ещё');
      more.type = 'button';
      more.addEventListener('click', () => {
        opened[period] = a.last.length;
        box.replaceWith(recent(a, period, kit, now, person));
      });
      box.append(more);
    }
    return box;
  }

  /** Блоки VPN для страницы проекта; журнала ещё нет — пусто. */
  function blocks(rep, kit, now, person) {
    const a = rep.actions;
    if (!a) return [];
    const { el, dayShort } = kit;
    const box = el('section', 'gpt-block');
    box.append(el('h3', null, 'Что делают в VPN · ' + kit.title(rep.period)));
    if (!a.actions) {
      box.append(el('p', 'muted gpt-note', a.since ? 'За этот период действий нет' : 'Журнал действий ещё не пришёл'));
      return [box];
    }
    box.append(el('p', 'gpt-note', summaryLine(a, kit)));
    if (a.top.length) box.append(top(a, kit));
    if (a.since && a.since.slice(0, 10) > rep.first) {
      box.append(el('p', 'muted gpt-note', 'Журнал действий — с ' + dayShort(a.since.slice(0, 10)) + ', ' + a.since.slice(11, 16) + ' МСК'));
    }
    return a.last.length ? [box, recent(a, rep.period, kit, now, person)] : [box];
  }

  window.BuddyVpnActs = { blocks, summaryLine };
})();
