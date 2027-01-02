/* Утки в анкете партнёра: живой стикер из набора Telegram Ducks (вектор, чёткий на любом экране). До загрузки и у тех,
   кто отключил движение, стоит его первый кадр — icons/duck-pair.webp. */
(function () {
  'use strict';
  const box = document.getElementById('sticker');
  if (!box || !window.lottie || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const ducks = window.lottie.loadAnimation({
    container: box, renderer: 'svg', loop: true, autoplay: true, path: 'icons/duck-pair.json',
    rendererSettings: { viewBoxSize: '28 46 456 422' },   // сам рисунок, без пустых полей стикера
  });
  ducks.addEventListener('DOMLoaded', () => box.classList.add('live'));
})();
