/* Ползунок дохода в анкете партнёра: пузырь с суммой едет за пальцем, наклоняется, цифры прокручиваются, вокруг
   летят золотые искры. Движение и искры — как в нашем GiftFit («Поддержать GiftFit»). */
(function () {
  'use strict';

  const END = 10000;            // делений у дорожки: шкала сжатая, чтобы и 5, и 500 человек ловились пальцем
  const MOST = 1000;            // людей на правом краю
  const FIRST = 100;            // сколько стоит при открытии
  // Заработок с одного покупателя в месяц: в среднем он берёт 300 звёзд (октябрь–декабрь 2026: 279–351 на человека),
  // половина прибыли со 100 звёзд — около 14 ₽.
  const PER_BUYER = 42;
  const KNOB = 28;              // ширина ручки: столько же у дорожки в join.css
  const OVER = 8;               // настолько пузырь у края выходит за дорожку, чтобы хвостик не съезжал с угла
  const INTRO = 1100, CALM = 130, HAPTIC_GAP = 65;   // мс: первый проезд, возврат наклона, пауза между толчками
  const PAD_X = 16, TRACK_Y = 96, HEIGHT = TRACK_Y + KNOB;   // холст искр: поля по бокам и верх дорожки

  const spaced = (number) => String(number).replace(/\B(?=(\d{3})+$)/g, '\u00a0');

  /** Сколько людей в этом месте дорожки: до 100 — по одному, дальше круглыми числами. */
  function buyersAt(position) {
    const exact = Math.pow(MOST, position / END);
    const step = exact < 100 ? 1 : exact < 500 ? 5 : 10;
    return Math.max(1, Math.round(exact / step) * step);
  }
  const positionOf = (buyers) => Math.round(Math.log(buyers) / Math.log(MOST) * END);

  function people(number) {
    const few = number % 10 >= 2 && number % 10 <= 4 && (number % 100 < 12 || number % 100 > 14);
    return spaced(number) + '\u00a0' + (few ? 'человека' : 'человек');
  }
  const verb = (number) => (number % 10 === 1 && number % 100 !== 11 ? 'купит' : 'купят');
  const income = (buyers) => spaced(buyers * PER_BUYER);

  /** Сумма, у которой прокручиваются только изменившиеся цифры. Разряды считаются справа. */
  function roll(box, text, direction) {
    const signs = Array.from(text);
    while (box.children.length > signs.length) box.firstElementChild.remove();
    while (box.children.length < signs.length) box.prepend(document.createElement('span'));
    box.style.setProperty('--way', direction);
    signs.forEach((sign, index) => {
      const place = box.children[index];
      const old = place.dataset.sign;
      if (old === sign) return;
      place.dataset.sign = sign;
      place.className = /\d/.test(sign) ? 'digit' : 'gap';
      const now = document.createElement('span');
      now.textContent = sign;
      place.replaceChildren(now);
      if (place.className !== 'digit' || !/\d/.test(old || '')) return;
      const was = document.createElement('span');
      was.textContent = old;
      was.className = 'was';
      now.className = 'now';
      place.prepend(was);
    });
  }

  /** Четырёхлучевая искра, нарисованная один раз. */
  function glint(color) {
    const image = document.createElement('canvas');
    image.width = image.height = 32;
    const ctx = image.getContext('2d');
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.moveTo(16, 0);
    ctx.bezierCurveTo(17.5, 13.5, 18.5, 14.5, 32, 16);
    ctx.bezierCurveTo(18.5, 17.5, 17.5, 18.5, 16, 32);
    ctx.bezierCurveTo(14.5, 18.5, 13.5, 17.5, 0, 16);
    ctx.bezierCurveTo(13.5, 14.5, 14.5, 13.5, 16, 0);
    ctx.fill();
    return image;
  }

  /** Искры вокруг пузыря и мерцание в закрашенной части дорожки. spot() — где сейчас пузырь. */
  function sparkle(canvas, spot) {
    const ctx = canvas.getContext('2d');
    const gold = glint('#ffb51f'), pale = glint('#fff4bb');
    const streams = Array.from({ length: 96 }, () => ({
      phase: Math.random(), y: Math.random() * KNOB, speed: 130 + Math.random() * 110,
      size: 2.5 + Math.random() * 4, wave: Math.random() * Math.PI * 2,
    }));
    let sparks = [], frame = 0, last = 0, elapsed = 0, due = 0;

    function emit(at, age) {
      const angle = Math.random() * Math.PI * 2;
      const vx = Math.cos(angle) * (12 + Math.random() * 15), vy = Math.sin(angle) * (9 + Math.random() * 14) - 6;
      const x = PAD_X + at.left + at.bubbleWidth / 2 + Math.cos(angle) * at.bubbleWidth * 0.46;
      const y = TRACK_Y - 14 - at.bubbleHeight / 2 + Math.sin(angle) * at.bubbleHeight * 0.5;
      sparks.push({ x: x + vx * age, y: y + vy * age, vx, vy, age, life: 1.2 + Math.random() * 0.7, size: 4.5 + Math.random() * 6 });
    }

    function fillTrack(at) {
      ctx.save();
      ctx.beginPath();
      ctx.moveTo(PAD_X + KNOB / 2, TRACK_Y);
      ctx.arcTo(PAD_X + at.fill, TRACK_Y, PAD_X + at.fill, TRACK_Y + KNOB, KNOB / 2);
      ctx.arcTo(PAD_X + at.fill, TRACK_Y + KNOB, PAD_X, TRACK_Y + KNOB, KNOB / 2);
      ctx.arcTo(PAD_X, TRACK_Y + KNOB, PAD_X, TRACK_Y, KNOB / 2);
      ctx.arcTo(PAD_X, TRACK_Y, PAD_X + at.fill, TRACK_Y, KNOB / 2);
      ctx.closePath();
      ctx.clip();
      for (const s of streams.slice(0, Math.round(at.width / 5))) {
        ctx.globalAlpha = 0.15 + 0.35 * (0.5 + 0.5 * Math.sin(elapsed * 4 + s.wave));
        ctx.drawImage(pale, PAD_X + (s.phase * at.width + elapsed * s.speed) % at.width - s.size / 2,
          TRACK_Y + s.y + Math.sin(elapsed * 2 + s.wave) * 3 - s.size / 2, s.size, s.size);
      }
      ctx.restore();
    }

    function draw(now) {
      frame = requestAnimationFrame(draw);
      if (last && now - last < 1000 / 31) return;                       // 30 кадров в секунду: глазу хватает, батарее легче
      const dt = last ? Math.min((now - last) / 1000, 0.05) : 0;
      const at = spot();
      last = now;
      elapsed += dt;
      if (!at.width) return;
      const width = at.width + PAD_X * 2, ratio = Math.min(window.devicePixelRatio || 1, 2);
      if (canvas.width !== Math.ceil(width * ratio)) {
        canvas.width = Math.ceil(width * ratio);
        canvas.height = HEIGHT * ratio;
      }
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      ctx.clearRect(0, 0, width, HEIGHT);
      if (!sparks.length) for (let i = 0; i < 24; i++) emit(at, Math.random() * 1.1);
      for (due += dt * (at.moving ? 52 : 24); due >= 1; due--) emit(at, 0);
      sparks = sparks.filter((s) => s.age < s.life).slice(-96);         // старые остаются на месте — это и есть хвост
      ctx.save();
      ctx.beginPath();
      ctx.rect(0, 0, width, TRACK_Y - 2);
      ctx.clip();
      for (const s of sparks) {
        s.age += dt;
        s.x += s.vx * dt;
        s.y += s.vy * dt;
        const glow = Math.sin(Math.min(1, s.age / s.life) * Math.PI), size = s.size * (0.65 + 0.35 * glow);
        ctx.globalAlpha = glow * 0.9;
        ctx.drawImage(gold, s.x - size / 2, s.y - size / 2, size, size);
      }
      ctx.restore();
      fillTrack(at);
    }

    return {
      play() { if (!frame) { last = 0; frame = requestAnimationFrame(draw); } },
      stop() { cancelAnimationFrame(frame); frame = 0; },
    };
  }

  /** Запускается сам и не ждёт скрипта Telegram: тот грузится с telegram.org, на первом открытии — секунду-две. */
  function start() {
    const $ = (id) => document.getElementById(id);
    const box = $('income'), range = $('buyers'), bubble = $('bubble');
    const still = window.matchMedia('(prefers-reduced-motion: reduce)');
    const at = { width: 0, left: 0, fill: 0, bubbleWidth: 0, bubbleHeight: 0, moving: false };
    let position = 0, buyers = 0, intro = 0, calm = 0, touched = 0;

    function place() {
      at.width = range.clientWidth;
      at.bubbleWidth = bubble.offsetWidth;
      at.bubbleHeight = bubble.offsetHeight;
      const x = KNOB / 2 + position / END * Math.max(0, at.width - KNOB);
      at.left = Math.max(-OVER, Math.min(x - at.bubbleWidth / 2, at.width - at.bubbleWidth + OVER));
      at.fill = x + KNOB / 2;
      const sizes = { '--knob': x, '--fill': at.fill, '--left': at.left, '--tail': x - at.left };
      for (const name of Object.keys(sizes)) box.style.setProperty(name, sizes[name] + 'px');
    }

    function rest() {
      at.moving = false;
      box.style.setProperty('--tilt', '0deg');
    }

    function move(next, byHand) {
      const delta = next - position;
      position = next;
      range.value = next;
      const now = buyersAt(next);
      if (now !== buyers) {
        buyers = now;
        roll($('money'), income(now), Math.sign(delta) || 1);
        $('verb').textContent = verb(now);
        $('count').textContent = people(now);
        range.setAttribute('aria-valuetext', people(now) + ', вам около ' + income(now) + '\u00a0₽ в месяц');
        const tg = window.Telegram && window.Telegram.WebApp;
        if (byHand && tg && tg.HapticFeedback && performance.now() - touched >= HAPTIC_GAP) {
          touched = performance.now();
          tg.HapticFeedback.impactOccurred('light');
        }
      }
      if (delta && !still.matches) {
        at.moving = true;
        box.style.setProperty('--tilt', Math.sign(delta) * Math.min(9, Math.max(2, Math.abs(delta) / 55)) + 'deg');
        clearTimeout(calm);
        calm = setTimeout(rest, CALM);
      }
      place();
    }

    /** Первый проезд от одного человека до FIRST: видно, что пузырь двигается. Палец его сразу останавливает. */
    function ride() {
      const began = performance.now(), goal = positionOf(FIRST);
      const step = (now) => {
        const part = Math.max(0, Math.min(1, (now - began) / INTRO));
        move(Math.round(goal * (1 - Math.pow(1 - part, 3))), false);
        intro = part < 1 ? requestAnimationFrame(step) : 0;
      };
      intro = requestAnimationFrame(step);
    }

    function stopRide() {
      cancelAnimationFrame(intro);
      intro = 0;
    }

    function keys(event) {
      const way = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[event.key];
      if (!way) return;
      event.preventDefault();
      stopRide();
      let next = position;                                             // ровно на одно число людей вперёд или назад
      while (buyersAt(next) === buyers && next + way >= 0 && next + way <= END) next += way;
      move(next, true);
    }

    const sparks = sparkle($('sparks'), () => at);
    let seen = false;
    move(still.matches ? positionOf(FIRST) : 0, false);
    range.addEventListener('input', () => { const next = Number(range.value); stopRide(); move(next, true); });
    range.addEventListener('pointerdown', stopRide);
    range.addEventListener('keydown', keys);
    new ResizeObserver(place).observe(box);
    new IntersectionObserver((entries) => {                            // спрятан или уехал с экрана — искры не рисуем
      const visible = entries[entries.length - 1].isIntersecting;
      if (visible && !still.matches) sparks.play(); else sparks.stop();
      if (!visible || seen) return;
      seen = true;
      place();
      if (!still.matches) ride();
    }).observe(box);
  }

  window.BuddyIncome = { buyersAt, positionOf, people, verb, income, FIRST, MOST, END };
  if (document.getElementById && document.getElementById('income')) start();
})();
