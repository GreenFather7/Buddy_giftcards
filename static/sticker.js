/* Стикер анкеты партнёра: Buddy считает на счётах, вокруг — друзья, на место с «+» приходит новый, с каждого на стол падает
   монета ₽ (вектор). До загрузки и у тех, кто отключил движение, стоит его первый кадр — icons/partner.webp. */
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
