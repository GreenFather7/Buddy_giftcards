/* Покупатель в лицо: аватарка (фото из Telegram или первая буква имени), имя и чат по нику.
   Ник и имя приходят с сервера в поле who; фото — со своего адреса api/avatar (сервер берёт его в Telegram). */
(function () {
  'use strict';

  const TONES = 6;                          // цвета кружков с буквой — по последним цифрам ID
  const NICK_RE = /^[A-Za-z0-9_]{4,32}$/;
  const noPhoto = new Set();                // у кого фото нет: лента перерисовывается часто — не спрашиваем снова

  /** Как назвать покупателя: имя, иначе @ник, иначе ID. */
  function displayName(who, id) {
    if (who && who.name) return who.name;
    if (who && who.username) return '@' + who.username;
    return 'ID ' + id;
  }

  /** Первая буква имени или ника для кружка без фото. */
  function initial(who) {
    const text = ((who && (who.name || who.username)) || '').trim();
    const first = Array.from(text)[0];
    return first ? first.toUpperCase() : '#';
  }

  /** Ссылка на чат — сразу в приложении Telegram (tg://), а не через браузер, как было с t.me.
      Только по нику: по одному ID Telegram чат обычно не открывает. */
  function chatUrl(who) {
    return who && NICK_RE.test(who.username || '') ? 'tg://resolve?domain=' + who.username : null;
  }

  function tone(id) {
    return String(Number(String(id).slice(-2)) % TONES || 0);
  }

  /** Кружок: буква, а поверх — фото, если оно есть. size: '' (в строке), 'lg' (в карточке). */
  function avatar(who, id, size) {
    const box = document.createElement('span');
    box.className = size ? 'ava ava-' + size : 'ava';
    box.setAttribute('aria-hidden', 'true');
    box.dataset.tone = tone(id);
    box.textContent = initial(who);
    const key = String(id);
    if (who && who.username && !noPhoto.has(key)) {
      const img = document.createElement('img');
      img.alt = '';
      img.decoding = 'async';
      img.loading = 'lazy';                                    // фото в дальних строках — когда до них долистали
      img.src = 'api/avatar?id=' + encodeURIComponent(key);
      img.addEventListener('load', () => img.classList.add('ok'));       // фото проявляется плавно поверх буквы
      img.addEventListener('error', () => { noPhoto.add(key); img.remove(); });
      box.append(img);
    }
    return box;
  }

  /** Имя (с аватаркой, если withAvatar); есть ник — это ссылка на чат. Не знаем, кто это, — null. */
  function whoLink(who, id, withAvatar = true) {
    if (!who || !(who.name || who.username)) return null;
    const name = displayName(who, id);
    const url = chatUrl(who);
    const node = document.createElement(url ? 'a' : 'span');
    node.className = 'who';
    if (url) {
      node.href = url;                 // без новой вкладки: иначе телефон сначала открывает браузер
      node.setAttribute('aria-label', 'Написать ' + name + ' в Telegram');
    }
    const text = document.createElement('span');
    text.className = 'who-name';
    text.textContent = name;
    if (withAvatar) node.append(avatar(who, id));
    node.append(text);
    return node;
  }

  window.BuddyPeople = { avatar, whoLink, displayName, initial, chatUrl };
})();
