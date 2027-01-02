/* Стикер анкеты партнёра: утка раздаёт ссылки, другу падают монеты со звездой (набор Utya Duck 2, вектор). До загрузки и у тех,
   кто отключил движение, стоит его первый кадр — icons/partner.webp. */
(function () {
  'use strict';
  const box = document.getElementById('sticker');
  if (!box || !window.lottie || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const sticker = window.lottie.loadAnimation({
    container: box, renderer: 'svg', loop: true, autoplay: true, path: 'icons/partner.json',
  });
  sticker.addEventListener('DOMLoaded', () => box.classList.add('live'));
})();
