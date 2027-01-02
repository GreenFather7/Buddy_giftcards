/* Стикер анкеты партнёра: Buddy в смокинге со знаком «50%» раздаёт монеты ₽ партнёрам — они летят в телефоны на столе, и доход на
   экранах растёт (вектор). Золотые в нём только монеты. До загрузки и у тех, кто отключил движение, стоит его первый кадр —
   icons/partner.webp. */
(function () {
  'use strict';
  const box = document.getElementById('sticker');
  if (!box || !window.lottie || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const sticker = window.lottie.loadAnimation({
    container: box, renderer: 'svg', loop: true, autoplay: true, path: 'icons/partner.json',
  });
  sticker.addEventListener('DOMLoaded', () => {
    box.classList.add('live');
    if (!window.IntersectionObserver) return;
    // Прокрутили к вопросам — стикер не виден и не тратит силы телефона
    new IntersectionObserver(([view]) => (view.isIntersecting ? sticker.play() : sticker.pause())).observe(box);
  });
})();
