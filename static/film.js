/* Кино в шапке анкеты: Buddy протягивает человеку монеты, и они летят прямо на него. Видео без звука, по кругу.
   Пока не заиграло — и у тех, кто отключил движение, — стоит его первый кадр (icons/partner.webp). */
(function () {
  'use strict';
  const film = document.getElementById('film');
  if (!film || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  let seen = true;
  // Телефон может не дать играть (экономия заряда) — тогда остаётся кадр, это не ошибка
  const play = () => { if (seen && !document.hidden) film.play().catch(() => {}); };
  film.addEventListener('playing', () => film.classList.add('live'), { once: true });
  play();
  document.addEventListener('visibilitychange', play);
  // Прокрутили к вопросам — кино не видно и не тратит силы телефона
  if (window.IntersectionObserver) new IntersectionObserver(([view]) => {
    seen = view.isIntersecting;
    if (seen) play(); else film.pause();
  }).observe(film);
})();
