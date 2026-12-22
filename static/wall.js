/* Живой экран: глобус из точек, «кометы» на каждую оплату (цвет — по проекту), монеты на круглой сумме, график темпа.
   Глобус — украшение: стран в данных бота нет, место попадания кометы выбирается случайно.
   Его можно крутить мышью или пальцем; наклон вверх-вниз мягкий и после отпускания сам возвращается к обычному. */
(() => {
  'use strict';

  const SVGNS = 'http://www.w3.org/2000/svg';
  const RAD = Math.PI / 180;
  const TAU = Math.PI * 2;
  const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)');

  // ---------- настройки ----------
  const DOT_STEP_DEG = 2;            // шаг сетки точек на сфере
  const DOT_FILL = 0.28;             // радиус точки в долях шага
  const VIEW_TILT = 22 * RAD;        // смотрим на 22° северной широты
  const TILT_LIMIT = 40 * RAD;       // дальше глобус не наклоняется: полюс не заваливается к зрителю
  const TILT_RATE = 0.45;            // вверх-вниз шар наклоняется вдвое медленнее, чем крутится вбок
  const TILT_BACK_SECONDS = 1.2;     // отпустили — наклон плавно возвращается к обычному
  const START_LON = 42;              // долгота в центре при открытии
  const TURN_SECONDS = 600;          // полный оборот глобуса
  const SPIN = TAU / TURN_SECONDS;   // собственное вращение, радиан в секунду
  const GLIDE_SECONDS = 1.2;         // за столько затухает бросок рукой
  const PUSH_LIMIT = 7;              // радиан в секунду: сильнее бросок глобус не разгоняет
  const PUSH_SAMPLE_MS = 90;         // скорость броска меряем по последним мгновениям движения
  const TAP_PX = 8;                  // нажатие, а не поворот: сдвиг не больше стольких точек…
  const TAP_MS = 350;                // …и отпустили не позже
  const DOUBLE_TAP_MS = 280;         // столько ждём второго нажатия (двойное выравнивает наклон)
  const GLOBE_FILL = 0.94;           // глобус чуть меньше своего места: остаётся воздух по краям
  const IDLE_FRAME_MS = 1000 / 24;   // без комет хватает 24 кадров в секунду
  const MAX_PIXEL_RATIO = 2;
  const COMET_MS = 1300;
  const COMET_GAP_MS = 320;          // пауза между кометами, если оплат пришло несколько
  const COMET_QUEUE_MAX = 8;
  const COMET_TAIL = 0.26;           // длина хвоста в долях пути
  const HIT_GLOW_MS = 9000;
  const HIT_RING_MS = 900;
  const HIT_LABEL_MS = 3400;
  const HIT_LABEL_IN = 0.1;          // доля времени на появление подписи
  const HIT_LABEL_HOLD = 0.6;        // до этой доли подпись горит в полную силу
  const HIT_MIN_DEPTH = 0.5;         // комета падает ближе к центру видимой стороны
  const HITS_MAX = 160;              // при потоке комет (повтор дня) старые вспышки гаснут раньше
  const STAR_COUNT = 46;
  const GLOW_SPRITE = 64;            // свечение рисуем один раз в маленькую картинку и потом только ставим её
  const COIN_COUNT = 90;
  const COIN_SPRITE = 64;
  const COIN_GRAVITY = 240;          // пикселей в секунду за секунду
  const COIN_SPREAD_MS = 2400;       // монеты сыплются не разом, а в течение этого времени
  const COIN_START_Y = -40;          // монета появляется чуть выше края экрана
  const PARTY_FADE_MS = 600;         // в конце монеты плавно гаснут
  const PARTY_MS = 4600;
  const MILESTONE_MS = 4200;
  const MILESTONE_FADE_MS = 600;
  const PACE_HOURS = 24;
  const DAY_STEPS = 8;               // за день набегает примерно столько круглых сумм
  const DAY_STEP_MIN = 10000;        // ₽: мельче не празднуем
  const TOTAL_STEP = 1000000;        // ₽: круглые суммы за всё время
  const ODO_DELAY_MS = 45;           // каждый следующий разряд счётчика трогается чуть позже

  // Цвет кометы по проекту: звёзды — тёплые, как были; smartAIbot — мятный, VPN — голубой
  // (те же цвета у точек в строке под глобусом — --proj-ai и --proj-vpn в style.css).
  const KINDS = {
    stars: { head: '255, 236, 200', trail: '255, 255, 255', hit: '247, 169, 40', core: '255, 246, 228', ink: '#fff' },
    ai: { head: '61, 220, 151', trail: '170, 245, 210', hit: '61, 220, 151', core: '232, 255, 244', ink: '#a6f2cf' },
    vpn: { head: '92, 200, 255', trail: '180, 228, 255', hit: '92, 200, 255', core: '236, 248, 255', ink: '#b0e4ff' },
    pro: { head: '199, 155, 255', trail: '226, 206, 255', hit: '199, 155, 255', core: '246, 238, 255', ink: '#dcc6ff' },
  };
  const kindOf = (kind) => KINDS[kind] || KINDS.stars;

  const W = {
    space: null, ctx: null, slot: null, grip: null, party: null, pctx: null, milestone: null, sound: null, onTap: null, tapTimer: 0,
    w: 0, h: 0, cx: 0, cy: 0, r: 0, font: 'sans-serif',
    dots: null, stars: [], comets: [], hits: [], pending: 0,
    raf: 0, lastFrame: 0,
    // Взгляд на глобус: yaw — поворот в момент since, tilt — наклон, push — скорость броска рукой.
    view: { yaw: -START_LON * RAD, tilt: VIEW_TILT, since: performance.now(), push: 0 }, grab: null,
    coins: [], coinSprite: null, partyRaf: 0, partyEnd: 0, milestoneTimer: 0, marks: null,
    onScreen: true, watched: false, glows: {}, back: null, ratio: 1,
    tilt: VIEW_TILT,                 // наклон в текущем кадре (пока шар отпущен, он возвращается к обычному)
  };

  // Свечения рисуются один раз на проект и дальше только ставятся.
  function hitGlow(kind) {
    const k = kindOf(kind), key = 'hit:' + kind;
    return W.glows[key] || (W.glows[key] = glowSprite([[0, 'rgba(' + k.core + ', 1)'], [0.35, 'rgba(' + k.hit + ', .5)'], [1, 'rgba(' + k.hit + ', 0)']]));
  }
  function cometGlow(kind) {
    const k = kindOf(kind), key = 'comet:' + kind;
    return W.glows[key] || (W.glows[key] = glowSprite([[0, 'rgba(255, 255, 255, 1)'], [0.3, 'rgba(' + k.head + ', .6)'], [1, 'rgba(' + k.head + ', 0)']]));
  }

  // ---------- суша ----------
  function inPolygon(poly, lon, lat) {
    let inside = false;
    for (let i = 0, j = poly.length - 2; i < poly.length; j = i, i += 2) {
      const xi = poly[i], yi = poly[i + 1], xj = poly[j], yj = poly[j + 1];
      if ((yi > lat) !== (yj > lat) && lon < (xj - xi) * (lat - yi) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
  }

  function boxed(polys) {
    return polys.map((poly) => {
      let w = 180, e = -180, s = 90, n = -90;
      for (let i = 0; i < poly.length; i += 2) {
        w = Math.min(w, poly[i]); e = Math.max(e, poly[i]);
        s = Math.min(s, poly[i + 1]); n = Math.max(n, poly[i + 1]);
      }
      return { poly, w, e, s, n };
    });
  }
  const within = (list, lon, lat) => list.some((b) => lon >= b.w && lon <= b.e && lat >= b.s && lat <= b.n && inPolygon(b.poly, lon, lat));

  let shapes = null;
  function landShapes() {
    if (!shapes) {
      const src = window.BUDDY_LAND || { land: [], seas: [], antarctic: -90 };
      shapes = { land: boxed(src.land), seas: boxed(src.seas), antarctic: src.antarctic };
    }
    return shapes;
  }

  /** Суша ли в этой точке. @param {number} lon долгота, восток — плюс @param {number} lat широта, север — плюс */
  function isLand(lon, lat) {
    const map = landShapes();
    return lat < map.antarctic || (within(map.land, lon, lat) && !within(map.seas, lon, lat));
  }

  // Точки суши на сфере: единичные векторы подряд (x, y, z).
  function buildDots() {
    const out = [];
    for (let lat = -90 + DOT_STEP_DEG / 2; lat < 90; lat += DOT_STEP_DEG) {
      const cosLat = Math.cos(lat * RAD), sinLat = Math.sin(lat * RAD);
      const ring = Math.max(1, Math.round(360 * cosLat / DOT_STEP_DEG));
      for (let k = 0; k < ring; k++) {
        const lon = -180 + (k + 0.5) * 360 / ring;
        if (isLand(lon, lat)) out.push(cosLat * Math.sin(lon * RAD), sinLat, cosLat * Math.cos(lon * RAD));
      }
    }
    return new Float32Array(out);
  }

  // ---------- геометрия ----------
  /** Взгляд на глобус после сдвига указателя на (dx, dy) пикселей: точка под указателем идёт за ним.
   *  @param {{yaw: number, tilt: number}} view @param {number} radius радиус глобуса на экране */
  function dragged(view, dx, dy, radius) {
    return { yaw: view.yaw + dx / radius, tilt: Math.max(-TILT_LIMIT, Math.min(TILT_LIMIT, view.tilt + dy / radius * TILT_RATE)) };
  }

  /** Наклон через seconds секунд после того, как шар отпустили: плавно возвращается к обычному. */
  const tiltBack = (tilt, seconds) => VIEW_TILT + (tilt - VIEW_TILT) * Math.exp(-seconds / TILT_BACK_SECONDS);

  /** Поворот через seconds секунд после того, как глобус отпустили: своё вращение плюс затухающий бросок.
   *  @param {number} push скорость броска, радиан в секунду */
  const glide = (yaw, push, seconds) => yaw + seconds * SPIN + push * GLIDE_SECONDS * (1 - Math.exp(-seconds / GLIDE_SECONDS));

  // Угол считается на любой момент — и чуть вперёд, чтобы комета целилась туда, где точка окажется.
  function angleAt(now) {
    const view = W.view;
    if (W.grab || reduceMotion.matches) return view.yaw;
    return glide(view.yaw, view.push, Math.max(0, now - view.since) / 1000);
  }
  const gliding = (now) => W.view.push !== 0 && now - W.view.since < GLIDE_SECONDS * 5000;
  function tiltAt(now) {
    if (W.grab || reduceMotion.matches) return W.view.tilt;
    return tiltBack(W.view.tilt, Math.max(0, now - W.view.since) / 1000);
  }
  const tilting = (now) => !W.grab && Math.abs(tiltAt(now) - VIEW_TILT) > 0.002;

  // Положение точки суши на экране; depth > 0 — на видимой стороне.
  function project(index, angle) {
    const d = W.dots, i = index * 3;
    const cosA = Math.cos(angle), sinA = Math.sin(angle), cosT = Math.cos(W.tilt), sinT = Math.sin(W.tilt);
    const x = d[i] * cosA + d[i + 2] * sinA, z1 = -d[i] * sinA + d[i + 2] * cosA;
    const y = d[i + 1] * cosT - z1 * sinT;
    return { x: W.cx + W.r * x, y: W.cy - W.r * y, depth: d[i + 1] * sinT + z1 * cosT };
  }

  function measure() {
    if (!W.space) return;
    // В столбик холст — первый экран (style.css); если шар ниже (низкий экран, телефон боком), холст тянем до низа шара.
    const slot = W.slot.getBoundingClientRect();
    const want = Math.ceil(slot.bottom - W.space.getBoundingClientRect().top + slot.height * 0.25) + 'px';
    if (W.space.style.minHeight !== want) W.space.style.minHeight = want;
    const box = W.space.getBoundingClientRect();
    const ratio = Math.min(window.devicePixelRatio || 1, MAX_PIXEL_RATIO);
    W.w = box.width; W.h = box.height; W.ratio = ratio;
    W.space.width = Math.round(box.width * ratio);
    W.space.height = Math.round(box.height * ratio);
    W.ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    W.cx = slot.left - box.left + slot.width / 2;
    W.cy = slot.top - box.top + slot.height / 2;
    W.r = Math.min(slot.width, slot.height) / 2 * GLOBE_FILL;
    W.back = backdrop();
    if (W.grip) W.grip.style.setProperty('--grip', (2 * W.r).toFixed(1) + 'px');
    if (reduceMotion.matches) draw(performance.now());
  }

  // ---------- рисование ----------
  // Шар с ореолом не меняется — рисуем его один раз в отдельную картинку, а в каждом кадре только кладём её целиком.
  function backdrop() {
    if (!W.w || !W.r) return null;
    const canvas = document.createElement('canvas');
    canvas.width = W.space.width; canvas.height = W.space.height;
    const ctx = canvas.getContext('2d');
    if (!ctx) return null;
    ctx.setTransform(W.ratio, 0, 0, W.ratio, 0, 0);
    drawSphere(ctx);
    return canvas;
  }

  function drawStars(ctx, now) {
    ctx.fillStyle = '#fff';
    const inside = W.r * W.r;
    for (const star of W.stars) {
      const dx = star.x * W.w - W.cx, dy = star.y * W.h - W.cy;
      if (dx * dx + dy * dy < inside) continue;               // за шаром звезды не видно
      ctx.globalAlpha = reduceMotion.matches ? 0.18 : 0.08 + 0.24 * (0.5 + 0.5 * Math.sin(now / 1000 * star.speed + star.phase));
      ctx.beginPath();
      ctx.arc(star.x * W.w, star.y * W.h, star.size, 0, TAU);
      ctx.fill();
    }
    ctx.globalAlpha = 1;
  }

  function drawSphere(ctx) {
    const { cx, cy, r } = W;
    const halo = ctx.createRadialGradient(cx, cy, r * 0.96, cx, cy, r * 1.4);
    halo.addColorStop(0, 'rgba(200, 180, 230, .16)');
    halo.addColorStop(1, 'rgba(200, 180, 230, 0)');
    ctx.fillStyle = halo;
    ctx.beginPath(); ctx.arc(cx, cy, r * 1.4, 0, TAU); ctx.fill();

    const body = ctx.createRadialGradient(cx - r * 0.3, cy - r * 0.38, r * 0.1, cx, cy, r);
    body.addColorStop(0, '#1e1a25');
    body.addColorStop(0.7, '#0f0d13');
    body.addColorStop(1, '#08070b');
    ctx.fillStyle = body;
    ctx.beginPath(); ctx.arc(cx, cy, r, 0, TAU); ctx.fill();
    ctx.strokeStyle = 'rgba(255, 255, 255, .14)';
    ctx.lineWidth = 1;
    ctx.stroke();
  }

  const DOT_SHADES = [0.26, 0.5, 0.76, 1];
  function drawLand(ctx, angle) {
    const d = W.dots, { cx, cy, r } = W;
    const cosA = Math.cos(angle), sinA = Math.sin(angle), cosT = Math.cos(W.tilt), sinT = Math.sin(W.tilt);
    const base = r * DOT_STEP_DEG * RAD * DOT_FILL;
    const paths = DOT_SHADES.map(() => new Path2D());
    for (let i = 0; i < d.length; i += 3) {
      const z1 = -d[i] * sinA + d[i + 2] * cosA;
      const depth = d[i + 1] * sinT + z1 * cosT;
      if (depth <= 0) continue;
      const x = cx + r * (d[i] * cosA + d[i + 2] * sinA), y = cy - r * (d[i + 1] * cosT - z1 * sinT);
      const size = Math.max(0.6, base * (0.5 + 0.5 * depth));
      const path = paths[Math.min(DOT_SHADES.length - 1, Math.floor(Math.pow(depth, 1.2) * DOT_SHADES.length))];
      path.moveTo(x + size, y);
      path.arc(x, y, size, 0, TAU);
    }
    ctx.fillStyle = '#f4f1f8';
    paths.forEach((path, i) => { ctx.globalAlpha = DOT_SHADES[i] * 0.92; ctx.fill(path); });
    ctx.globalAlpha = 1;
  }

  function glowSprite(stops) {
    const canvas = document.createElement('canvas'), half = GLOW_SPRITE / 2;
    canvas.width = canvas.height = GLOW_SPRITE;
    const ctx = canvas.getContext('2d');
    const g = ctx.createRadialGradient(half, half, 0, half, half, half);
    stops.forEach(([at, color]) => g.addColorStop(at, color));
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, GLOW_SPRITE, GLOW_SPRITE);
    return canvas;
  }

  // Подпись суммы рисуем один раз в маленькую картинку (обводка + текст) — в кадре её только ставим и гасим.
  function labelSprite(text, size, ink) {
    const canvas = document.createElement('canvas'), ctx = canvas.getContext('2d'), font = '700 ' + size + 'px ' + W.font;
    ctx.font = font;
    const pad = 4, w = Math.ceil(ctx.measureText(text).width) + pad * 2, h = Math.ceil(size * 1.5) + pad * 2, base = pad + Math.ceil(size * 1.1);
    canvas.width = Math.ceil(w * W.ratio); canvas.height = Math.ceil(h * W.ratio);
    ctx.setTransform(W.ratio, 0, 0, W.ratio, 0, 0);
    ctx.font = font;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'alphabetic';
    ctx.lineWidth = 4;
    ctx.lineJoin = 'round';
    ctx.strokeStyle = 'rgba(11, 10, 15, .85)';
    ctx.strokeText(text, w / 2, base);
    ctx.fillStyle = ink || '#fff';
    ctx.fillText(text, w / 2, base);
    return { canvas, w, h, base, size, ratio: W.ratio };
  }

  function drawHits(ctx, now, angle) {
    const { r } = W, glow = r * 0.085, size = Math.max(14, Math.round(r * 0.058));
    for (const hit of W.hits) {
      const age = now - hit.at, p = project(hit.dot, angle);
      if (p.depth <= 0.02 || age < 0 || age >= HIT_GLOW_MS) continue;
      ctx.globalAlpha = Math.pow(1 - age / HIT_GLOW_MS, 1.4);
      ctx.drawImage(hitGlow(hit.kind), p.x - glow, p.y - glow, glow * 2, glow * 2);
      ctx.globalAlpha = 1;
      if (age < HIT_RING_MS) {
        const k = age / HIT_RING_MS;
        ctx.strokeStyle = 'rgba(255, 255, 255, ' + (1 - k) * 0.85 + ')';
        ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.arc(p.x, p.y, r * (0.02 + 0.12 * k), 0, TAU); ctx.stroke();
      }
      if (age < HIT_LABEL_MS && hit.text) {
        const k = age / HIT_LABEL_MS;
        if (!hit.label || hit.label.size !== size || hit.label.ratio !== W.ratio) hit.label = labelSprite(hit.text, size, kindOf(hit.kind).ink);
        const label = hit.label;
        ctx.globalAlpha = k < HIT_LABEL_IN ? k / HIT_LABEL_IN : k < HIT_LABEL_HOLD ? 1 : (1 - k) / (1 - HIT_LABEL_HOLD);
        ctx.drawImage(label.canvas, p.x - label.w / 2, p.y - r * 0.05 - 26 * k - label.base, label.w, label.h);
        ctx.globalAlpha = 1;
      }
    }
  }

  function drawComets(ctx, now, angle) {
    ctx.lineCap = 'round';
    for (const comet of W.comets) {
      const k = Math.min(1, Math.max(0, (now - comet.at) / COMET_MS)), e = Math.pow(k, 1.7);
      const target = project(comet.dot, angle), tint = kindOf(comet.kind).trail;
      const at = (f) => ({ x: comet.fromX + (target.x - comet.fromX) * f, y: comet.fromY + (target.y - comet.fromY) * f });
      const head = at(e), tail = at(Math.max(0, e - COMET_TAIL));
      const trail = ctx.createLinearGradient(tail.x, tail.y, head.x, head.y);
      trail.addColorStop(0, 'rgba(' + tint + ', 0)');
      trail.addColorStop(1, 'rgba(' + tint + ', .95)');
      ctx.strokeStyle = trail;
      ctx.lineWidth = 1.6;
      ctx.beginPath(); ctx.moveTo(tail.x, tail.y); ctx.lineTo(head.x, head.y); ctx.stroke();
      ctx.drawImage(cometGlow(comet.kind), head.x - 8, head.y - 8, 16, 16);
    }
  }

  function draw(now) {
    const ctx = W.ctx;
    if (!ctx || !W.w || !W.r) return;
    const angle = angleAt(now);
    W.tilt = tiltAt(now);
    if (W.back) {
      ctx.globalCompositeOperation = 'copy';                  // одним проходом: стереть прошлый кадр и положить шар
      ctx.drawImage(W.back, 0, 0, W.w, W.h);
      ctx.globalCompositeOperation = 'source-over';
    } else {
      ctx.clearRect(0, 0, W.w, W.h);
      drawSphere(ctx);
    }
    drawStars(ctx, now);
    if (W.dots) drawLand(ctx, angle);
    if (W.dots) drawHits(ctx, now, angle);
    if (W.dots) drawComets(ctx, now, angle);
  }

  // ---------- кадры ----------
  function step(now) {
    for (const comet of W.comets) {
      if (now - comet.at < COMET_MS) continue;
      W.hits.push({ dot: comet.dot, at: now, text: comet.text, kind: comet.kind });
      if (W.sound) W.sound.coin(comet.text);                 // комета долетела — звенит монета
    }
    W.comets = W.comets.filter((comet) => now - comet.at < COMET_MS);
    W.hits = W.hits.filter((hit) => now - hit.at < HIT_GLOW_MS).slice(-HITS_MAX);
  }

  function frame(now) {
    W.raf = 0;
    if (document.hidden || reduceMotion.matches) return;
    W.raf = requestAnimationFrame(frame);
    const busy = W.comets.length > 0 || !!W.grab || gliding(now) || tilting(now) || W.hits.some((hit) => now - hit.at < HIT_LABEL_MS);
    if (busy || now - W.lastFrame >= IDLE_FRAME_MS) {
      W.lastFrame = now;
      step(now);
      // Глобус за краем экрана (листают ленту) или раздел скрыт — не рисуем; кометы всё равно долетают и звенят.
      if (W.watched ? W.onScreen : W.space.offsetParent !== null) draw(now);
    }
  }
  function run() {
    if (!W.raf && W.ctx && !document.hidden && !reduceMotion.matches) W.raf = requestAnimationFrame(frame);
  }

  // ---------- комета на оплату ----------
  function pickDot(angle) {
    const count = W.dots.length / 3;
    let fallback = -1;
    for (let tries = 0; tries < 80; tries++) {
      const index = Math.floor(Math.random() * count);
      const depth = project(index, angle).depth;
      if (depth > HIT_MIN_DEPTH) return index;
      if (depth > 0.1) fallback = index;
    }
    return fallback;
  }

  function launch(text, kind) {
    if (!W.dots || !W.dots.length || !W.r || document.hidden || reduceMotion.matches) return;
    const now = performance.now();
    const dot = pickDot(angleAt(now + COMET_MS));
    if (dot < 0) return;
    const from = (-160 + Math.random() * 140) * RAD, far = W.r * (1.9 + Math.random() * 0.9);
    W.comets.push({ dot, at: now, text, kind: kind || 'stars', fromX: W.cx + Math.cos(from) * far, fromY: W.cy + Math.sin(from) * far });
    run();
  }

  /** Показать оплату: комета летит к глобусу, в месте попадания вспыхивает подпись.
   *  @param {string} text @param {string=} kind проект: stars (по умолчанию), ai или vpn — от него цвет кометы */
  function hit(text, kind) {
    if (!W.ctx || reduceMotion.matches || W.pending >= COMET_QUEUE_MAX) return;
    setTimeout(() => { W.pending = Math.max(0, W.pending - 1); launch(text, kind); }, W.pending * COMET_GAP_MS);
    W.pending += 1;
  }

  /** Комета сразу, без очереди — для повтора дня, где оплаты идут потоком. @param {string} text подпись или '' */
  function shoot(text) {
    if (W.ctx) launch(text);
  }

  // ---------- глобус можно крутить мышью или пальцем ----------
  function overGlobe(event) {
    const box = W.space.getBoundingClientRect();
    return W.r > 0 && Math.hypot(event.clientX - box.left - W.cx, event.clientY - box.top - W.cy) <= W.r;
  }
  function redraw(now) {
    if (reduceMotion.matches) draw(now); else run();
  }

  // Нажатие (не поворот): палец почти не сдвинулся и сразу отпущен.
  function tapped(start, end) {
    return Math.hypot(end.x - start.x, end.y - start.y) <= TAP_PX && end.at - start.at <= TAP_MS;
  }

  function grabStart(event) {
    if (W.grab || event.button > 0 || !overGlobe(event)) return;   // один палец или основная кнопка мыши, и только по самому шару
    const now = performance.now(), yaw = angleAt(now);
    // Второе нажатие подряд — это двойное (оно выравнивает наклон), а не два звездопада.
    const double = !!W.tapTimer;
    if (double) { clearTimeout(W.tapTimer); W.tapTimer = 0; }
    W.view = { yaw, tilt: tiltAt(now), since: now, push: 0 };       // взяли, пока наклон возвращался, — держим как есть
    W.grab = { id: event.pointerId, x: event.clientX, y: event.clientY, trail: [{ at: now, yaw }],
      start: { x: event.clientX, y: event.clientY, at: now }, double };
    W.slot.setPointerCapture(event.pointerId);
    W.slot.classList.add('grabbing');
    event.preventDefault();                                   // иначе мышь начнёт выделять текст рядом
  }

  function grabMove(event) {
    const grab = W.grab;
    if (!grab) { W.slot.classList.toggle('can-grab', overGlobe(event)); return; }
    if (event.pointerId !== grab.id) return;
    if (event.pointerType === 'mouse' && event.buttons === 0) { grabEnd(event); return; }   // кнопку отпустили за окном
    const now = performance.now();
    const view = dragged(W.view, event.clientX - grab.x, event.clientY - grab.y, W.r);
    const recent = grab.trail.filter((point) => now - point.at <= PUSH_SAMPLE_MS);
    W.view = { yaw: view.yaw, tilt: view.tilt, since: now, push: 0 };
    W.grab = { ...grab, x: event.clientX, y: event.clientY,
      trail: (recent.length ? recent : grab.trail.slice(-1)).concat({ at: now, yaw: view.yaw }) };
    redraw(now);
  }

  function grabEnd(event) {
    const grab = W.grab;
    if (!grab || event.pointerId !== grab.id) return;
    const now = performance.now(), from = grab.trail[0], seconds = (now - from.at) / 1000;
    // Бросок: глобус докручивается со скоростью последних мгновений. Держали на месте — стоит.
    const thrown = event.type === 'pointerup' && !reduceMotion.matches && seconds > 0.01 && seconds < PUSH_SAMPLE_MS * 3 / 1000;
    const push = thrown ? Math.max(-PUSH_LIMIT, Math.min(PUSH_LIMIT, (W.view.yaw - from.yaw) / seconds)) : 0;
    W.grab = null;
    W.view = { yaw: W.view.yaw, tilt: W.view.tilt, since: now, push };
    W.slot.classList.remove('grabbing');
    redraw(now);
    // Просто нажали на шар — ждём чуть-чуть: не второе ли это нажатие, и тогда отдаём нажатие странице.
    if (event.type === 'pointerup' && W.onTap && !grab.double && tapped(grab.start, { x: event.clientX, y: event.clientY, at: now })) {
      W.tapTimer = setTimeout(() => { W.tapTimer = 0; W.onTap(); }, DOUBLE_TAP_MS);
    }
  }

  function resetTilt(event) {
    if (!overGlobe(event)) return;
    const now = performance.now();
    W.view = { yaw: angleAt(now), tilt: VIEW_TILT, since: now, push: 0 };
    redraw(now);
  }

  function listenDrag() {
    const slot = W.slot;
    slot.addEventListener('pointerdown', grabStart);
    slot.addEventListener('pointermove', grabMove);
    slot.addEventListener('pointerup', grabEnd);
    slot.addEventListener('pointercancel', grabEnd);
    slot.addEventListener('lostpointercapture', grabEnd);    // жест забрала система — глобус не остаётся «в руке»
    slot.addEventListener('pointerleave', () => { if (!W.grab) slot.classList.remove('can-grab'); });
    slot.addEventListener('dblclick', resetTilt);
    // Встроенный браузер Telegram понимает движение пальцем вбок как «назад в чат» и уводит страницу в сторону.
    // Палец на шаре (или уже крутит его) — касание целиком наше: не отдаём его ни прокрутке, ни жестам браузера.
    const hold = (event) => {
      if (W.grab || (event.touches.length === 1 && overGlobe(event.touches[0]))) event.preventDefault();
    };
    slot.addEventListener('touchstart', hold, { passive: false });
    slot.addEventListener('touchmove', hold, { passive: false });
  }

  // ---------- праздник на круглой сумме ----------
  function coinSprite() {
    const size = COIN_SPRITE, half = size / 2;
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = size;
    const ctx = canvas.getContext('2d');
    const gold = ctx.createRadialGradient(half * 0.7, half * 0.6, 2, half, half, half);
    gold.addColorStop(0, '#fff0b8');
    gold.addColorStop(0.55, '#f7a928');
    gold.addColorStop(1, '#b9690c');
    ctx.fillStyle = gold;
    ctx.beginPath(); ctx.arc(half, half, half - 1, 0, TAU); ctx.fill();
    ctx.strokeStyle = 'rgba(122, 62, 0, .55)';
    ctx.lineWidth = 3;
    ctx.beginPath(); ctx.arc(half, half, half - 7, 0, TAU); ctx.stroke();
    ctx.fillStyle = 'rgba(112, 56, 0, .9)';
    ctx.font = '800 ' + Math.round(size * 0.5) + 'px ' + W.font;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText('₽', half, half + 2);
    return canvas;
  }

  // Положение монеты считаем от времени её появления: редкие кадры не замедляют падение.
  function partyFrame(now) {
    const ctx = W.pctx;
    ctx.clearRect(0, 0, window.innerWidth, window.innerHeight);
    if (now >= W.partyEnd || document.hidden) {
      W.coins = [];
      W.party.hidden = true;
      W.partyRaf = 0;
      return;
    }
    ctx.globalAlpha = Math.min(1, (W.partyEnd - now) / PARTY_FADE_MS);
    for (const coin of W.coins) {
      const t = (now - coin.at) / 1000;
      if (t < 0) continue;
      const y = COIN_START_Y + coin.vy * t + COIN_GRAVITY * t * t / 2;
      const flat = Math.max(0.08, Math.abs(Math.cos(coin.spin + coin.turn * t)));
      ctx.drawImage(W.coinSprite, coin.x + coin.vx * t - coin.size * flat / 2, y - coin.size / 2, coin.size * flat, coin.size);
    }
    ctx.globalAlpha = 1;
    W.partyRaf = requestAnimationFrame(partyFrame);
  }

  function startParty() {
    if (!W.party) return;
    const ratio = Math.min(window.devicePixelRatio || 1, MAX_PIXEL_RATIO);
    const width = window.innerWidth, start = performance.now();
    W.party.hidden = false;
    W.party.width = Math.round(width * ratio);
    W.party.height = Math.round(window.innerHeight * ratio);
    W.pctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    if (!W.coinSprite) W.coinSprite = coinSprite();
    W.coins = Array.from({ length: COIN_COUNT }, () => ({
      at: start + Math.random() * COIN_SPREAD_MS, x: Math.random() * width,
      vx: (Math.random() - 0.5) * 90, vy: 260 + Math.random() * 300,
      size: 16 + Math.random() * 26, spin: Math.random() * TAU, turn: 3 + Math.random() * 7,
    }));
    W.partyEnd = start + PARTY_MS;
    if (!W.partyRaf) W.partyRaf = requestAnimationFrame(partyFrame);
  }

  /** Круглая сумма на весь экран и дождь из монет. @param {string} amount @param {string} label */
  function celebrate(amount, label) {
    const box = W.milestone;
    if (!box) return;
    box.hidden = false;                                     // сначала показать, потом вписать — так текст прочтёт экранный диктор
    box.querySelector('.milestone-label').textContent = label;
    box.querySelector('.milestone-num').textContent = amount;
    void box.offsetWidth;                                   // чтобы появление сыграло заново
    box.classList.add('show');
    clearTimeout(W.milestoneTimer);
    W.milestoneTimer = setTimeout(() => {
      box.classList.remove('show');
      W.milestoneTimer = setTimeout(() => { box.hidden = true; }, MILESTONE_FADE_MS);
    }, MILESTONE_MS);
    if (!reduceMotion.matches) startParty();
    if (W.sound) W.sound.fanfare();
  }

  // ---------- большой счётчик: каждая цифра — барабан, который прокручивается до нужной ----------
  const NF = new Intl.NumberFormat('ru-RU');
  const money = (n) => NF.format(Math.round(n || 0)) + ' ₽';
  const ODO = new WeakMap();

  function span(cls, text) {
    const node = document.createElement('span');
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }
  function drum() {
    const cell = span('odo-digit'), strip = span('odo-strip');
    for (const digit of '0123456789') strip.append(span('', digit));
    cell.append(strip);
    return cell;
  }

  /** @param {HTMLElement} node @param {number} value сумма в рублях */
  function odometer(node, value) {
    const chars = Array.from(NF.format(Math.round(value || 0))).reverse();   // справа налево: разряды стоят на месте
    node.setAttribute('role', 'img');
    node.setAttribute('aria-label', money(value));
    let odo = ODO.get(node);
    if (!odo) {
      odo = { cells: [], cur: span('odo-cur', '₽') };
      node.replaceChildren(odo.cur);
      ODO.set(node, odo);
    }
    const cells = odo.cells;
    chars.forEach((ch, i) => {
      const digit = ch >= '0' && ch <= '9';
      let cell = cells[i];
      if (!cell || cell.digit !== digit) {
        const el = digit ? drum() : span('odo-sep');
        if (cell) cell.el.replaceWith(el); else node.insertBefore(el, i ? cells[i - 1].el : odo.cur);
        cell = cells[i] = { el, digit, strip: digit ? el.firstChild : null };
        if (digit) cell.strip.style.transitionDelay = Math.min(i, 10) * ODO_DELAY_MS + 'ms';
      }
      if (digit) {
        void cell.strip.offsetHeight;                          // зафиксировать старое положение, чтобы прокрутка была видна
        cell.strip.style.transform = 'translateY(' + (-Number(ch)) + 'em)';
      }
    });
    while (cells.length > chars.length) cells.pop().el.remove();
  }

  // ---------- круглые суммы ----------
  function niceStep(raw) {
    const pow = Math.pow(10, Math.floor(Math.log10(raw))), lead = raw / pow;
    return (lead < 1.5 ? 1 : lead < 3.5 ? 2 : lead < 7.5 ? 5 : 10) * pow;
  }

  /** Шаг круглых сумм за день — от вчерашнего итога. @param {number} yesterday выручка за вчера, ₽ */
  const dayStep = (yesterday) => Math.max(DAY_STEP_MIN, niceStep(Math.max(1, yesterday) / DAY_STEPS));

  /** Следит за выручкой и празднует, когда она переходит круглую сумму.
   *  @param {{day: string, today: number, yesterday: number, total: number}} sums */
  function watch(sums) {
    const prev = W.marks, sameDay = !!prev && prev.day === sums.day;
    const step = sameDay ? prev.step : dayStep(sums.yesterday);     // шаг держится весь день, даже если вчерашний итог уточнился
    const today = Math.floor(sums.today / step), total = Math.floor(sums.total / TOTAL_STEP);
    W.marks = { day: sums.day, step, today: sameDay ? Math.max(prev.today, today) : today, total: prev ? Math.max(prev.total, total) : total };
    if (!prev || document.hidden) return;
    if (total > prev.total) celebrate(money(total * TOTAL_STEP), 'Выручка за всё время');
    else if (sameDay && today > prev.today) celebrate(money(today * step), 'Выручка за сегодня');
  }

  // ---------- график темпа: сегодня против вчера и того же дня прошлой недели ----------
  function svg(tag, attrs, text) {
    const node = document.createElementNS(SVGNS, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    if (text != null) node.textContent = text;
    return node;
  }

  /** Накопленная выручка по часам.
   *  @param {HTMLElement} host
   *  @param {{today: number[], yesterday: number[], week: ?number[], hour: number, label: string}} data
   *    hour — сколько часов суток прошло; week — тот же день неделю назад (нет истории — null, линии нет) */
  function pace(host, data) {
    const width = 320, height = 104, left = 4, right = 316, top = 8, bottom = 78;
    const hours = (list) => Array.from({ length: PACE_HOURS }, (unused, i) => Number(list && list[i]) || 0);
    const today = hours(data.today), yesterday = hours(data.yesterday), week = data.week ? hours(data.week) : null;
    const total = (list) => list.reduce((sum, v) => sum + v, 0);
    const top24 = Math.max(1, total(yesterday), total(today), week ? total(week) : 0) * 1.08;
    const px = (hour) => left + (right - left) * hour / PACE_HOURS;
    const py = (value) => bottom - (bottom - top) * value / top24;
    const point = (hour, value) => px(hour).toFixed(1) + ',' + py(value).toFixed(1);

    const wholeDay = (list) => {
      let grown = 0;
      return 'M' + [point(0, 0)].concat(list.map((v, h) => point(h + 1, grown += v))).join('L');
    };
    const fullHours = Math.min(PACE_HOURS, Math.floor(data.hour));
    let sum = 0;
    const now = [point(0, 0)];
    for (let h = 0; h < fullHours; h++) now.push(point(h + 1, sum += today[h]));
    const reached = total(today), nowX = px(Math.min(PACE_HOURS, Math.max(data.hour, fullHours)));
    now.push(nowX.toFixed(1) + ',' + py(reached).toFixed(1));

    const root = svg('svg', { viewBox: '0 0 ' + width + ' ' + height, role: 'img', 'aria-label': data.label });
    root.append(
      svg('line', { class: 'pace-base', x1: left, x2: right, y1: bottom, y2: bottom }),
      ...(week ? [svg('path', { class: 'pace-week', d: wholeDay(week) })] : []),
      svg('path', { class: 'pace-prev', d: wholeDay(yesterday) }),
      svg('path', { class: 'pace-area', d: 'M' + now.join('L') + 'L' + nowX.toFixed(1) + ',' + bottom + 'L' + left + ',' + bottom + 'Z' }),
      svg('path', { class: 'pace-now', d: 'M' + now.join('L') }),
      svg('circle', { class: 'pace-halo', cx: nowX.toFixed(1), cy: py(reached).toFixed(1), r: 7 }),
      svg('circle', { class: 'pace-dot', cx: nowX.toFixed(1), cy: py(reached).toFixed(1), r: 3.4 }));
    [[0, 'start'], [6, 'middle'], [12, 'middle'], [18, 'middle'], [24, 'end']].forEach(([hour, anchor]) => {
      root.append(svg('text', { x: px(hour), y: height - 6, 'text-anchor': anchor }, String(hour).padStart(2, '0') + ':00'));
    });
    host.replaceChildren(root);
  }

  // ---------- запуск ----------
  /** @param {{space: HTMLCanvasElement, slot: HTMLElement, party: HTMLCanvasElement, milestone: HTMLElement,
   *           sound: ?{coin: function(string), fanfare: function()}}} nodes */
  function mount(nodes) {
    W.space = nodes.space; W.slot = nodes.slot; W.party = nodes.party; W.milestone = nodes.milestone;
    W.sound = nodes.sound || null;
    W.onTap = nodes.onTap || null;                            // нажатие на шар (на главном экране — звездопад)
    W.ctx = W.space.getContext('2d');
    W.pctx = W.party.getContext('2d');
    if (!W.ctx || !W.pctx) { W.ctx = null; return; }        // без canvas остаётся экран без глобуса
    // Круг ровно по шару: палец на нём крутит глобус и не листает страницу (touch-action в style.css).
    W.grip = document.createElement('div');
    W.grip.className = 'globe-grip';
    W.slot.append(W.grip);
    W.font = getComputedStyle(document.body).fontFamily;
    W.stars = Array.from({ length: STAR_COUNT }, () => ({
      x: Math.random(), y: Math.random(), size: 0.5 + Math.random() * 0.9, speed: 0.4 + Math.random() * 1.3, phase: Math.random() * TAU,
    }));
    measure();
    listenDrag();
    if ('IntersectionObserver' in window) {
      W.watched = true;
      new IntersectionObserver((entries) => {
        W.onScreen = entries[entries.length - 1].isIntersecting;
        if (W.onScreen) draw(performance.now());               // вернулись к глобусу — сразу свежий кадр
      }).observe(W.space);
    }
    if ('ResizeObserver' in window) {
      const watch = new ResizeObserver(measure);
      watch.observe(W.space);
      watch.observe(W.slot);
    }
    window.addEventListener('resize', measure);
    document.addEventListener('visibilitychange', run);
    reduceMotion.addEventListener('change', () => { measure(); run(); });
    // Точки суши считаем после первого кадра, чтобы страница открылась без задержки.
    setTimeout(() => { W.dots = buildDots(); if (reduceMotion.matches) draw(performance.now()); }, 0);
    run();
  }

  window.BuddyWall = { mount, hit, shoot, celebrate, pace, odometer, watch, isLand, dayStep, dragged, glide, tapped, tiltBack };
})();
