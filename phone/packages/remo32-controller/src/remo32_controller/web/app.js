"use strict";
/* JustDay — телефонный интерфейс.
 *
 * Без сборщика и без фреймворка, одним файлом: страница должна открываться
 * мгновенно на плохой мобильной связи, а править её должно быть можно
 * текстовым редактором. Один файл — ещё и потому, что версия статики
 * подставляется в адрес при выдаче страницы; у отдельных модулей адреса
 * пришлось бы версионировать по одному, и первый же пропущенный дал бы
 * браузеру выполнять старый код рядом с новым.
 *
 * Главный экран — пульт. Это пульт от компьютера, а не панель мониторинга:
 * чаще всего нужно нажать кнопку, а не посмотреть загрузку процессора.
 * Поэтому кнопки крупные и первыми, а характеристики — отдельной вкладкой.
 */

/* ========================================================== мелочи ===== */

const el = (id) => document.getElementById(id);

const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );

const STATE_LABEL = {
  online: "онлайн",
  offline: "выключен",
  unknown: "неизвестно",
  connecting: "подключается",
  error: "ошибка",
};

const fmtBytes = (bytes) => {
  if (bytes == null) return "—";
  const units = ["Б", "КБ", "МБ", "ГБ", "ТБ"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value < 10 && unit > 0 ? 1 : 0)} ${units[unit]}`;
};

const fmtUptime = (seconds) => {
  if (seconds == null) return "—";
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  if (d) return `${d} д ${h} ч`;
  if (h) return `${h} ч ${m} мин`;
  return `${m} мин`;
};

/* Отклик под пальцем. В приложении — системный щелчок через мост (в WebView
   navigator.vibrate молчит), в браузере — обычная вибрация. Массив — «не вышло»,
   короткое число — лёгкий тик (листание, таббар), остальное — нажатие. Два
   отклика подряд (общий на кнопку и свой у действия) сливаются в один. */
let buzzAt = 0;
function buzz(pattern = 8) {
  const now = performance.now();
  if (now - buzzAt < 60) return;
  buzzAt = now;
  const kind = Array.isArray(pattern) ? "reject" : pattern <= 6 ? "tick" : "tap";
  if (window.Haptics) window.Haptics.tap(kind);
  else navigator.vibrate?.(pattern);
}
// Вибрация везде (его просьба 02.01): любая кнопка, ссылка и вкладка отвечают пальцу.
document.addEventListener("pointerdown", (event) => {
  if (event.target.closest?.("button:not([disabled]), a[href], .tab, label.btn, summary, input[type=checkbox]")) buzz(6);
}, { passive: true, capture: true });

/* ============================================ настройки этого телефона ==

   Избранное и выбранный компьютер — свойства устройства, а не системы: у
   телефона и планшета наборы разные. Поэтому localStorage, а не конфиг.
   Любое обращение обёрнуто: в приватном режиме сам доступ бросает
   исключение, и падать из-за этого интерфейс не должен. */

const store = {
  get(key, fallback = null) {
    try {
      const value = localStorage.getItem(key);
      return value === null ? fallback : value;
    } catch {
      return fallback;
    }
  },
  set(key, value) {
    try {
      localStorage.setItem(key, value);
    } catch {
      /* приватный режим — переживём */
    }
  },
  json(key, fallback) {
    try {
      const value = JSON.parse(this.get(key, "null"));
      return value ?? fallback;
    } catch {
      return fallback;
    }
  },
  setJson(key, value) {
    this.set(key, JSON.stringify(value));
  },
};

const KEY_FAV = "remo32.favorites";
const KEY_PC = "remo32.pc";
const KEY_ROUTE = "remo32.route";

/* ============================================================== сеть ==== */

async function api(path, options = {}) {
  // raw — тело уходит как есть (запись голоса). Всё остальное — JSON.
  const { raw = false, ...rest } = options;
  let response;
  try {
    response = await fetch(path, {
      credentials: "same-origin",
      headers: raw ? { "Content-Type": "application/octet-stream" } : { "Content-Type": "application/json" },
      ...rest,
    });
  } catch (cause) {
    // Компьютера нет в сети — это не поломка приложения, а обычное его
    // состояние: оно должно остаться рабочим и сказать об этом словами.
    const error = new Error("компьютер не в сети");
    error.offline = true;
    error.cause = cause;
    throw error;
  }

  let body = null;
  try {
    body = await response.json();
  } catch {
    throw new Error(`сервер вернул не JSON (HTTP ${response.status})`);
  }

  if (response.status === 401) {
    showLogin();
    throw new Error("требуется вход");
  }
  if (!body.ok) {
    const error = new Error(body.error?.message || `HTTP ${response.status}`);
    error.code = body.error?.code;
    error.requestId = body.request_id;
    throw error;
  }
  return body.data;
}

/* ========================================================= состояние ==== */

const state = {
  pcs: [],
  schedules: [],
  auth: null,
  form: { open: false, editId: null },
  approvals: [],         // чего компьютер ждёт от нас прямо сейчас
  approvalsEnabled: false,
  justday: null,         // ассистент на активном ПК: чем занят, что играет
  justdayAnswer: "",     // последний ответ — он же и есть весь разговор на телефоне
  justdayHeard: "",      // что он расслышал в надиктованном: без этого непонятно, чему он ответил
  editor: null,          // состояние редактора кнопок текущего ПК
  buttonForm: null,      // черновик формы: null — форма закрыта
  sliding: false,        // палец ведёт ползунок: перерисовка увела бы ручку из-под него
  rendering: false,
  online: true,          // отвечает ли контроллер
  syncedAt: 0,           // когда в последний раз получили настоящие данные
  plans: null,           // планы из Obsidian на активном ПК
  day: null,             // распорядок дня: что сейчас, что дальше, уровни
  inbox: null,           // поручения, переданные ассистенту, и его ответы
  files: { path: "", listing: null, error: "" },   // где мы в файлах компьютера
};

/* ================================================= жизнь без сети ======= */

const KEY_CACHE = "remo32.cache";
const KEY_OUTBOX = "remo32.outbox";

/* Последний увиденный состав: с ним приложение открывается и в дороге —
   видно, какие есть компьютеры, кнопки и планы, просто ничего не нажимается. */
function rememberState() {
  store.setJson(KEY_CACHE, {
    at: Date.now(),
    pcs: state.pcs.map((pc) => ({ ...pc, state: "unknown" })),
    plans: state.plans,
    day: state.day,
  });
}

function restoreState() {
  const saved = store.json(KEY_CACHE, null);
  if (!saved) return;
  if (!state.pcs.length) state.pcs = saved.pcs || [];
  if (!state.plans) state.plans = saved.plans || null;
  if (!state.day) state.day = saved.day || null;
  state.syncedAt = saved.at || 0;
}

const outbox = () => store.json(KEY_OUTBOX, []);

/* Записи голоса ждут связи в IndexedDB: в localStorage двоичное не положишь,
   а минута речи весит под мегабайт. Здесь только то, что ещё не доставлено, —
   отданное удаляется сразу. */
const VOICE_DB = "remo32-voice";

function voiceStore(mode) {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(VOICE_DB, 1);
    request.onupgradeneeded = () => request.result.createObjectStore("clips", { keyPath: "id" });
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      resolve(db.transaction("clips", mode).objectStore("clips"));
    };
  });
}

const dbDone = (request) => new Promise((resolve, reject) => {
  request.onsuccess = () => resolve(request.result);
  request.onerror = () => reject(request.error);
});

async function keepVoice(blob, suffix, seconds, pcId) {
  try {
    const clips = await voiceStore("readwrite");
    const id = `${Date.now()}`;
    await dbDone(clips.add({ id, blob, suffix, seconds, pc: pcId || "", at: Date.now() / 1000 }));
    // В общей очереди запись видна строкой, чтобы карточка «ждут отправки»
    // показывала и голос тоже.
    const items = outbox();
    items.push({ id, voice: true, seconds, text: `голосом, ${dictClock(Math.round(seconds))}`,
      pc: pcId || "", at: Date.now() / 1000 });
    store.setJson(KEY_OUTBOX, items.slice(-50));
    return true;
  } catch (error) {
    console.warn("[remo32] запись не сохранилась:", error);
    return false;
  }
}

async function takeVoice(id) {
  try {
    const clips = await voiceStore("readonly");
    return await dbDone(clips.get(id));
  } catch {
    return null;
  }
}

async function forgetVoice(id) {
  try {
    const clips = await voiceStore("readwrite");
    await dbDone(clips.delete(id));
  } catch {
    /* нечего удалять — и хорошо */
  }
}

/* Сообщение, оставленное без связи. Уйдёт при первой встрече с компьютером —
   ассистент прочитает его сам и доложит, когда проснётся. */
function queueMessage(text, pcId) {
  const items = outbox();
  items.push({ id: `${Date.now()}-${items.length}`, text, pc: pcId || "", at: Date.now() / 1000 });
  store.setJson(KEY_OUTBOX, items.slice(-50));
}

function dropMessage(id) {
  const item = outbox().find((entry) => entry.id === id);
  if (item?.voice) forgetVoice(id);
  store.setJson(KEY_OUTBOX, outbox().filter((entry) => entry.id !== id));
}

/* Отдаём накопившееся. Что не ушло — остаётся в очереди: лучше передать
   позже, чем потерять. */
async function flushOutbox(pcId) {
  const items = outbox();
  if (!items.length || !pcId) return 0;
  let sent = 0;
  for (const item of items) {
    try {
      if (item.voice) {
        const clip = await takeVoice(item.id);
        if (!clip) {  // запись потерялась (чистка данных) — строку тоже убираем
          dropMessage(item.id);
          continue;
        }
        const query = `suffix=${encodeURIComponent(clip.suffix)}&inbox=true&created=${clip.at}`;
        await api(`/api/pcs/${encodeURIComponent(pcId)}/justday/dictate?${query}`,
          { method: "POST", body: clip.blob, raw: true });
        await forgetVoice(item.id);
      } else {
        await api(`/api/pcs/${encodeURIComponent(pcId)}/justday/inbox`,
          { method: "POST", body: JSON.stringify({ text: item.text, created: item.at }) });
      }
      dropMessage(item.id);
      sent += 1;
    } catch (error) {
      if (error.offline) break;
      if (item.voice) await forgetVoice(item.id);
      dropMessage(item.id);  // компьютер ответил «не возьму» — второй раз не поможет
    }
  }
  if (sent) toast(`Передал ассистенту: ${sent === 1 ? "сообщение" : `${sent} сообщения`}`, "ok");
  return sent;
}

const ago = (seconds) => {
  const m = Math.round(seconds / 60);
  if (m < 1) return "только что";
  if (m < 60) return `${m} мин назад`;
  const h = Math.round(m / 60);
  return h < 24 ? `${h} ч назад` : `${Math.round(h / 24)} дн назад`;
};

/* Компьютер, которым сейчас управляет пульт. Если сохранённый исчез из
   конфигурации — берём первый живой, а не показываем пустоту. */
function activePc() {
  const saved = store.get(KEY_PC);
  return (
    state.pcs.find((p) => p.id === saved) ||
    state.pcs.find((p) => p.state === "online") ||
    state.pcs[0] ||
    null
  );
}

/* ==================================================== уведомления ======= */

function toast(message, kind = "", requestId = null) {
  const node = document.createElement("div");
  node.className = `toast ${kind}`;
  node.innerHTML =
    esc(message) + (requestId ? `<span class="rid">запрос ${esc(requestId)}</span>` : "");
  el("toasts").append(node);
  setTimeout(() => {
    node.style.opacity = "0";
    setTimeout(() => node.remove(), 250);
  }, kind === "err" ? 6000 : 2600);
}

/* ==================================================== подтверждение =====

   Своё окно вместо confirm(). Системное на телефоне выезжает у верхнего
   края — далеко от пальца, кнопки в нём называются «ОК» и «Отмена», и
   опасное действие ничем не отличается от безобидного. */

let sheetResolve = null;

/* Одна шторка на три случая: спросить, предложить список или показать
   картинку. Возвращает то, что нажали: "yes", "no" или имя пункта. */
function openSheet({
  icon: mark = "",
  title = "",
  text = "",
  media = "",
  menu = null,
  yes = "Да",
  cancel = "Отмена",
  danger = true,
} = {}) {
  const iconBox = el("sheet-icon");
  iconBox.hidden = !mark;
  if (mark.startsWith("lucide:")) iconBox.innerHTML = icon(mark.slice(7), "lg");
  else iconBox.textContent = mark;
  iconBox.className = `sheet-icon ${danger && yes ? "" : "calm"}`;

  el("sheet-title").textContent = title;
  const textBox = el("sheet-text");
  textBox.textContent = text;
  textBox.hidden = !text;

  // Картинка или видео. Вставляем заново каждый раз: снимок экрана не должен
  // браться из кэша браузера, иначе на нём будет прошлое состояние компьютера.
  const mediaBox = el("sheet-media");
  const src = typeof media === "string" ? media : media?.src || "";
  mediaBox.hidden = !src;
  mediaBox.innerHTML = !src
    ? ""
    : media?.video
      // preload="metadata": фильм не качается целиком ради первого кадра —
      // браузер берёт начало файла запросом части, и это уже умеет агент.
      ? `<video src="${esc(src)}" controls playsinline preload="metadata"></video>`
      : `<img src="${esc(src)}" alt="">`;

  const menuBox = el("sheet-menu");
  menuBox.hidden = !menu;
  menuBox.innerHTML = (menu || [])
    .map((item) => `<button class="list-row ${item.danger ? "danger" : ""}" data-sheet="${esc(item.id)}">
      <span class="ico">${item.icon ? icon(item.icon) : ""}</span>
      <span class="body"><span class="title">${esc(item.name)}</span>${item.sub
        ? `<span class="sub">${esc(item.sub)}</span>` : ""}</span>
    </button>`)
    .join("");

  const yesButton = el("sheet-yes");
  yesButton.hidden = !yes;
  yesButton.textContent = yes || "";
  yesButton.className = `btn ${danger ? "danger" : "primary"}`;
  const noButton = el("sheet-no");
  noButton.textContent = cancel;

  el("sheet").hidden = false;
  buzz(10);
  return new Promise((resolve) => {
    sheetResolve = resolve;
  });
}

async function confirmSheet({ title, text = "", yes = "Да", icon: mark = "lucide:circle-alert", danger = true }) {
  return (await openSheet({ title, text, yes, icon: mark, danger })) === "yes";
}

/* Список действий для одной кнопки пульта. Возвращает имя выбранного
   пункта или null, если шторку закрыли. */
async function menuSheet({ title, text = "", icon: mark = "", items }) {
  const picked = await openSheet({ title, text, icon: mark, menu: items, yes: "", cancel: "Закрыть", danger: false });
  return picked === "no" ? null : picked;
}

/* Выключение сервера — отдельный разговор: на нём живёт само управление. */
async function confirmPower(pc, what) {
  const name = pc?.name || "компьютер";
  if (what !== "shutdown") {
    return confirmSheet({
      icon: "lucide:refresh-cw",
      title: `Перезагрузить ${name}?`,
      text: "Компьютер вернётся сам через минуту-полторы.",
      yes: "Перезагрузить",
    });
  }
  if (pc?.hosts_controller) {
    const first = await confirmSheet({
      icon: "lucide:monitor",
      title: `${name} — ваш сервер`,
      text: "На нём живёт само управление: после выключения телефон не сможет ни разбудить его, "
        + "ни что-нибудь запустить. Поднимать придётся кнопкой на корпусе.",
      yes: "Всё равно выключить",
    });
    if (!first) return false;
  }
  return confirmSheet({
    icon: "lucide:power",
    title: `Выключить ${name}?`,
    text: pc?.hosts_controller
      ? "Последняя проверка. Может, хватит заблокировать экран или закрыть лишние программы?"
      : "Разбудить его можно будет отсюда же.",
    yes: "Выключить",
  });
}

document.addEventListener("click", (event) => {
  const answer = event.target.closest("[data-sheet]")?.dataset.sheet;
  if (!answer) return;
  el("sheet").hidden = true;
  el("sheet-media").innerHTML = "";   // снимок экрана не держим в памяти дольше показа
  sheetResolve?.(answer);
  sheetResolve = null;
});

/* ============================================================== вход ==== */

function showLogin(status = null) {
  el("main").hidden = true;
  el("login").hidden = false;
  if (status) {
    const canPasskey = status.passkey_available && window.PublicKeyCredential;
    el("passkey-btn").hidden = !canPasskey;
    el("login-divider").hidden = !canPasskey || !status.password_enabled;
    el("password-form").hidden = !status.password_enabled;
  }
}

/* Возврат туда, откуда послали входить (терминал требует свежего входа). */
function resumeAfterLogin() {
  let back = "";
  try {
    back = sessionStorage.getItem("remo32.after-login") || "";
    sessionStorage.removeItem("remo32.after-login");
  } catch {}
  if (back && back.startsWith("/") && !back.startsWith("//")) {
    location.href = back;
    return true;
  }
  return false;
}

function showMain() {
  el("login").hidden = true;
  el("main").hidden = false;
}

async function refreshAuth() {
  let status;
  try {
    status = await api("/api/auth/status");
  } catch (error) {
    if (!error.offline) throw error;
    // Без связи спрашивать пароль бессмысленно: проверить его всё равно
    // некому. Показываем пульт таким, каким он был, и ждём компьютера.
    state.online = false;
    showMain();
    return true;
  }
  state.auth = status;
  if (status.authenticated) {
    showMain();
    return true;
  }
  showLogin(status);
  return false;
}

el("password-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  el("login-error").textContent = "";
  try {
    await api("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ password: el("password").value }),
    });
    el("password").value = "";
    if (resumeAfterLogin()) return;
    showMain();
    await start();
  } catch (error) {
    el("login-error").textContent = error.message;
  }
});

/* --- passkey ------------------------------------------------------------ */

const b64urlToBuf = (value) => {
  const normalized = value.replace(/-/g, "+").replace(/_/g, "/");
  const binary = atob(normalized.padEnd(normalized.length + ((4 - (normalized.length % 4)) % 4), "="));
  return Uint8Array.from(binary, (c) => c.charCodeAt(0));
};

const bufToB64url = (buffer) =>
  btoa(String.fromCharCode(...new Uint8Array(buffer)))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=/g, "");

function serializeAssertion(assertion) {
  return {
    id: assertion.id,
    rawId: bufToB64url(assertion.rawId),
    type: assertion.type,
    response: {
      clientDataJSON: bufToB64url(assertion.response.clientDataJSON),
      authenticatorData: bufToB64url(assertion.response.authenticatorData),
      signature: bufToB64url(assertion.response.signature),
      userHandle: assertion.response.userHandle ? bufToB64url(assertion.response.userHandle) : null,
    },
  };
}

el("passkey-btn").addEventListener("click", async () => {
  el("login-error").textContent = "";
  try {
    const { handle, options } = await api("/api/auth/passkey/login/options", { method: "POST" });
    options.challenge = b64urlToBuf(options.challenge);
    for (const cred of options.allowCredentials || []) cred.id = b64urlToBuf(cred.id);

    const assertion = await navigator.credentials.get({ publicKey: options });
    await api("/api/auth/passkey/login/verify", {
      method: "POST",
      body: JSON.stringify({ handle, credential: serializeAssertion(assertion) }),
    });
    if (resumeAfterLogin()) return;
    showMain();
    await start();
  } catch (error) {
    el("login-error").textContent = error.message || "не удалось войти по passkey";
  }
});

async function registerPasskey() {
  try {
    const { handle, options } = await api("/api/auth/passkey/register/options", { method: "POST" });
    options.challenge = b64urlToBuf(options.challenge);
    options.user.id = b64urlToBuf(options.user.id);
    for (const cred of options.excludeCredentials || []) cred.id = b64urlToBuf(cred.id);

    const credential = await navigator.credentials.create({ publicKey: options });
    await api("/api/auth/passkey/register/verify", {
      method: "POST",
      body: JSON.stringify({
        handle,
        label: navigator.userAgent.includes("Android") ? "Телефон Android" : "Это устройство",
        credential: {
          id: credential.id,
          rawId: bufToB64url(credential.rawId),
          type: credential.type,
          response: {
            clientDataJSON: bufToB64url(credential.response.clientDataJSON),
            attestationObject: bufToB64url(credential.response.attestationObject),
          },
        },
      }),
    });
    toast("Passkey зарегистрирован — теперь вход по отпечатку", "ok");
  } catch (error) {
    toast(error.message || "не удалось зарегистрировать passkey", "err");
  }
}

/* ============================================================ роутер ====

   Вкладка живёт в адресе, поэтому системная кнопка «назад» ведёт себя
   предсказуемо, а ссылку на нужный экран можно положить на рабочий стол.
   Справка — вложенный экран: своей кнопки в панели у неё нет, но подсветку
   она отдаёт родителю. */

const ROUTES = {
  deck: { title: "Кнопки", view: () => viewDeck() },
  pcs: { title: "Компьютеры", view: () => viewPcs() },
  jarvis: { title: "JustDay", view: () => viewJarvis() },
  schedule: { title: "Расписание", view: () => viewSchedule() },
  more: { title: "Ещё", view: () => viewMore() },
  help: { title: "Справка", view: () => viewHelp(), parent: "more" },
  buttons: { title: "Свои кнопки", view: () => viewButtons(), parent: "more" },
  files: { title: "Файлы", view: () => viewFiles(), parent: "more" },
};
const DEFAULT_ROUTE = "deck";

function route() {
  const name = location.hash.replace(/^#\//, "");
  return ROUTES[name] ? name : DEFAULT_ROUTE;
}

/* Телефон, положенный набок, — другой прибор: стримдек. Решает не настройка,
   а сам поворот, потому что решение и так уже принято руками. Порог по высоте
   отделяет повёрнутый телефон (там высота экрана — это его ширина, 360–480)
   от планшета и ноутбука, где «боком» — обычное положение, а не жест. */
const DECK_MEDIA = matchMedia("(orientation: landscape) and (max-height: 500px)");
const deckMode = () => DECK_MEDIA.matches;

/* Вкладку, на которой человек был, не теряем: она живёт в адресе, и когда
   телефон вернут вертикально, экран окажется там же, где его оставили. */
const screenNow = () => (deckMode() ? "deck" : route());

DECK_MEDIA.addEventListener("change", async () => {
  syncChrome();
  await render(true);
  el("view").scrollTop = 0;
});

function syncChrome() {
  const current = screenNow();
  const pc = activePc();
  document.body.dataset.mode = deckMode() ? "deck" : "app";

  el("page-title").textContent = ROUTES[current].title;
  el("page-title-sm").textContent = ROUTES[current].title;

  // Переключатель компьютера нужен только там, где он на что-то влияет,
  // и только если компьютеров больше одного.
  const showPc = state.pcs.length > 1 && (current === "deck" || current === "pcs");
  const pcButton = el("btn-pc");
  pcButton.hidden = !showPc;
  if (showPc && pc) {
    pcButton.innerHTML = `<span class="dot ${esc(pc.state)}"></span>${esc(pc.name)}`;
  }

  const highlight = ROUTES[current].parent || current;
  const tabs = [...document.querySelectorAll("#tabbar .tab")];
  el("tabbar").style.setProperty("--i", Math.max(0, tabs.findIndex((t) => t.dataset.tab === highlight)));
  for (const link of tabs) {
    const on = link.dataset.tab === highlight;
    link.classList.toggle("on", on);
    link.setAttribute("aria-current", on ? "page" : "false");
  }
  document.body.dataset.route = current;
  // Запоминаем именно вкладку из адреса: иначе телефон, убранный в карман
  // боком, в следующий раз открылся бы на пульте вместо нужного экрана.
  store.set(KEY_ROUTE, route());
}

// Раскрытый «весь день» не должен схлопываться при каждом живом обновлении.
document.addEventListener("toggle", (e) => { if (e.target.id === "day-more") state.dayAll = e.target.open; }, true);

/* Вкладки переключаются, если вести пальцем по панели: подложка едет за
   пальцем, на каждой вкладке щелчок, отпустил — открылась та, где палец.
   Клавиатура по-прежнему ходит по ссылкам: клик без указателя не трогаем. */
{
  const bar = el("tabbar");
  const tabs = [...bar.querySelectorAll(".tab")];
  let drag = null;
  const at = (x) => {
    const r = bar.getBoundingClientRect();
    return Math.max(0, Math.min(tabs.length - 1, Math.floor(((x - r.left) / r.width) * tabs.length)));
  };
  const move = (i) => { bar.style.setProperty("--i", i); };
  bar.addEventListener("pointerdown", (e) => {
    drag = at(e.clientX);
    bar.setPointerCapture(e.pointerId);
    bar.classList.add("drag");
    move(drag);
  });
  bar.addEventListener("pointermove", (e) => {
    if (drag === null) return;
    const i = at(e.clientX);
    if (i !== drag) { drag = i; buzz(5); move(i); }
  });
  bar.addEventListener("pointerup", () => {
    if (drag === null) return;
    bar.classList.remove("drag");
    const href = tabs[drag].getAttribute("href");
    drag = null;
    if (location.hash !== href) location.hash = href; else syncChrome();
  });
  bar.addEventListener("pointercancel", () => { drag = null; bar.classList.remove("drag"); syncChrome(); });
  bar.addEventListener("click", (e) => { if (e.detail > 0) e.preventDefault(); });
}

document.addEventListener("submit", async (event) => {
  if (event.target.id === "jarvis-form") {
    event.preventDefault();
    const field = el("jarvis-text");
    const text = field.value.trim();
    if (!text) return;
    field.value = "";
    field.blur();
    // Без связи просьба не пропадает, а ложится в очередь: компьютер
    // прочитает её, когда включится.
    if (!state.online || activePc()?.state !== "online") {
      queueMessage(text, activePc()?.id);
      toast("Записал. Передам, когда компьютер появится", "ok");
      await render(true);
      return;
    }
    jarvisAsk(text);
    return;
  }
  if (event.target.id === "work-form") {
    event.preventDefault();
    const field = el("work-text");
    const text = field.value.trim();
    const pc = activePc();
    if (!text || !pc) return;
    field.value = "";
    field.blur();
    try {
      await api(`/api/pcs/${encodeURIComponent(pc.id)}/justday/work`,
        { method: "POST", body: JSON.stringify({ text }) });
      toast(state.work?.running ? "Ночь возьмёт это следующим кругом"
        : "Возьмёт открытое окно JustDay Terminal, а если его нет — следующая ночь", "ok");
    } catch (error) {
      toast(error.message, "err");
    }
    await render(true);
    return;
  }
  if (event.target.id === "plan-form") {
    event.preventDefault();
    const field = el("plan-text");
    const text = field.value.trim();
    if (!text) return;
    field.value = "";
    field.blur();
    const pc = activePc();
    if (!state.online || pc?.state !== "online") {
      queueMessage(`В планы: ${text}`, pc?.id);
      toast("Запишу в планы, когда компьютер появится", "ok");
      await render(true);
      return;
    }
    try {
      await api(`/api/pcs/${encodeURIComponent(pc.id)}/justday/plans`,
        { method: "POST", body: JSON.stringify({ text, note: "с телефона" }) });
    } catch (error) {
      toast(error.message, "err");
    }
    await render(true);
  }
});

window.addEventListener("hashchange", async () => {
  // Уходя с расписания, форму закрываем: возвращаться к наполовину
  // заполненному полю через две вкладки — не то, чего ждёшь.
  if (route() !== "schedule") state.form = { open: false, editId: null };
  syncChrome();
  await render(true);
  el("view").scrollTop = 0;
});

/* ========================================================== избранное === */

const favKey = (pcId, actionId) => `${pcId}::${actionId}`;
const favorites = () => store.json(KEY_FAV, []);
const isFavorite = (pcId, actionId) => favorites().includes(favKey(pcId, actionId));

/* Переставить кнопку в избранном. Порядок там — решение человека, а не
   алфавит, поэтому двигаем ровно на одну позицию и ровно туда, куда просят. */
function moveFavorite(pcId, actionId, delta) {
  const key = favKey(pcId, actionId);
  const list = favorites();
  const from = list.indexOf(key);
  const to = from + delta;
  if (from < 0 || to < 0 || to >= list.length) return false;
  list.splice(to, 0, ...list.splice(from, 1));
  store.setJson(KEY_FAV, list);
  buzz(10);
  return true;
}

function favoriteAt(pcId, actionId) {
  const list = favorites().filter((key) => key.startsWith(`${pcId}::`));
  return { index: list.indexOf(favKey(pcId, actionId)), total: list.length };
}

function toggleFavorite(pcId, actionId) {
  const key = favKey(pcId, actionId);
  const list = favorites();
  const index = list.indexOf(key);
  if (index >= 0) list.splice(index, 1);
  else list.push(key);
  store.setJson(KEY_FAV, list);
  buzz(index >= 0 ? 15 : [12, 45, 12]);
  return index < 0;
}

/* =========================================================== пульт ======

   Кнопки питания живут не в списке действий, а отдельными ручками API.
   Чтобы их тоже можно было положить в избранное, даём им такой же вид,
   как у обычных действий. */

const POWER = {
  "power:shutdown": { name: "Выключить", icon: "lucide:power", dangerous: true },
  "power:restart": { name: "Перезагрузка", icon: "lucide:refresh-cw", dangerous: true },
  "power:wake": { name: "Включить", icon: "lucide:zap", dangerous: false },
};

/* Кнопки ассистента на пульте: то, за чем чаще всего лезут в отдельную вкладку.
   Появляются только там, где JustDay действительно запущен.

   Всё парами и без дыр: если есть «следующий» — есть и «предыдущий», если
   есть «молчи» — есть и «говори». Однобокий пульт заставляет доставать
   телефон из кармана и искать вторую половину действия руками.

   Управление звуком здесь — звук ассистента и его музыки, а не системный
   микшер. Системную громкость на этом компьютере не крутят вовсе, а вот
   сделать музыку тише, не прерывая её, хочется постоянно.

   Плеер намеренно «умный»: те же кнопки управляют тем, что сейчас играет.
   Ассистент сам решает, кому адресовать паузу — видео в острове, окну с
   видео или музыке, — поэтому телефону не нужно знать, что именно идёт. */
const JARVIS_KEYS = [
  { id: "jarvis:music", name: "Моя музыка", icon: "lucide:list-music", ask: "включи мою музыку" },
  { id: "jarvis:prev", name: "Предыдущий", icon: "lucide:skip-back", player: "prev" },
  { id: "jarvis:play", name: "Пауза", icon: "lucide:pause", player: "toggle" },
  { id: "jarvis:next", name: "Следующий", icon: "lucide:skip-forward", player: "next" },
  { id: "jarvis:shuffle", name: "Вперемешку", icon: "lucide:shuffle", player: "shuffle" },
  { id: "jarvis:repeat", name: "Повтор", icon: "lucide:repeat", player: "repeat" },
  { id: "jarvis:softer", name: "Тише", icon: "lucide:volume-1", volume: -10 },
  { id: "jarvis:louder", name: "Громче", icon: "lucide:volume-2", volume: +10 },
  { id: "jarvis:voice", name: "Голос", icon: "lucide:audio-lines", voice: true },
  { id: "jarvis:today", name: "Что сегодня", icon: "lucide:sun", ask: "что у меня сегодня?" },
  { id: "jarvis:timer", name: "Таймер 10 мин", icon: "lucide:timer", ask: "поставь таймер на 10 минут" },
  { id: "jarvis:away", name: "Я ушёл", icon: "lucide:log-out", session: "close" },
  { id: "jarvis:back", name: "Я вернулся", icon: "lucide:rotate-ccw", session: "restore" },
];

/* Кнопки самого компьютера, которым не нужен ассистент: они есть всегда,
   пока машина на связи. */
const PC_KEYS = [
  { id: "pc:screen", name: "Экран", icon: "lucide:camera", group: "Компьютер",
    description: "Снимок экрана — посмотреть, что там сейчас" },
  { id: "pc:lock", name: "Заблокировать", icon: "lucide:lock", group: "Компьютер" },
  { id: "pc:terminal", name: "Терминал", icon: "lucide:terminal", group: "Компьютер",
    description: "Веб-терминал: та же сессия, что и на компьютере" },
  { id: "pc:files", name: "Файлы", icon: "lucide:folder-open", group: "Компьютер",
    description: "Фотографии и документы с этого компьютера" },
];

/* Кнопка плеера показывает то, что сделает нажатие, а не то, что сейчас
   происходит: играет музыка — на кнопке пауза. Голос — одна клавиша вместо
   пары «молчи»/«говори»: состояние ассистент и так сообщает, так что кнопка
   просто светится, когда он говорит вслух. */
function jarvisKey(key, playing, speaking) {
  if (key.id === "jarvis:play") {
    return playing
      ? { ...key, name: "Пауза", icon: "lucide:pause" }
      : { ...key, name: "Играть", icon: "lucide:play" };
  }
  if (key.id === "jarvis:voice") {
    return speaking
      ? { ...key, name: "Молчи", icon: "lucide:volume-x", ask: "молчи", active: true }
      : { ...key, name: "Говори", icon: "lucide:audio-lines", ask: "говори", active: false };
  }
  return key;
}

function jarvisKeysFor(pc) {
  if (!pc || pc.state !== "online" || state.justday?.available === false) return [];
  const playing = nowPlaying(state.justday)?.playing ?? false;
  const speaking = !state.justday?.silent;  // "off" — голос выключен, "game" — молчит из-за игры
  return JARVIS_KEYS.map((key) => (
    { ...jarvisKey(key, playing, speaking), available: true, group: "JustDay" }));
}

/* Сценарии описаны на компьютере («я сел работать»): пульт просто делает из
   них кнопки. Своей страницей — иначе они потерялись бы среди плеера. */
function sceneKeysFor(pc) {
  if (!pc || pc.state !== "online") return [];
  return (state.justday?.scenes || []).map((scene) => ({
    id: `scene:${scene.id}`,
    name: scene.name,
    icon: scene.icon || "lucide:zap",
    scene: scene.id,
    available: true,
    group: "Сценарии",
    description: "Сценарий: несколько действий одной кнопкой",
  }));
}

function pcKeysFor(pc) {
  if (!pc || pc.state !== "online") return [];
  return PC_KEYS.map((key) => ({ ...key, available: true }));
}

function powerFor(pc) {
  const ids =
    pc.state === "online"
      ? ["power:restart", "power:shutdown"]
      : pc.wake_supported
        ? ["power:wake"]
        : [];
  return ids.map((id) => ({ id, available: true, group: "Питание", ...POWER[id] }));
}

// Без связи кнопка всё равно показывается — так видно, что пульт на месте
// и чего ждать, когда компьютер вернётся, — но нажимать её нечем.
const keyOff = (pc, action) =>
  action.available === false || !state.online || pc.state === "offline" || pc.state === "unknown";
const keyIcon = (action, size = "") =>
  action.icon?.startsWith("lucide:") ? icon(action.icon.slice(7), size) : esc(action.icon || "•");

function deckButton(pc, action) {
  const off = keyOff(pc, action);
  return `<button class="key ${action.dangerous ? "danger" : ""} ${isFavorite(pc.id, action.id) ? "fav" : ""}
    ${action.active ? "on" : ""}"
    data-key-pc="${esc(pc.id)}" data-key-action="${esc(action.id)}"
    ${off ? "disabled" : ""}
    title="${esc(action.description || action.name)}">
    <span class="key-ico">${keyIcon(action, "lg")}</span>
    <span class="key-cap">${esc(action.name)}</span>
  </button>`;
}

/* Та же кнопка строкой меню — для телефона в руке. Данные те же, что у
   клавиши, поэтому нажатие и удержание (меню кнопки) работают одинаково. */
function deckRow(pc, action) {
  return `<button class="list-row key-row ${action.dangerous ? "danger" : ""}"
    data-key-pc="${esc(pc.id)}" data-key-action="${esc(action.id)}" ${keyOff(pc, action) ? "disabled" : ""}>
    <span class="ico">${keyIcon(action)}</span>
    <span class="body"><span class="title">${esc(action.name)}</span>${action.description
      ? `<span class="sub">${esc(action.description)}</span>` : ""}</span>
    ${action.active ? `<span class="dot online"></span>` : ""}
    ${isFavorite(pc.id, action.id) ? `<span class="chev">${icon("star", "sm")}</span>` : ""}
  </button>`;
}

function deckPage(pc, title, actions, note = "") {
  const body = actions.length
    ? `<div class="keys">${actions.map((a) => deckButton(pc, a)).join("")}</div>`
    : `<div class="empty">${esc(note || "Здесь пока пусто")}</div>`;
  return `<section class="page" data-title="${esc(title)}">${body}</section>`;
}

function viewDeck() {
  const pc = activePc();
  if (!pc) {
    return `<div class="empty">Ни одного ПК не настроено.<br>
      Добавьте секцию <code>[[pcs]]</code> в конфигурацию контроллера.</div>`;
  }

  const all = [...(pc.actions || []), ...powerFor(pc), ...sceneKeysFor(pc),
    ...jarvisKeysFor(pc), ...pcKeysFor(pc)];
  const byId = new Map(all.map((a) => [a.id, a]));

  // Порядок избранного — тот, в котором его добавляли: пользователь сам
  // решил, что важнее, и переставлять за него не нужно.
  const fav = favorites()
    .filter((key) => key.startsWith(`${pc.id}::`))
    .map((key) => byId.get(key.slice(pc.id.length + 2)))
    .filter(Boolean);

  const groups = new Map();
  const scenesKeys = sceneKeysFor(pc);
  if (scenesKeys.length) groups.set("Сценарии", scenesKeys);
  const jarvis = jarvisKeysFor(pc);
  if (jarvis.length) groups.set("JustDay", jarvis);
  for (const action of pc.actions || []) {
    const key = action.group || "Действия";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(action);
  }
  const computer = pcKeysFor(pc);
  if (computer.length) groups.set("Компьютер", computer);
  const power = powerFor(pc);
  if (power.length) groups.set("Питание", power);

  const offline = pc.state !== "online";
  if (!deckMode()) return deckMenu(pc, fav, groups, offline);
  // Пустое избранное боком не показываем: стримдек открывался пустым листом.
  const pages = [
    ...(fav.length ? [deckPage(pc, "Избранное", fav)] : []),
    ...[...groups].map(([name, actions]) => deckPage(pc, name, actions)),
  ];
  if (!pages.length) pages.push(deckPage(pc, "Стримдек", [], `${pc.name} выключен, кнопок нет.`));

  const dots = pages.map((_, i) => `<i class="${i === 0 ? "on" : ""}"></i>`).join("");
  return deckStage(pc, pages, dots);
}

/* Телефон в руке — обычное меню, как в настройках: избранное сверху крупными
   клавишами, ниже группы строками. Стримдек с листами и точками остаётся
   только боком — вертикальный он был ни рыба ни мясо (его слова 02.01). */
function deckMenu(pc, fav, groups, offline) {
  const warn = offline
    ? `<div class="banner">${esc(pc.name)} — ${esc(STATE_LABEL[pc.state] || pc.state)}. Действия недоступны.</div>`
    : "";
  const favBlock = fav.length
    ? `<div class="group-title">Избранное</div><div class="keys fav-keys">${fav.map((a) => deckButton(pc, a)).join("")}</div>`
    : `<div class="meta deck-tip">Удержите любую кнопку — она попадёт в избранное наверху.
        Боком телефон становится стримдеком.</div>`;
  return `${warn}${favBlock}
    ${[...groups].map(([name, actions]) => `<div class="group-title">${esc(name)}</div>
      <div class="list">${actions.map((a) => deckRow(pc, a)).join("")}</div>`).join("")}`;
}

/* Стримдек: телефон лежит набок, и всё, кроме клавиш, уходит с экрана.
   Слева остаётся рейка — единственное, что здесь читают глазами: какой
   компьютер, что с ним сейчас, сколько страниц и как вернуться. */
function deckStage(pc, pages, dots) {
  const jd = state.justday || {};
  const now = nowPlaying(jd);
  const waiting = state.approvals.length;

  const line = waiting
    ? `<div class="deck-now">${icon("shield", "sm")} Компьютер ждёт ответа — поверните телефон</div>`
    : pc.state !== "online"
      ? `<div class="deck-now">${esc(STATE_LABEL[pc.state] || pc.state)}</div>`
      : now?.playing
        ? `<div class="deck-now">${icon("music", "sm")} ${esc(now.title || "")}</div>`
        : jd.state && jd.state !== "idle"
          ? `<div class="deck-now">${esc(JARVIS_STATE[jd.state] || jd.state)}</div>`
          : "";

  return `<div class="deck">
    <aside class="deck-side">
      <div class="deck-brand">${icon("panel-top", "sm")} JustDay</div>
      <div class="deck-pc"><span class="dot ${esc(pc.state)}"></span><span>${esc(pc.name)}</span></div>
      <div class="deck-title" id="deck-title"></div>
      ${line}
      <div class="dots" id="dots" aria-label="Страницы: ведите пальцем">${dots}</div>
      <button class="icon-btn" data-refresh="1" aria-label="Обновить">${icon("refresh-cw", "sm")} Обновить</button>
      <div class="deck-hint">Поверните телефон — вернётся приложение</div>
    </aside>
    <div class="pager" id="pager">${pages.join("")}</div>
  </div>`;
}

/* Заголовок страницы и точки ведём по фактической прокрутке, а не по
   «номеру страницы»: палец может остановиться между страницами. */
function bindPager() {
  const pager = el("pager");
  if (!pager) return;
  const dots = el("dots");
  const update = () => {
    const index = Math.round(pager.scrollLeft / pager.clientWidth);
    const page = pager.children[index];
    if (page) {
      const title = page.dataset.title;
      el("page-title").textContent = title;
      el("page-title-sm").textContent = title;
      const deckTitle = el("deck-title");
      if (deckTitle) deckTitle.textContent = title;
    }
    [...dots.children].forEach((dot, i) => dot.classList.toggle("on", i === index));
    current = index;
  };
  let current = 0;
  pager.addEventListener("scroll", update, { passive: true });
  update();

  /* Точки — как page control в iOS: по ним можно вести пальцем, и листы
     перелистываются под ним, со щелчком на каждом. Раньше это были мёртвые
     точки размером с булавку (его жалоба 02.01). */
  const scrub = (e) => {
    const r = dots.getBoundingClientRect();
    const n = dots.children.length;
    const i = Math.max(0, Math.min(n - 1, Math.floor(((e.clientX - r.left) / r.width) * n)));
    if (i === current) return;
    buzz(5);
    pager.scrollTo({ left: i * pager.clientWidth, behavior: "instant" });
  };
  dots.addEventListener("pointerdown", (e) => { dots.setPointerCapture(e.pointerId); dots.classList.add("drag"); scrub(e); });
  dots.addEventListener("pointermove", (e) => { if (dots.hasPointerCapture(e.pointerId)) scrub(e); });
  const stop = () => dots.classList.remove("drag");
  dots.addEventListener("pointerup", stop);
  dots.addEventListener("pointercancel", stop);
}

/* ======================================================= вкладка «ПК» === */

function metric(label, value, percent = null, note = null) {
  const barClass = percent >= 90 ? "crit" : percent >= 70 ? "hot" : "";
  const bar =
    percent == null
      ? ""
      : `<div class="bar"><i class="${barClass}" style="transform:scaleX(${Math.min(100, percent) / 100})"></i></div>`;
  return `<div class="metric ${percent == null ? "na" : ""}">
    <div class="label">${esc(label)}</div>
    <div class="value">${esc(value)}${note ? ` <small>${esc(note)}</small>` : ""}</div>
    ${bar}
  </div>`;
}

function renderMetrics(stats) {
  if (!stats) return "";
  const cpu = stats.cpu?.usage_percent;
  const mem = stats.memory?.usage_percent;
  const gpu = stats.gpus?.[0];
  const rootDisk = stats.disks?.find((d) => d.mountpoint === "/") || stats.disks?.[0];
  const cpuTemp = stats.temperatures?.find((t) => /package|tctl|cpu/i.test(t.label))?.celsius;

  const parts = [
    metric("Процессор", cpu == null ? "нет данных" : `${cpu.toFixed(0)}%`, cpu,
      cpuTemp != null ? `${cpuTemp.toFixed(0)}°` : null),
    metric("Память", mem == null ? "нет данных" : `${mem.toFixed(0)}%`, mem,
      stats.memory?.total_bytes ? fmtBytes(stats.memory.total_bytes) : null),
  ];
  // Пустая плитка «нет данных» бесполезна: видеокарту показываем, если есть.
  if (gpu) {
    parts.push(metric("Видеокарта",
      gpu.utilization_percent == null ? "—" : `${gpu.utilization_percent.toFixed(0)}%`,
      gpu.utilization_percent,
      gpu.temperature_celsius != null ? `${gpu.temperature_celsius.toFixed(0)}°` : null));
  }
  if (rootDisk) {
    parts.push(metric("Диск",
      rootDisk.usage_percent == null ? "—" : `${rootDisk.usage_percent.toFixed(0)}%`,
      rootDisk.usage_percent,
      rootDisk.free_bytes ? `${fmtBytes(rootDisk.free_bytes)} своб.` : null));
  }
  parts.push(metric("Время работы", fmtUptime(stats.uptime_seconds), null));
  return `<div class="metrics">${parts.join("")}</div>`;
}

function pcCard(pc) {
  const online = pc.state === "online";

  let meta = "";
  if (online && pc.stale) {
    meta = `<div class="meta warn">данные устарели (${Math.round(pc.stats_age_seconds)} с назад)</div>`;
  } else if (!online && pc.last_error) {
    meta = `<div class="meta err">${esc(pc.last_error)}</div>`;
  } else if (!online && pc.last_seen) {
    meta = `<div class="meta">последний раз на связи: ${new Date(pc.last_seen).toLocaleString("ru")}</div>`;
  } else if (pc.description) {
    meta = `<div class="meta">${esc(pc.description)}</div>`;
  }

  let body = "";
  if (online) {
    body = renderMetrics(pc.stats);
    const buttons = [];
    if (pc.terminal_supported) {
      buttons.push(`<button class="btn" data-terminal="${esc(pc.id)}">⌨️ Терминал</button>`);
    }
    buttons.push(`<button class="btn danger" data-power="restart" data-pc="${esc(pc.id)}">${icon("refresh-cw")} Перезагрузка</button>`);
    buttons.push(`<button class="btn danger" data-power="shutdown" data-pc="${esc(pc.id)}">${icon("power")} Выключить</button>`);
    body += `<div class="row">${buttons.join("")}</div>`;
  } else if (pc.wake_supported) {
    body = `<div class="row"><button class="btn primary" data-wake="${esc(pc.id)}">${icon("zap")} Включить</button></div>`;
  } else {
    body = `<div class="meta">MAC-адрес не задан — разбудить нечем</div>`;
  }

  return `<section class="card ${pc.stale && online ? "stale" : ""}">
    <div class="card-head">
      <span class="dot ${esc(pc.state)}"></span>
      <h2>${esc(pc.name)}</h2>
      <span class="state-label">${esc(STATE_LABEL[pc.state] || pc.state)}</span>
    </div>
    ${meta}
    ${body}
  </section>`;
}

function viewPcs() {
  if (!state.pcs.length) {
    return `<div class="empty">Ни одного ПК не настроено.</div>`;
  }
  return state.pcs.map(pcCard).join("");
}

/* ==================================================== вкладка расписания */

const DAY_SHORT = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"];

function daysLabel(days) {
  if (!days.length || days.length === 7) return "ежедневно";
  if (String(days) === "0,1,2,3,4") return "будни";
  if (String(days) === "5,6") return "выходные";
  return days.map((d) => DAY_SHORT[d]).join(" ");
}

const actionsOf = (pcId) => state.pcs.find((p) => p.id === pcId)?.actions || [];

function actionLabel(pcId, actionId) {
  const action = actionsOf(pcId).find((a) => a.id === actionId);
  return action ? action.name : actionId;
}

function scheduleRow(entry) {
  const pc = state.pcs.find((p) => p.id === entry.pc_id);
  const pcName = pc ? pc.name : entry.pc_id;

  let status;
  if (entry.last_run_at) {
    const when = new Date(entry.last_run_at).toLocaleString("ru", {
      day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
    });
    status = entry.last_ok
      ? `<div class="meta">последний раз: ${esc(when)} — успешно</div>`
      : `<div class="meta err">последний раз: ${esc(when)} — ${esc(entry.last_message || "ошибка")}</div>`;
  } else {
    status = `<div class="meta">ещё ни разу не срабатывало</div>`;
  }

  return `
  <div class="sched ${entry.enabled ? "" : "off"}">
    <div class="sched-head">
      <div class="sched-time">${esc(entry.at)}</div>
      <div class="sched-main">
        <div class="sched-name">${esc(entry.name)}</div>
        <div class="meta">${esc(daysLabel(entry.days))} · ${esc(pcName)} · ${esc(actionLabel(entry.pc_id, entry.action_id))}</div>
      </div>
      <button class="icon-btn" data-sched-toggle="${esc(entry.id)}"
        title="${entry.enabled ? "Выключить правило" : "Включить правило"}">${entry.enabled ? icon("pause", "sm") : icon("play", "sm")}</button>
    </div>
    ${status}
    <div class="row">
      <button class="btn" data-sched-run="${esc(entry.id)}">${icon("play")} Выполнить</button>
      <button class="btn" data-sched-edit="${esc(entry.id)}">✎ Изменить</button>
      <button class="btn danger" data-sched-del="${esc(entry.id)}">${icon("trash")} Удалить</button>
    </div>
  </div>`;
}

function scheduleForm() {
  if (!state.form.open) return "";
  const entry = state.form.editId ? state.schedules.find((s) => s.id === state.form.editId) : null;
  const pcId = entry?.pc_id || state.pcs[0]?.id || "";
  const days = entry?.days || [];

  const pcOptions = state.pcs
    .map((p) => `<option value="${esc(p.id)}" ${p.id === pcId ? "selected" : ""}>${esc(p.name)}</option>`)
    .join("");

  const dayButtons = DAY_SHORT.map(
    (name, index) =>
      `<button type="button" class="day ${days.includes(index) ? "on" : ""}" data-day="${index}">${name}</button>`,
  ).join("");

  return `
  <form class="sched-form" id="sched-form">
    <input type="text" id="sf-name" placeholder="Название, например «Погасить свет»"
      value="${esc(entry?.name || "")}" maxlength="120" required>
    <div class="row">
      <input type="time" id="sf-at" value="${esc(entry?.at || "23:00")}" required>
      <select id="sf-pc">${pcOptions}</select>
    </div>
    <select id="sf-action"></select>
    <div class="days" id="sf-days">${dayButtons}</div>
    <div class="meta">Ни один день не выбран — правило работает каждый день.</div>
    <div class="row">
      <button class="btn primary" type="submit">${entry ? "Сохранить" : "Добавить"}</button>
      <button class="btn" type="button" id="sf-cancel">Отмена</button>
    </div>
  </form>`;
}

function fillActionSelect(selectedActionId) {
  const pcSelect = el("sf-pc");
  const actionSelect = el("sf-action");
  if (!pcSelect || !actionSelect) return;

  const actions = actionsOf(pcSelect.value);
  if (!actions.length) {
    actionSelect.innerHTML = `<option value="">действий нет — ПК выключен?</option>`;
    return;
  }
  actionSelect.innerHTML = actions
    .map((a) =>
      `<option value="${esc(a.id)}" ${a.id === selectedActionId ? "selected" : ""}>${esc(
        (a.group ? a.group + ": " : "") + a.name)}</option>`)
    .join("");
}

function viewSchedule() {
  const rows = state.schedules.length
    ? state.schedules.map(scheduleRow).join("")
    : `<div class="empty">Расписаний нет.<br>Например: погасить подсветку в 23:00.</div>`;

  return `
  <section class="card">
    <div class="card-head">
      <h2>Правила</h2>
      ${state.form.open ? "" : `<button class="icon-btn" id="sched-add" title="Добавить правило">+</button>`}
    </div>
    ${scheduleForm()}
    ${rows}
  </section>`;
}

/* ============================================ подтверждение входа ======

   Компьютер спрашивает — телефон отвечает. Так работают часы с Mac, и
   ровно это здесь: пароль не хранится и не передаётся, подтверждается
   факт «это я».

   Запросы показываются на любой вкладке и первыми: человек уже стоит у
   компьютера и ждёт, искать их по меню он не станет. */

const APPROVAL_TITLES = {
  login: "Вход в систему",
  sudo: "Команда от имени root",
  other: "Подтверждение",
};

function approvalBlock() {
  if (!state.approvals.length) return "";

  return state.approvals
    .filter((a) => a.state === "pending")
    .map((a) => `
      <section class="card approval">
        <div class="card-head">
          <span class="dot connecting"></span>
          <h2>${esc(APPROVAL_TITLES[a.kind] || a.kind)}</h2>
          <span class="state-label">${esc(a.seconds_left)} с</span>
        </div>
        <div class="kv">
          <div><span class="label">Откуда</span><span class="value">${esc(a.source || "—")}</span></div>
          ${a.command ? `<div><span class="label">Команда</span><span class="value">${esc(a.command)}</span></div>` : ""}
        </div>
        <div class="row">
          <button class="btn" data-approve="${esc(a.id)}" data-ok="0">Отклонить</button>
          <button class="btn primary" data-approve="${esc(a.id)}" data-ok="1">Подтвердить</button>
        </div>
      </section>`)
    .join("");
}

/* ==================================================== свои кнопки =======

   Своя кнопка — это команда, которую машина выполнит. Поэтому форма
   намеренно не даёт ввести командную строку: отдельно программа, отдельно
   аргументы, вид действия — из списка. Так «удобно» не превращается в
   «через интерфейс можно выполнить что угодно одной строкой».

   Кнопки из agent.toml показаны здесь же, но только на чтение: тот файл
   ведёт человек, и переписывать его комментарии программа не вправе. */

const KIND_NAMES = {
  desktop: "Приложение",
  macro: "Несколько действий",
  toggle: "Переключатель",
  exec: "Программа",
  tmux: "Команда в tmux",
  systemd_user: "Служба (пользователя)",
  systemd_system: "Служба (системная)",
  shell_script: "Скрипт с диска",
};

const KIND_HINTS = {
  desktop: "Запускает окно на экране компьютера: браузер, игру, редактор.",
  macro: "Одно нажатие — несколько уже готовых кнопок по порядку: открыть OBS, запустить сцену, приглушить музыку.",
  toggle: "Одна клавиша вместо пары: нажатия чередуются — включить, выключить, снова включить. Кнопка подсвечена, когда включено.",
  exec: "Запускает программу без графики. Окна не будет.",
  tmux: "Запускает команду в фоновой сессии tmux — она переживёт обрыв связи, и к ней можно подключиться из терминала.",
  systemd_user: "Управляет службой, настроенной у пользователя.",
  systemd_system: "Управляет системной службой. Обычно требует прав.",
  shell_script: "Запускает файл, который вы заранее положили на диск.",
};

/* Идентификатор из названия: латиница как есть, кириллица — транслитом.
   Правила простые и предсказуемые; при правке идентификатор уже не
   меняется, иначе кнопка потеряла бы избранное и расписания. */
const TRANSLIT = {
  а: "a", б: "b", в: "v", г: "g", д: "d", е: "e", ё: "e", ж: "zh", з: "z",
  и: "i", й: "y", к: "k", л: "l", м: "m", н: "n", о: "o", п: "p", р: "r",
  с: "s", т: "t", у: "u", ф: "f", х: "h", ц: "c", ч: "ch", ш: "sh", щ: "sch",
  ъ: "", ы: "y", ь: "", э: "e", ю: "yu", я: "ya",
};

function slugify(name) {
  const base = [...name.toLowerCase()]
    .map((ch) => (TRANSLIT[ch] !== undefined ? TRANSLIT[ch] : ch))
    .join("")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 64);
  // Идентификатор обязан начинаться с буквы или цифры.
  return /^[a-z0-9]/.test(base) ? base : `knopka-${Date.now().toString(36)}`;
}

const editorPc = () => activePc();

function buttonRow(action) {
  const kind = KIND_NAMES[action.kind] || action.kind;
  const tag = action.editable ? "" : `<span class="tag">в файле</span>`;
  return `<button class="list-row" data-edit-button="${esc(action.id)}" ${action.editable ? "" : "disabled"}>
    <span class="ico">${esc(action.icon || "•")}</span>
    <span class="body">
      <span class="title">${esc(action.name)}</span>
      <span class="sub">${esc(kind)}${action.group ? ` · ${esc(action.group)}` : ""}</span>
    </span>
    ${tag}
    <span class="chev">${action.editable ? "›" : ""}</span>
  </button>`;
}

function viewButtons() {
  const pc = editorPc();
  if (!pc) return `<div class="empty">Сначала настройте хотя бы один компьютер.</div>`;
  if (state.buttonForm) return buttonForm(pc);

  const editor = state.editor;
  if (!editor) return `<div class="empty">Загрузка…</div>`;

  if (!editor.enabled) {
    return `<div class="banner warn">Правка кнопок на «${esc(pc.name)}» выключена.
      Включить: <code>actions_editor.enabled = true</code> в конфигурации агента.</div>
      <div class="empty">Кнопки этой машины описаны в её <code>agent.toml</code>.</div>`;
  }

  const all = pc.actions || [];
  const mine = all.filter((a) => a.editable);
  const fromFile = all.filter((a) => !a.editable);

  return `
  <div class="banner">Кнопки появляются на пульте компьютера «${esc(pc.name)}».
    Сменить компьютер — на вкладке «Ещё».</div>

  ${mine.length ? `<div class="group-title">Мои кнопки</div>
    <div class="list">${mine.map(buttonRow).join("")}</div>` : ""}

  <div class="row"><button class="btn primary" id="button-add">＋ Добавить кнопку</button></div>

  ${fromFile.length ? `<div class="group-title">Из файла agent.toml</div>
    <div class="list">${fromFile.map(buttonRow).join("")}</div>
    <div class="meta" style="padding:8px 4px;color:var(--text-faint);font-size:13px">
      Эти кнопки меняются только в самом файле: там ваши комментарии и порядок,
      и программа их не переписывает.</div>` : ""}`;
}

/* Шаги мультидействия: список уже существующих кнопок этой машины плюс
   порядок, в котором их нажать. Своё имя шага не придумывается — иначе
   кнопка молча сломается, когда действие переименуют. */
function macroFields(draft) {
  const pc = editorPc();
  const all = (pc?.actions || []).filter((a) => a.id !== draft.id && a.kind !== "macro");
  const steps = draft.steps || [];
  const byId = new Map(all.map((a) => [a.id, a]));

  const chosen = steps.length
    ? `<div class="list steps">${steps.map((id, i) => {
        const a = byId.get(id);
        return `<div class="list-row step">
          <span class="ico">${esc(a?.icon || "•")}</span>
          <span class="body">
            <span class="title">${esc(a?.name || id)}</span>
            <span class="sub">${i + 1}${a ? "" : " · кнопки больше нет"}</span>
          </span>
          <button class="btn tiny" data-step-up="${i}" ${i ? "" : "disabled"} aria-label="выше">↑</button>
          <button class="btn tiny" data-step-down="${i}" ${i === steps.length - 1 ? "disabled" : ""} aria-label="ниже">↓</button>
          <button class="btn tiny danger" data-step-out="${i}" aria-label="убрать">✕</button>
        </div>`;
      }).join("")}</div>`
    : `<div class="meta">Шагов пока нет: добавьте хотя бы один.</div>`;

  return `
    <div class="field">
      <label>Шаги</label>
      ${chosen}
    </div>
    <div class="field">
      <label for="f-step-add">Добавить шаг</label>
      <select id="f-step-add">
        <option value="">— выберите кнопку —</option>
        ${all.map((a) => `<option value="${esc(a.id)}">${esc(a.name)}${a.group ? ` · ${esc(a.group)}` : ""}</option>`).join("")}
      </select>
      <div class="hint">Шаги идут сверху вниз. Мультидействие внутри мультидействия не берём.</div>
    </div>
    <div class="field">
      <label for="f-pause">Пауза между шагами, мс</label>
      <input id="f-pause" type="number" min="0" max="60000" step="100" value="${Number(draft.pause_ms) || 0}">
      <div class="hint">Окну нужно успеть появиться. 0 — без пауз.</div>
    </div>
    <div class="kv">
      <div>
        <span class="label">Остановиться на первой ошибке</span>
        <button class="switch ${draft.stop_on_error === false ? "" : "on"}" id="f-stop-on-error"
          aria-pressed="${draft.stop_on_error === false ? "false" : "true"}"></button>
      </div>
    </div>`;
}

/* Поля, зависящие от вида действия. Отдельная функция, потому что при
   смене вида перерисовывается только этот кусок — введённое имя и значок
   при этом обязаны сохраниться. */
/* Переключатель: две уже существующие кнопки — одна включает, другая
   выключает. Состояние помнит компьютер, поэтому после перезапуска службы
   кнопка не начинает сначала. */
function toggleFields(draft) {
  const pc = editorPc();
  const all = (pc?.actions || []).filter((a) => a.id !== draft.id && a.kind !== "toggle");
  const options = (chosen) => `<option value="">— выберите кнопку —</option>` + all.map((a) =>
    `<option value="${esc(a.id)}" ${a.id === chosen ? "selected" : ""}>${esc(a.name)}${
      a.group ? ` · ${esc(a.group)}` : ""}</option>`).join("");
  return `
    <div class="field">
      <label for="f-on">Включает</label>
      <select id="f-on">${options(draft.on)}</select>
    </div>
    <div class="field">
      <label for="f-off">Выключает</label>
      <select id="f-off">${options(draft.off)}</select>
      <div class="hint">Первое нажатие сделает то, что противоположно нынешнему состоянию.</div>
    </div>
    <div class="kv">
      <div>
        <span class="label">Сейчас считается включённым</span>
        <button class="switch ${draft.starts_on ? "on" : ""}" id="f-starts-on"
          aria-pressed="${draft.starts_on ? "true" : "false"}"></button>
      </div>
    </div>`;
}

function kindFields(draft) {
  const argvText = (draft.argv || []).join("\n");
  const program = `
    <div class="field">
      <label for="f-program">Программа</label>
      <input id="f-program" value="${esc((draft.argv || [])[0] || "")}" placeholder="obs">
      <div class="hint">Имя программы или полный путь. Без аргументов.</div>
    </div>
    <div class="field">
      <label for="f-args">Аргументы</label>
      <textarea id="f-args" placeholder="-c">${esc((draft.argv || []).slice(1).join("\n"))}</textarea>
      <div class="hint">По одному в строке. Это не командная строка:
        <code>&amp;&amp;</code>, <code>|</code> и <code>&gt;</code> здесь не работают —
        для такого положите скрипт на диск и выберите вид «Скрипт с диска».</div>
    </div>`;

  const workdir = `
    <div class="field">
      <label for="f-workdir">Рабочий каталог</label>
      <input id="f-workdir" value="${esc(draft.workdir || "")}" placeholder="~/проекты">
      <div class="hint">Необязательно. Отсюда команда начнёт работу.</div>
    </div>`;

  if (draft.kind === "macro") return macroFields(draft);

  if (draft.kind === "toggle") return toggleFields(draft);

  if (draft.kind === "desktop" || draft.kind === "exec") return program + workdir;

  if (draft.kind === "tmux") {
    return `
    <div class="field">
      <label for="f-session">Имя сессии</label>
      <input id="f-session" value="${esc(draft.session || "")}" placeholder="main">
      <div class="hint">Латиница, цифры, дефис. К этой сессии подключается веб-терминал.</div>
    </div>` + program + workdir;
  }

  if (draft.kind === "systemd_user" || draft.kind === "systemd_system") {
    const verbs = ["start", "stop", "restart", "reload", "status", "is-active"];
    return `
    <div class="field">
      <label for="f-unit">Юнит</label>
      <input id="f-unit" value="${esc(draft.unit || "")}" placeholder="minecraft.service">
    </div>
    <div class="field">
      <label for="f-verb">Что сделать</label>
      <select id="f-verb">${verbs
        .map((v) => `<option value="${v}" ${draft.verb === v ? "selected" : ""}>${v}</option>`)
        .join("")}</select>
    </div>`;
  }

  return `
    <div class="field">
      <label for="f-script">Путь к скрипту</label>
      <input id="f-script" value="${esc(draft.script || "")}" placeholder="/home/имя/bin/backup.sh">
      <div class="hint">Абсолютный путь к исполняемому файлу.</div>
    </div>
    <div class="field">
      <label for="f-args">Аргументы</label>
      <textarea id="f-args" placeholder="">${esc((draft.args || []).join("\n"))}</textarea>
      <div class="hint">По одному в строке.</div>
    </div>` + workdir;
}

function buttonForm(pc) {
  const draft = state.buttonForm;
  const isNew = !draft.id;

  return `
  <section class="card">
    <div class="card-head"><h2>${isNew ? "Новая кнопка" : "Правка кнопки"}</h2></div>

    ${draft.error ? `<div class="form-error">${esc(draft.error)}</div>` : ""}

    <div class="sheet-form">
      <div class="field">
        <label for="f-name">Название</label>
        <input id="f-name" value="${esc(draft.name || "")}" placeholder="OBS Studio" autofocus>
      </div>

      <div class="field">
        <label for="f-icon">Значок</label>
        <input id="f-icon" value="${esc(draft.icon || "")}" placeholder="🎥" maxlength="8">
        <div class="hint">Один эмодзи. Он и будет виден на пульте.</div>
      </div>

      <div class="field">
        <label for="f-group">Группа</label>
        <input id="f-group" value="${esc(draft.group || "")}" placeholder="Стрим">
        <div class="hint">Необязательно. Кнопки одной группы встают на свой лист пульта.</div>
      </div>

      <div class="field">
        <label for="f-kind">Вид</label>
        <select id="f-kind">${Object.entries(KIND_NAMES)
          .map(([k, label]) => `<option value="${k}" ${draft.kind === k ? "selected" : ""}>${esc(label)}</option>`)
          .join("")}</select>
        <div class="hint">${esc(KIND_HINTS[draft.kind] || "")}</div>
      </div>

      ${kindFields(draft)}

      <div class="kv">
        <div>
          <span class="label">Спрашивать перед запуском</span>
          <button class="switch ${draft.dangerous ? "on" : ""}" id="f-dangerous"
            aria-pressed="${draft.dangerous ? "true" : "false"}"></button>
        </div>
      </div>
    </div>

    <div class="row">
      <button class="btn" id="button-cancel">Отмена</button>
      <button class="btn primary" id="button-save">Сохранить</button>
    </div>
    ${isNew ? "" : `<div class="row"><button class="btn danger" id="button-delete">Удалить кнопку</button></div>`}
  </section>`;
}

/* Собирает описание из полей формы. Значения читаются из DOM, а не
   накапливаются на каждое нажатие клавиши: так форму нельзя рассинхронить
   с тем, что человек видит. */
function collectForm() {
  const draft = state.buttonForm;
  const value = (id) => el(id)?.value.trim() ?? "";
  const lines = (id) =>
    (el(id)?.value || "").split("\n").map((s) => s.trim()).filter(Boolean);

  const body = {
    name: value("f-name"),
    kind: draft.kind,
    dangerous: draft.dangerous || false,
  };
  const icon = value("f-icon");
  const group = value("f-group");
  const workdir = value("f-workdir");
  if (icon) body.icon = icon;
  if (group) body.group = group;
  if (workdir) body.workdir = workdir;

  if (draft.kind === "macro") {
    body.steps = draft.steps || [];
    body.pause_ms = Math.max(0, Math.min(60000, Number(el("f-pause")?.value) || 0));
    body.stop_on_error = draft.stop_on_error !== false;
  } else if (draft.kind === "toggle") {
    body.on = value("f-on");
    body.off = value("f-off");
    body.starts_on = Boolean(draft.starts_on);
  } else if (draft.kind === "systemd_user" || draft.kind === "systemd_system") {
    body.unit = value("f-unit");
    body.verb = value("f-verb");
  } else if (draft.kind === "shell_script") {
    body.script = value("f-script");
    body.args = lines("f-args");
  } else {
    const program = value("f-program");
    body.argv = program ? [program, ...lines("f-args")] : [];
    if (draft.kind === "tmux") body.session = value("f-session");
  }
  return body;
}

/* То же самое, но чтобы не потерять введённое при смене вида. */
function stashForm() {
  const draft = state.buttonForm;
  if (!draft) return;
  Object.assign(draft, collectForm());
}

async function loadEditor(force = false) {
  const pc = editorPc();
  if (!pc) return;
  if (state.editor && !force) return;
  state.editor = await api(`/api/pcs/${encodeURIComponent(pc.id)}/action-editor`).catch(() => ({
    enabled: false,
    actions: [],
  }));
}

/* ======================================================== вкладка «Ещё» */


/* ================================================== JustDay ============ */
/* Ассистент живёт на самом ПК. Телефон — второй остров: та же просьба,
   тот же плеер, те же «я ушёл» и «я вернулся». */

/* Что именно играет прямо сейчас.

   Состояние приходит от самого ассистента и называет вещи по-своему:
   `paused` (а не `playing`), `title`/`artist` прямо в корне, `queue` — это
   очередь ДАЛЬШЕ, а не список, из которого надо выбирать нынешний трек по
   номеру. Раньше телефон читал его наугад: кнопка всегда показывала «играть»
   и всегда слала `resume`, поэтому пауза с телефона не работала вовсе. */
/* Что играет прямо сейчас: музыка, а если её нет — видео (в острове или в
   отдельном окне). Раньше пульт знал только про музыку и писал «ничего не
   играет» посреди фильма, хотя пауза с той же кнопки его останавливала. */
function nowPlaying(jd) {
  const m = jd?.player || {};
  if (!m.title && !m.file && !m.url) return videoPlaying(jd);
  return {
    kind: "music",
    title: m.title || "",
    artist: m.artist || "",
    cover: m.cover || m.color || "",
    source: m.source || "",
    playing: !m.paused,
    position: m.pos || 0,
    duration: m.duration || 0,
    volume: m.volume ?? null,
    shuffle: Boolean(m.shuffle),
    repeat: m.repeat || "off",
    next: m.next || "",
    index: m.index ?? null,
    count: m.count ?? null,
  };
}

/* Видео: перемотки по списку у него нет, поэтому карточка проще — название,
   место в ролике и пауза. Скачивание показываем полоской загрузки: пока
   ролик едет на диск, человек видит, что дело движется. */
function videoPlaying(jd) {
  const v = jd?.video || {};
  if (!v.title) return null;
  const loading = v.progress !== undefined && v.progress < 1 && !v.file;
  return {
    kind: "video",
    title: v.title,
    artist: v.channel || "",
    cover: "",
    source: loading ? `загружается ${Math.round((v.progress || 0) * 100)}%` : "видео",
    playing: v.playing !== false && !v.paused,
    position: v.pos || 0,
    duration: v.duration || 0,
    volume: null,
    shuffle: false,
    repeat: "off",
    next: "",
    index: null,
    count: null,
  };
}

const JARVIS_STATE = {
  idle: "готов",
  listening: "слушает",
  transcribing: "разбирает сказанное",
  thinking: "думает",
  speaking: "отвечает",
  approval: "ждёт вашего ответа",
};

const QUICK_ASKS = [
  "Что у меня сегодня?",
  "Поставь таймер на 10 минут",
  "Включи мою музыку",
  "Что сейчас играет?",
];


/* Значок из набора острова (lucide). Маска, а не <img>: значок берёт цвет
   текста рядом с собой, поэтому один файл годится и на синей кнопке, и на
   красной, и в выключенном состоянии. */
function icon(name, extra = "") {
  // Имя иконки приходит и из конфига кнопок на компьютере («lucide:…»), а стоит внутри style:
  // кавычка или скобка в нём вывела бы наружу из url() и из атрибута. Имена Lucide — только [a-z0-9-].
  const safe = String(name).replace(/[^a-z0-9-]/gi, "");
  return `<i class="i ${extra}" style="--src:url(/static/icons/${safe}.svg)" aria-hidden="true"></i>`;
}

/* ====================================================== надиктовка ======

   Сказать в телефон то же, что сказал бы острову на компьютере. Запись
   уходит на сам компьютер и распознаётся там — теми же ушами, что слушают
   микрофон на столе. Ни один звук не уходит в сеть дальше домашней машины
   и не остаётся в телефоне: файл живёт ровно до конца распознавания.

   Микрофон браузер даёт только на защищённом соединении. Через Tailscale
   адрес контроллера как раз https, поэтому в приложении это работает; если
   пульт открыли по http, вместо кнопки будет честная подсказка, а не
   ошибка после нажатия. */

const dict = {
  on: false,        // идёт запись
  busy: false,      // запись ушла, ждём распознавания
  rec: null,
  chunks: [],
  suffix: ".webm",
  started: 0,
  timer: null,
  stream: null,
  sound: null,      // AudioContext для полосок громкости
};

const DICT_LIMIT = 90;   // с: дольше — уже не просьба, а монолог, и распознавание будет долгим

/* Что умеет записывать этот браузер. Chrome даёт opus в webm, Safari на
   iPhone — только mp4; расширение важно, по нему ffmpeg на компьютере
   выбирает разбор. */
const DICT_TYPES = [
  ["audio/webm;codecs=opus", ".webm"],
  ["audio/webm", ".webm"],
  ["audio/mp4", ".m4a"],
  ["audio/ogg;codecs=opus", ".ogg"],
];

const micReady = () =>
  Boolean(window.isSecureContext && navigator.mediaDevices?.getUserMedia && window.MediaRecorder);

/* В каком приложении мы открыты. Оболочка на телефоне дописывает себя в
   User-Agent: без этого «микрофон не дали» и «сборка старая, отдавать
   микрофон некому» выглядят одинаково, а чинятся по-разному. */
function shell() {
  const app = / JustDayApp\/(\S+)/.exec(navigator.userAgent);
  if (app) return { app: true, version: app[1] };
  // Android WebView без нашей метки — значит, сборка старше микрофона.
  return { app: false, webview: /; wv\)/.test(navigator.userAgent), version: "" };
}

/* Почему микрофон не работает — по делу, а не «что-то пошло не так».
   Ответ показываем целиком: половина причин лечится не в приложении. */
async function micReport() {
  const where = shell();
  let granted = "неизвестно";
  try {
    const status = await navigator.permissions?.query({ name: "microphone" });
    granted = { granted: "разрешён", denied: "запрещён", prompt: "спросит при нажатии" }[status?.state]
      || status?.state || "неизвестно";
  } catch { /* Safari и часть Android этот запрос не поддерживают */ }

  let devices = "не спрашивали";
  try {
    const list = await navigator.mediaDevices?.enumerateDevices();
    devices = `${(list || []).filter((d) => d.kind === "audioinput").length} шт.`;
  } catch (error) {
    devices = `ошибка: ${error.name}`;
  }

  return [
    `Открыто: ${where.app ? `приложение ${where.version}` : where.webview
      ? "приложение старой сборки" : "браузер"}`,
    `Защищённое соединение: ${window.isSecureContext ? "да" : "нет — микрофон браузер не даст"}`,
    `MediaRecorder: ${window.MediaRecorder ? "есть" : "нет"}`,
    `Разрешение: ${granted}`,
    `Микрофонов видно: ${devices}`,
  ].join("\n");
}

function dictType() {
  for (const [type, suffix] of DICT_TYPES) {
    if (MediaRecorder.isTypeSupported?.(type)) return { type, suffix };
  }
  return { type: "", suffix: ".webm" };
}

const dictClock = (seconds) => `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;

/* Кнопку микрофона ведём руками, а не перерисовкой экрана: под пальцем
   меняются только таймер, полоски и сама кнопка. */
function paintMic() {
  const button = el("mic");
  if (!button) return;
  const seconds = dict.on ? Math.floor((Date.now() - dict.started) / 1000) : 0;
  if (dict.on && seconds >= DICT_LIMIT) {
    dictStop();
    return;
  }
  button.classList.toggle("on", dict.on);
  button.classList.toggle("busy", dict.busy);
  button.innerHTML = icon(dict.busy ? "audio-lines" : dict.on ? "square" : "mic");
  const wave = el("wave");
  if (wave) wave.hidden = !dict.on;
  const time = el("mic-time");
  if (time) time.textContent = dict.on ? dictClock(seconds) : "";
  const hint = el("mic-hint");
  if (hint) {
    hint.textContent = dict.busy
      ? "Разбираю сказанное…"
      : dict.on
        ? "Говорите. Нажмите ещё раз — уйдёт на компьютер."
        : "Нажмите и скажите — как острову на компьютере";
  }
}

/* Полоски громкости — не украшение. Это единственное доказательство, что
   микрофон действительно слышит: тишину от «не дали доступ» иначе не
   отличить, пока не придёт ответ «не расслышал». */
function dictMeter() {
  const Ctx = window.AudioContext || window.webkitAudioContext;
  if (!Ctx || !dict.stream) return;
  const sound = new Ctx();
  const analyser = sound.createAnalyser();
  analyser.fftSize = 256;
  sound.createMediaStreamSource(dict.stream).connect(analyser);
  dict.sound = sound;

  const data = new Uint8Array(analyser.frequencyBinCount);
  const step = Math.floor(data.length / 7) || 1;
  const frame = () => {
    if (!dict.on) return;
    analyser.getByteFrequencyData(data);
    const wave = el("wave");
    if (wave) {
      [...wave.children].forEach((bar, i) => {
        let sum = 0;
        for (let k = i * step; k < (i + 1) * step; k += 1) sum += data[k] || 0;
        const loud = sum / step / 255;
        bar.style.height = `${Math.max(14, Math.min(100, loud * 260))}%`;
      });
    }
    requestAnimationFrame(frame);
  };
  requestAnimationFrame(frame);
}

function dictDrop() {
  clearInterval(dict.timer);
  dict.timer = null;
  dict.on = false;
  dict.stream?.getTracks().forEach((track) => track.stop());
  dict.stream = null;
  dict.sound?.close().catch(() => {});
  dict.sound = null;
}

async function dictStart() {
  if (dict.on || dict.busy) return;
  const pc = activePc();
  if (!pc || pc.state !== "online") return toast("Компьютер не на связи", "err");
  try {
    dict.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
  } catch (error) {
    // Отказ в доступе — не поломка: человек мог нажать «запретить». Но у
    // той же ошибки бывает совсем другая причина: старая сборка оболочки,
    // которая просто не умеет отдавать микрофон странице. Поэтому вместо
    // одного текста на все случаи показываем разбор.
    const where = shell();
    if (error.name === "NotAllowedError" && where.webview && !where.app) {
      await openSheet({
        icon: "lucide:mic-off",
        title: "Нужна свежая сборка приложения",
        text: "Микрофон странице отдаёт сама оболочка, и эта сборка так ещё не умеет. "
          + "Закройте приложение и откройте снова — оно предложит обновление; "
          + "либо откройте JustDay в браузере по тому же адресу.",
        yes: "",
        cancel: "Понятно",
        danger: false,
      });
      return;
    }
    await openSheet({
      icon: "lucide:mic-off",
      title: error.name === "NotAllowedError" ? "Микрофон не разрешён" : "Микрофон недоступен",
      text: `${error.message || error.name}\n\n${await micReport()}`,
      yes: "",
      cancel: "Закрыть",
      danger: false,
    });
    return;
  }

  const { type, suffix } = dictType();
  dict.suffix = suffix;
  dict.chunks = [];
  dict.rec = new MediaRecorder(dict.stream, type ? { mimeType: type } : undefined);
  dict.rec.ondataavailable = (event) => {
    if (event.data?.size) dict.chunks.push(event.data);
  };
  dict.rec.onstop = () => dictSend();
  dict.rec.start();
  dict.on = true;
  dict.started = Date.now();
  buzz(14);
  dictMeter();
  paintMic();
  dict.timer = setInterval(paintMic, 250);
}

function dictStop() {
  if (!dict.on) return;
  buzz(8);
  // Останавливаем запись; звук уйдёт в dictSend из события onstop —
  // к тому моменту последний кусок уже в chunks.
  try {
    dict.rec.stop();
  } catch {
    dictDrop();
    paintMic();
  }
}

async function dictSend() {
  const blob = new Blob(dict.chunks, { type: dict.rec?.mimeType || "audio/webm" });
  dictDrop();
  dict.chunks = [];

  if (blob.size < 1500) {
    paintMic();
    toast("Слишком коротко — скажите ещё раз", "err");
    return;
  }

  const pc = activePc();
  if (!pc) return;
  const seconds = (Date.now() - dict.started) / 1000;
  // Без связи запись не пропадает: она ложится в очередь и уедет, когда
  // компьютер отзовётся. Распознает он же — на телефоне распознавать нечем.
  if (!state.online || pc.state !== "online") {
    const kept = await keepVoice(blob, dict.suffix, seconds, pc.id);
    toast(kept ? "Записал. Передам, когда компьютер появится" : "Не удалось сохранить запись",
      kept ? "ok" : "err");
    buzz(kept ? [12, 40, 12] : 30);
    await render(true);
    return;
  }
  dict.busy = true;
  state.justdayHeard = "";
  state.justdayAnswer = "";
  paintMic();
  try {
    const got = await api(
      `/api/pcs/${encodeURIComponent(pc.id)}/justday/dictate?suffix=${encodeURIComponent(dict.suffix)}`,
      { method: "POST", body: blob, raw: true },
    );
    state.justdayHeard = got.text || "";
    state.justdayAnswer = got.ok === false
      ? got.error || "не расслышал"
      : got.result || "сделано";
    buzz(got.ok === false ? 30 : [12, 40, 12]);
  } catch (error) {
    state.justdayAnswer = `не получилось: ${error.message}`;
  }
  dict.busy = false;
  await render(true);
}

/* Уходя со страницы с включённой записью, микрофон надо отпустить: иначе
   телефон продолжит показывать, что его слушают. */
document.addEventListener("visibilitychange", () => {
  if (document.hidden && dict.on) dictStop();
});

function micBlock() {
  if (!micReady()) {
    return `<div class="mic-wrap">
      <button class="mic" disabled aria-hidden="true">${icon("mic")}</button>
      <div class="mic-hint">Наговаривать можно по https — через адрес Tailscale или из приложения.
        По обычному http браузер микрофон не даёт.</div>
    </div>`;
  }
  return `<div class="mic-wrap">
    <button class="mic" id="mic" data-mic="1" aria-label="Наговорить JustDay">${icon("mic")}</button>
    <div class="wave" id="wave" hidden><i></i><i></i><i></i><i></i><i></i><i></i><i></i></div>
    <div class="mic-time" id="mic-time"></div>
    <div class="mic-hint" id="mic-hint">Нажмите и скажите — как острову на компьютере</div>
  </div>`;
}

const clock = (seconds) => {
  const whole = Math.max(0, Math.round(seconds));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
};

/* Ползунок — то, чего на пульте не хватало больше всего: громкость
   хочется вести пальцем, а не подбирать нажатиями по десять процентов.

   Значение уходит на отпускании, а не на каждое движение: иначе пока палец
   едет, к ассистенту летит два десятка запросов. Пока палец на ползунке,
   перерисовка запрещена — она вернула бы ручку туда, где значение было. */
function slider({ id, label, icon: name, value, max = 100, action }) {
  const v = Math.max(0, Math.min(max, Math.round(Number(value) || 0)));
  return `<div class="slider" data-slider="${esc(action)}" data-slider-max="${max}">
    <span class="ico">${icon(name)}</span>
    <input type="range" id="${esc(id)}" min="0" max="${max}" step="5" value="${v}"
      style="--fill:${Math.round((v / max) * 100)}%" aria-label="${esc(label)}">
    <span class="val">${v}%</span>
  </div>`;
}

/* Плеер. Кнопки те же, что на пульте, и работают они так же «умно»: пауза
   останавливает то, что играет, — видео в острове, окно с видео или музыку.

   Обложка приходит картинкой с самого компьютера: файл лежит там, и путь к
   нему телефону не показывают — он просто просит «дай обложку». */
function playerCard(pc, now) {
  if (!now) {
    return `<section class="card">
      <div class="card-head"><h2>Плеер</h2></div>
      <div class="meta">Ничего не играет.</div>
      <div class="row">
        <button class="btn" data-jarvis-player="library">${icon("list-music")} Моя музыка</button>
        <button class="btn" data-jarvis-ask="включи что-нибудь">${icon("sparkles")} На твой вкус</button>
      </div>
    </section>`;
  }

  const video = now.kind === "video";
  const done = now.duration ? Math.min(1, now.position / now.duration) : 0;
  const art = `/api/pcs/${encodeURIComponent(pc.id)}/justday/art?v=${encodeURIComponent(now.title)}`;
  return `<section class="card" data-player="${video ? "video" : "music"}"
      data-pos="${now.position}" data-duration="${now.duration}" data-playing="${now.playing ? "1" : ""}">
    <div class="card-head"><h2>${video ? "Видео" : "Плеер"}</h2>${now.source
      ? `<span class="meta">${esc(now.source)}</span>` : ""}</div>
    <div class="jarvis-now">
      <div class="jarvis-cover" style="background:${esc(now.cover || "#222")}">
        ${video ? icon("video", "lg") : `<img src="${esc(art)}" alt="" loading="lazy">`}
      </div>
      <div class="jarvis-track">
        <b>${esc(now.title)}</b>
        <span class="meta">${esc(now.artist)}</span>
        ${now.count ? `<span class="meta">${now.index + 1} из ${now.count}${now.next
          ? ` · дальше: ${esc(now.next)}` : ""}</span>` : ""}
      </div>
    </div>
    ${now.duration ? `<div class="progress">
      <div class="bar"><i style="transform:scaleX(${done.toFixed(3)})"></i></div>
      <div class="times"><span>${clock(now.position)}</span><span>${clock(now.duration)}</span></div>
    </div>` : ""}
    <div class="transport">
      ${video ? `<button data-jarvis-player="restart" aria-label="Сначала">${icon("rotate-ccw", "lg")}</button>`
        : `<button data-jarvis-player="prev" aria-label="Предыдущий">${icon("skip-back", "lg")}</button>`}
      <button class="big" data-jarvis-player="toggle"
        aria-label="${now.playing ? "Пауза" : "Играть"}">${icon(now.playing ? "pause" : "play")}</button>
      ${video ? `<button data-jarvis-player="stop" aria-label="Закрыть">${icon("x", "lg")}</button>`
        : `<button data-jarvis-player="next" aria-label="Следующий">${icon("skip-forward", "lg")}</button>`}
    </div>
    ${video ? "" : `<div class="transport small">
      <button data-jarvis-player="shuffle" class="${now.shuffle ? "on" : ""}"
        aria-label="Вперемешку">${icon("shuffle")}</button>
      <button data-jarvis-volume="-10" aria-label="Тише">${icon("volume-1")}</button>
      <button data-jarvis-volume="10" aria-label="Громче">${icon("volume-2")}</button>
      <button data-jarvis-player="repeat" class="${now.repeat !== "off" ? "on" : ""}"
        aria-label="Повтор">${icon(now.repeat === "one" ? "repeat-1" : "repeat")}</button>
    </div>
    ${slider({
      id: "vol-music", label: "Громкость музыки", icon: "volume-2",
      value: now.volume ?? 70, max: 130, action: "volume",
    })}`}
    <div class="row">
      <button class="btn" data-jarvis-player="library">${icon("list-music")} Моя музыка</button>
      <button class="btn" data-jarvis-player="stop">${icon("circle-stop")}
        ${video ? "Закрыть видео" : "Остановить"}</button>
    </div>
  </section>`;
}

/* Полоска идёт сама. Данные с компьютера приходят раз в несколько секунд —
   если ждать их, время в плеере дёргается рывками по пять секунд и кажется,
   что всё зависло. Между обновлениями считаем секунды сами, а следующий
   ответ сервера ставит точное значение на место. */
function tickProgress() {
  const card = document.querySelector("[data-player]");
  if (!card || !card.dataset.playing) return;
  const duration = Number(card.dataset.duration) || 0;
  const position = Math.min(duration || Infinity, (Number(card.dataset.pos) || 0) + 1);
  card.dataset.pos = position;
  const fill = card.querySelector(".progress .bar i");
  const shown = card.querySelector(".progress .times span");
  if (fill && duration) fill.style.transform = `scaleX(${(position / duration).toFixed(3)})`;
  if (shown) shown.textContent = clock(position);
}

/* Планы живут в Obsidian на компьютере, но смотреть их удобнее с телефона:
   список открытых пунктов, галочка и строка «добавить». Без связи показываем
   последний известный список — в дороге он и нужен чаще всего. */
function plansCard() {
  const items = (state.plans?.items || []).filter((item) => !item.done);
  const stale = !state.online;
  return `<section class="card">
    <div class="card-head"><h2>Планы</h2>${stale
      ? `<span class="meta">как было ${esc(ago((Date.now() - state.syncedAt) / 1000))}</span>`
      : `<span class="meta">Obsidian</span>`}</div>
    ${items.length
      ? `<div class="list">${items.map((item) => `<div class="plan">
          <button class="btn tiny" data-plan-done="${esc(item.text)}" aria-label="Готово"
            ${stale ? "disabled" : ""}>${icon("square")}</button>
          <div><b>${esc(item.text)}</b>${item.note ? `<span class="meta">${esc(item.note)}</span>` : ""}</div>
        </div>`).join("")}</div>`
      : `<div class="meta">${stale ? "Список появится, когда компьютер отзовётся." : "Пусто — и хорошо."}</div>`}
    <form id="plan-form" class="jarvis-form">
      <input type="text" id="plan-text" placeholder="Добавить пункт" autocomplete="off" enterkeyhint="done">
      <button class="btn primary" type="submit" aria-label="Добавить">${icon("plus")}</button>
    </form>
  </section>`;
}

/* Распорядок дня. Он просил видеть план в своём приложении, а не в календаре, куда
   не заходит. Главное — одно дело «сейчас» и три кнопки: сделал, пропусти и «влезло
   дело» — оно сдвигает весь день, а не ломает его. Без связи виден последний план. */
const DAY_COLORS = { school: "#8e8e93", sport: "#ff6b4a", jp: "#ff5c8a", en: "#5aa9ff",
  de: "#ffd24a", draw: "#c58bff", money: "#3ddc84", proj: "#4fd1c5", home: "#ffa94d",
  read: "#e0b07a", rest: "#5f6470", life: "#6b6f7a", sleep: "#3a3d46" };

function dayCard() {
  const d = state.day;
  if (!d || !d.ok || !d.now) return "";
  const off = !state.online ? "disabled" : "";
  // Строка — кнопка: по нажатию шторка с подсказкой (что делать, по шагам, ссылки).
  const row = (r, i) => `<button class="day-row" data-day-guide="${i + 1}"><span class="day-dot" style="background:${DAY_COLORS[r.kind] || "#6b6f7a"}"></span>
      <span class="day-at">${esc(r.at)}</span><b>${esc(r.what)}</b>${r.guide ? icon("chevron-right") : ""}</button>`;
  const hero = d.hero ? `<div class="meta">Уровень ${esc(String(d.hero.level))}${d.hero.streak_days
    ? ` · серия ${esc(String(d.hero.streak_days))} дн.` : ""} · ${d.hero.skills
    .filter((s) => s.hours > 0).map((s) => `${esc(s.skill)} ${esc(String(s.level))}`).join(", ") || "опыт пойдёт с первого дела"}</div>` : "";
  return `<section class="card day-card">
    <div class="card-head"><h2>Сейчас</h2><span class="meta">сон в ${esc(d.bed)}</span></div>
    <button class="day-now" data-day-guide="0" style="--k:${DAY_COLORS[d.now.kind] || "#6b6f7a"}">
      <span class="day-at">${esc(d.now.at)}–${esc(d.now.end)}${d.late ? " · затянулось" : ""}</span>
      <b>${esc(d.now.what)}</b><span class="meta">${esc(d.now.guide?.what || d.now.note || "")}${d.now.guide ? " · подробнее" : ""}</span>
    </button>
    <div class="row">
      <button class="btn primary" data-day-act="done" ${off}>${icon("check")} Сделал</button>
      <button class="btn" data-day-act="skip" ${off}>Пропустить</button>
    </div>
    <div class="row"><span class="meta">Влезло дело:</span>
      ${[15, 30, 60].map((m) => `<button class="btn tiny" data-day-add="${m}" ${off}>+${m} мин</button>`).join("")}
    </div>
    <div class="list">${(d.next || []).slice(0, 3).map(row).join("")}</div>
    ${(d.next || []).length > 3 ? `<details class="day-more" id="day-more" ${state.dayAll ? "open" : ""}>
      <summary>Весь день · ещё ${d.next.length - 3}</summary>
      <div class="list">${d.next.slice(3).map((r, i) => row(r, i + 3)).join("")}</div></details>` : ""}
    ${d.dropped?.length ? `<div class="meta">Не влезает сегодня: ${d.dropped.map(esc).join(", ")}</div>` : ""}
    ${hero}
  </section>`;
}

/* Поручения ассистенту и чем они кончились. Без этого дело, переданное на ПК,
   пропадало: ответ Джарвиса (`justday inbox reply`) виден только здесь. */
function tasksCard() {
  const items = (state.inbox?.items || []).slice(-5).reverse();
  return `<section class="card">
    <div class="card-head"><h2>Поручения</h2><span class="meta">${items.length || ""}</span></div>
    <label class="btn">${icon("camera")} Фото для ассистента
      <input type="file" id="proof-file" accept="image/*" capture="environment" hidden></label>
    <div class="list">${items.map((item) => `<div class="step">
      <div><b>${esc(item.text)}</b>
        <span class="meta">${item.reply ? esc(item.reply) : "ещё без ответа"} · ${esc(ago(Date.now() / 1000 - (item.created || item.received)))}</span></div>
    </div>`).join("")}</div>
  </section>`;
}

/* Что написано без связи и ещё не доставлено. Здесь же видно, что именно
   ассистент прочитает, когда компьютер проснётся. */
function outboxCard() {
  const items = outbox();
  if (!items.length) return "";
  return `<section class="card">
    <div class="card-head"><h2>Ждут отправки</h2><span class="meta">${items.length}</span></div>
    <div class="list">${items.map((item) => `<div class="step">
      <div><b>${item.voice ? `${icon("mic")} ${esc(item.text)}` : esc(item.text)}</b>
        <span class="meta">${esc(ago(Date.now() / 1000 - item.at))}</span></div>
      <button class="btn tiny" data-outbox-drop="${esc(item.id)}" aria-label="Убрать">${icon("x")}</button>
    </div>`).join("")}</div>
    <div class="meta">Уйдёт само, как только компьютер окажется в сети: ассистент прочитает
      и доложит, что с этим делать.</div>
  </section>`;
}

/* Экран без связи: пульт остаётся рабочим — видно планы, можно оставить
   сообщение. Кнопки, которым нужен компьютер, просто не показываем. */
function viewJarvisOffline(pc) {
  return `
  <section class="hero">
    <div class="hero-state"><span class="dot"></span> ${esc(pc ? pc.name : "компьютер")} не в сети</div>
    ${micBlock()}
    <form id="jarvis-form" class="jarvis-form">
      <input type="text" id="jarvis-text" placeholder="Оставить сообщение ассистенту" autocomplete="off"
        enterkeyhint="send">
      <button class="btn primary" type="submit" aria-label="Записать">${icon("chevron-right")}</button>
    </form>
    <div class="meta">Скажите или напишите — он прочитает, когда компьютер включится,
      и сам решит, что сделать сейчас, а что отложить. Распознавание всё равно на компьютере:
      запись подождёт его в телефоне.</div>
  </section>
  ${dayCard()}
  ${outboxCard()}
  ${plansCard()}`;
}

/* Ход ночной работы: «лёг спать, открыл приложение — видно прогресс и то,
   что сделано». Только чтение — отсюда ничего не запускается. */
function workBlock() {
  const w = state.work;
  if (!w || !w.ok) return "";
  const tail = (w.tail || []).slice(-12);
  return `<div class="meta">${w.running ? "Ночная работа идёт" : "Ночная работа не идёт"}${
      w.server_mode ? " · экраны погашены" : ""}</div>
    ${tail.length ? `<div class="work-tail">${esc(tail.join("\n"))}</div>` : ""}
    ${(w.need || []).length ? `<div class="meta">Нужно от тебя</div><div class="list">${w.need.map((line) =>
      `<div class="step"><div><b>${esc(line)}</b></div></div>`).join("")}</div>` : ""}
    <form id="work-form" class="jarvis-form">
      <input type="text" id="work-text" placeholder="Что делать дальше" autocomplete="off" enterkeyhint="send">
      <button class="btn primary" type="submit" aria-label="Передать ночи">${icon("chevron-right")}</button>
    </form>
    ${(w.pending || []).length ? `<div class="meta">Ждут следующего круга</div>
    <div class="list">${w.pending.map((task) => `<div class="step">
      <div><b>${esc(task.text)}</b></div>
      <button class="btn tiny" data-work-drop="${esc(task.id)}" aria-label="Снять задачу">${icon("x")}</button>
    </div>`).join("")}</div>` : ""}`;
}

function justdayTerminalCard(pc) {
  const action = (pc.actions || []).find((item) => item.id === "justday-terminal");
  if (!action) {
    return `<section class="card">
      <div class="card-head"><h2>Работа на компьютере</h2></div>
      <div class="meta">Добавьте действие JustDay Terminal — оно сохранит работу в tmux,
        а телефон подключится к той же сессии.</div>
      <div class="row"><button class="btn" data-setup-justday-terminal>Настроить действие</button></div>
    </section>`;
  }
  const enabled = pc.terminal_supported && action.available !== false;
  const hint = !pc.terminal_supported
    ? "Нужно разрешить терминал отдельно в настройках контроллера и агента."
    : action.available === false
      ? "На этом компьютере команда justday пока недоступна."
      : "Сессия переживает обрыв связи; можно продолжить ввод с этого телефона.";
  return `<section class="card">
    <div class="card-head"><h2>Работа на компьютере</h2><span class="meta">JustDay Terminal</span></div>
    ${workBlock()}
    <div class="meta">${esc(hint)}</div>
    <div class="row"><button class="btn primary" data-justday-terminal="${esc(pc.id)}" ${enabled ? "" : "disabled"}>
      ${icon("terminal")} ${enabled ? "Открыть и продолжить" : "Терминал выключен"}
    </button></div>
  </section>`;
}

function viewJarvis() {
  const pc = activePc();
  if (!pc) return `<div class="empty">ПК не настроены</div>`;
  if (!state.online || pc.state === "offline" || pc.state === "unknown") return viewJarvisOffline(pc);
  if (pc.state !== "online") {
    return `<div class="empty">${esc(pc.name)} не отвечает. Разбудить его можно на вкладке «ПК».</div>`;
  }
  const jd = state.justday;
  if (jd && jd.available === false) {
    return `<section class="card"><div class="card-head"><h2>JustDay не запущен</h2></div>
      <div class="meta">На «${esc(pc.name)}» не видно ассистента. Он поднимается службой
      <code>justday</code> — проверьте её на самом компьютере.</div></section>
      ${justdayTerminalCard(pc)}`;
  }

  const now = nowPlaying(jd);
  const playing = now?.playing ?? false;
  const answer = state.justdayAnswer;
  const heard = state.justdayHeard;

  const working = jd?.state && jd.state !== "idle";
  const quiet = jd?.silent === "game"
    ? "молчит, идёт игра"
    : jd?.silent === "off" ? "голос выключен" : "";

  return `
  <section class="hero">
    <div class="hero-state">
      <span class="dot ${working ? "connecting" : "online"}"></span>
      ${esc(JARVIS_STATE[jd?.state] || jd?.state || "готов")}${quiet ? ` · ${esc(quiet)}` : ""}
    </div>
    ${micBlock()}
    <form id="jarvis-form" class="jarvis-form">
      <input type="text" id="jarvis-text" placeholder="Или напишите: включи музыку" autocomplete="off"
        enterkeyhint="send">
      <button class="btn primary" type="submit" aria-label="Отправить">${icon("chevron-right")}</button>
    </form>
    <div class="chips">
      ${QUICK_ASKS.map((q) => `<button class="chip" data-jarvis-ask="${esc(q)}">${esc(q)}</button>`).join("")}
    </div>
    ${heard ? `<div class="jarvis-answer heard">${esc(heard)}</div>` : ""}
    ${answer ? `<div class="jarvis-answer">${esc(answer)}</div>` : ""}
  </section>

  ${dayCard()}

  <div class="rail" id="rail">
  ${playerCard(pc, now)}
  ${outboxCard()}
  ${tasksCard()}
  ${plansCard()}
  ${justdayTerminalCard(pc)}

  <section class="card">
    <div class="card-head"><h2>Рабочий стол</h2></div>
    <div class="row">
      <button class="btn" data-jarvis-session="close">${icon("log-out")} Я ушёл</button>
      <button class="btn" data-jarvis-session="restore">${icon("rotate-ccw")} Я вернулся</button>
    </div>
    <div class="meta">«Я ушёл» запомнит открытые программы и закроет их; «я вернулся» откроет
      обратно. Ничего не убивается: что не закрылось — останется и будет названо.</div>
  </section>

  <section class="card">
    <div class="card-head"><h2>Голос</h2></div>
    <div class="row">
      <button class="btn" data-jarvis-ask="молчи">${icon("volume-x")} Молчи</button>
      <button class="btn" data-jarvis-ask="говори">${icon("volume-2")} Говори</button>
      <button class="btn" id="jarvis-say">${icon("audio-lines")} Сказать в комнате</button>
    </div>
    ${slider({
      id: "vol-voice", label: "Громкость голоса", icon: "audio-lines",
      value: jd?.volume ?? 100, action: "voice_volume",
    })}
    <div class="meta">Это громкость самого ассистента, не системная: её и меняют чаще всего.</div>
  </section>
  </div>`;
}

/* Одна дорога к плееру ассистента. Действие «toggle» он раскладывает сам:
   видео в острове, окно с видео или музыка — телефону это знать не нужно. */
const player = (pcId, action, value = null) =>
  api(`/api/pcs/${encodeURIComponent(pcId)}/justday/player`,
    { method: "POST", body: JSON.stringify({ action, value }) });

/* Громче/тише — ступенькой от нынешнего уровня, а не «поставь 60»: пульт
   не знает, на чём остановились, и не должен дёргать музыку к своему числу. */
async function volumeStep(pcId, delta) {
  const now = nowPlaying(state.justday);
  const было = now?.volume ?? state.justday?.player?.volume ?? 70;
  const стало = Math.max(0, Math.min(130, Math.round(было / 10) * 10 + delta));
  return player(pcId, "volume", стало);
}

/* Снимок экрана. Картинка нигде не сохраняется: контроллер отдаёт её одним
   ответом, шторка показывает и забывает. */
async function showScreen(pcId, button) {
  await withBusy(button, async () => {
    const url = `/api/pcs/${encodeURIComponent(pcId)}/screen?t=${Date.now()}`;
    // Сначала забираем картинку сами: так ошибку («нет утилиты», «нет
    // графического сеанса») видно текстом, а не сломанным значком.
    const response = await fetch(url, { credentials: "same-origin" });
    if (!response.ok) {
      let message = `HTTP ${response.status}`;
      try {
        message = (await response.json()).error?.message || message;
      } catch { /* не JSON — оставляем код */ }
      toast(`Снимок не вышел: ${message}`, "err");
      return;
    }
    const png = await response.blob();
    const shot = URL.createObjectURL(png);
    const name = `экран-${new Date().toISOString().slice(0, 16).replace(/[:T]/g, "-")}.png`;
    const shareable = Boolean(navigator.share && navigator.canShare);
    const picked = await openSheet({
      title: "Экран компьютера",
      media: { src: shot },
      menu: [
        shareable ? { id: "share", name: "Отправить", icon: "share-2" } : null,
        { id: "save", name: "Сохранить в телефон", icon: "download" },
      ].filter(Boolean),
      yes: "",
      cancel: "Закрыть",
      danger: false,
    });
    // Снимок уже в руках — второй раз у компьютера его не просим: отправляем
    // и сохраняем ту самую картинку, которую человек только что видел.
    if (picked === "share") {
      const file = new File([png], name, { type: "image/png" });
      if (navigator.canShare?.({ files: [file] })) {
        await navigator.share({ files: [file] }).catch(() => {});
      } else {
        saveShot(url, shot, name);
      }
    } else if (picked === "save") {
      saveShot(url, shot, name);
    }
    // Ссылку на снимок держим до конца работы с ним: отозвать её раньше —
    // значит отдать «поделиться» пустой файл.
    URL.revokeObjectURL(shot);
  });
}

/* ========================================================== файлы =======

   Зачем это здесь. Посмотреть на телефоне фотографию, которая лежит на
   домашнем компьютере, или переслать другу документ — это то, за чем к
   компьютеру тянутся чаще всего, и то, чего нельзя было сделать никак.

   Только чтение. Удалить, переименовать или положить файл отсюда нельзя —
   ни кнопкой, ни запросом: таких ручек у агента нет вовсе. Телефон теряют,
   и пока это только чтение, потерянный телефон означает «посмотрели
   фотографии», а не «стёрли архив».

   Настоящих путей телефон не знает: адрес выглядит как
   ``pictures/2026/лето.jpg``, где первое слово — папка, которую владелец
   машины открыл в настройках агента. Что показывать, решает агент. */

const FILE_ICONS = {
  dir: "folder-open",
  image: "image",
  video: "video",
  audio: "music",
  text: "file-text",
  pdf: "file-text",
  other: "package",
};

/* Отправка идёт через память телефона: файл читается целиком, чтобы отдать
   его системному «поделиться». Для фотографии это мгновенно, для фильма —
   нет, поэтому большое предлагаем сохранить, а не отправить. */
const SHARE_LIMIT = 150 * 1024 * 1024;

const fileUrl = (pcId, entry, what = "read", extra = "") =>
  `/api/pcs/${encodeURIComponent(pcId)}/files/${what}`
  + `?path=${encodeURIComponent(entry.path)}${extra}`;

/* Когда файл сделали. Сегодняшнее — временем, прошлогоднее — датой: на
   фотографии важно «вчера вечером» или «в июле», а не полный штамп. */
function fileWhen(iso) {
  if (!iso) return "";
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "";
  const today = new Date().toDateString() === at.toDateString();
  return at.toLocaleString("ru", today
    ? { hour: "2-digit", minute: "2-digit" }
    : { day: "numeric", month: "long", year: "numeric" });
}

function fileSize(bytes) {
  if (!bytes) return "";
  const units = ["Б", "КБ", "МБ", "ГБ", "ТБ"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value < 10 && unit ? value.toFixed(1) : Math.round(value)} ${units[unit]}`;
}

async function loadFiles() {
  const pc = activePc();
  state.files.error = "";
  if (!pc || pc.state !== "online") {
    state.files.listing = null;
    return;
  }
  try {
    state.files.listing = await api(
      `/api/pcs/${encodeURIComponent(pc.id)}/files?path=${encodeURIComponent(state.files.path)}`);
  } catch (error) {
    state.files.listing = null;
    state.files.error = error.message;
  }
}

function goFiles(path) {
  state.files.path = path;
  state.files.listing = null;
  return render(true);
}

function viewFiles() {
  const pc = activePc();
  if (!pc) return `<div class="empty">Компьютеры не настроены</div>`;
  if (pc.state !== "online") {
    return `<div class="empty">${esc(pc.name)} не на связи.<br>
      Файлы читаются с самого компьютера — выключенный он их не отдаст.</div>`;
  }
  if (state.files.error) {
    return `<div class="empty">Не получилось: ${esc(state.files.error)}<br>
      <span class="meta">Чтение файлов включается в настройках агента: files.enabled</span></div>`;
  }
  const listing = state.files.listing;
  if (!listing) return `<div class="empty">Смотрим…</div>`;

  const up = listing.parent === null || listing.parent === undefined
    ? ""
    : `<button class="btn" data-files-go="${esc(listing.parent)}">${icon("arrow-left")} Назад</button>`;
  const here = listing.path
    ? `<div class="crumbs">${esc(listing.path.split("/").join(" / "))}</div>`
    : "";

  const folders = listing.entries.filter((e) => e.dir);
  const gallery = listing.entries.filter((e) => !e.dir && e.preview);
  const rest = listing.entries.filter((e) => !e.dir && !e.preview);

  const row = (entry) => `<button class="list-row" data-files-open="${esc(entry.path)}">
    <span class="ico">${icon(FILE_ICONS[entry.kind] || FILE_ICONS.other)}</span>
    <span class="body"><span class="title">${esc(entry.name)}</span>
      ${entry.dir ? "" : `<span class="sub">${esc(fileSize(entry.size))}</span>`}</span>
    ${entry.dir ? icon("chevron-right", "dim") : ""}
  </button>`;

  // Плитка вместо строки — потому что фотографию узнают по картинке, а не по
  // имени вида IMG_20260714_183205.jpg.
  const tile = (entry) => `<button class="tile" data-files-open="${esc(entry.path)}">
    <img loading="lazy" decoding="async" src="${esc(fileUrl(pc.id, entry, "thumb", "&size=320"))}" alt="">
    <span class="tile-name">${esc(entry.name)}</span>
    ${entry.kind === "video" ? `<span class="tile-play">${icon("play")}</span>
      <span class="tile-size">${esc(fileSize(entry.size))}</span>` : ""}
  </button>`;

  const empty = !listing.entries.length
    ? `<div class="empty">Здесь пусто</div>`
    : "";

  return `
  <section class="card">
    <div class="card-head"><h2>${esc(listing.name || "Файлы")}</h2>
      <span class="meta">${listing.entries.length ? `${listing.entries.length} шт.` : ""}</span></div>
    ${here}
    ${up ? `<div class="row">${up}</div>` : ""}
    ${listing.truncated ? `<div class="meta">Показаны первые ${listing.entries.length} —
      папка больше. Откройте вложенную папку или сузьте выбор на компьютере.</div>` : ""}
  </section>
  ${empty}
  ${folders.length ? `<section class="card list">${folders.map(row).join("")}</section>` : ""}
  ${gallery.length ? `<div class="tiles">${gallery.map(tile).join("")}</div>` : ""}
  ${rest.length ? `<section class="card list">${rest.map(row).join("")}</section>` : ""}`;
}

/* Один файл: показать, отправить, сохранить. Картинку и видео телефон
   показывает сам — прямо из ответа контроллера, без промежуточной копии. */
async function openFile(pcId, entry) {
  const url = fileUrl(pcId, entry);
  const shareable = Boolean(navigator.share && navigator.canShare) && entry.size <= SHARE_LIMIT;
  const menu = [
    shareable
      ? { id: "share", name: "Отправить", sub: "в чат, другу, куда угодно", icon: "share-2" }
      : null,
    { id: "save", name: "Сохранить в телефон", icon: "download" },
  ].filter(Boolean);

  const media = entry.kind === "image"
    ? { src: url }
    : entry.kind === "video" ? { src: url, video: true } : "";

  const picked = await openSheet({
    icon: media ? "" : `lucide:${FILE_ICONS[entry.kind] || FILE_ICONS.other}`,
    title: entry.name,
    text: [fileSize(entry.size), fileWhen(entry.modified)].filter(Boolean).join(" · "),
    media,
    menu,
    yes: "",
    cancel: "Закрыть",
    danger: false,
  });
  if (picked === "share") return shareFile(url, entry);
  if (picked === "save") return saveFile(url, entry.name);
}

/* «Отправить» — системное окно телефона: оттуда файл уходит в мессенджер,
   в почту, куда угодно. Браузер даёт это только на защищённом соединении и
   не даёт внутри WebView, поэтому здесь всегда есть путь назад: не вышло —
   сохраняем в «Загрузки», а не показываем ошибку. */
async function shareFile(url, entry) {
  try {
    const response = await fetch(url, { credentials: "same-origin" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const blob = await response.blob();
    const file = new File([blob], entry.name, { type: blob.type || "application/octet-stream" });
    if (!navigator.canShare?.({ files: [file] })) return saveFile(url, entry.name);
    await navigator.share({ files: [file] });
  } catch (error) {
    if (error.name === "AbortError") return;      // человек сам закрыл окно
    toast(`Отправить не вышло: ${error.message}`, "err");
    saveFile(url, entry.name);
  }
}

/* Снимок сохраняется из того, что уже показано, — но не в приложении:
   системный загрузчик Android умеет качать только по настоящему адресу, а
   blob-ссылку не понимает. Там просим у компьютера ещё один снимок: он
   делается за секунду и от показанного не отличается. */
function saveShot(url, blob, name) {
  saveFile(shell().app ? url : blob, name);
}

/* «Сохранить» — обычная ссылка со download. В браузере это загрузка, в
   приложении её перехватывает оболочка и отдаёт системному загрузчику:
   файл оказывается в «Загрузках», с уведомлением, как любой другой. */
function saveFile(url, name) {
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.rel = "noopener";
  document.body.append(link);
  link.click();
  link.remove();
  toast("Сохраняется в «Загрузки»", "ok");
}

function openTerminal(pcId, session = "") {
  const query = new URLSearchParams({ pc: pcId });
  if (session) query.set("session", session);
  location.href = `/terminal?${query}`;
}

async function jarvisAsk(text, { aloud = false } = {}) {
  const pc = activePc();
  if (!pc) return;
  state.justdayHeard = "";
  state.justdayAnswer = "…";
  render(true);
  try {
    const got = await api(`/api/pcs/${encodeURIComponent(pc.id)}/justday/ask`,
      { method: "POST", body: JSON.stringify({ text, aloud }) });
    state.justdayAnswer = got.result || got.said || (got.ok ? "сделано" : "не получилось");
  } catch (error) {
    state.justdayAnswer = `не получилось: ${error.message}`;
  }
  render(true);
}

/* «Ещё» — как настройки iPhone: тихие заголовки групп, в группе строки с
   иконкой, названием и пояснением в одну строку. Раньше здесь были карточки
   с кнопками в ряд, и на узком экране они вылезали за край (его жалоба 02.01). */
function viewMore() {
  const passkeyReady = state.auth?.passkey_configured && window.PublicKeyCredential;
  const row = (attrs, ico, title, sub = "", extra = "") => `<button class="list-row ${extra}" ${attrs}>
      <span class="ico">${ico}</span>
      <span class="body"><span class="title">${esc(title)}</span>${sub ? `<span class="sub">${esc(sub)}</span>` : ""}</span>
      <span class="chev">${icon("chevron-right", "sm")}</span></button>`;
  const pcs = state.pcs
    .map((p) => row(`data-pick-pc="${esc(p.id)}"`, `<span class="dot ${esc(p.state)}"></span>`, p.name,
      p.id === activePc()?.id ? "Сейчас на пульте" : "Сделать главным"))
    .join("");
  const app = shell().app ? `версия ${shell().version}` : shell().webview ? "старая сборка — обновите" : "сейчас открыто в браузере";

  return `
  ${pcs ? `<div class="group-title">Компьютер на пульте</div><div class="list">${pcs}</div>` : ""}

  <div class="group-title">Пульт</div>
  <div class="list">
    ${row('data-go="buttons"', icon("layout-grid"), "Свои кнопки", "Приложение, служба или команда")}
    ${row('data-go="files"', icon("folder-open"), "Файлы компьютера", "Посмотреть и сохранить, только чтение")}
  </div>

  <div class="group-title">Вход</div>
  <div class="list">
    ${row(`id="more-session" ${state.approvalsEnabled ? "" : "disabled"}`, icon("lock"), "Войти в компьютер без пароля",
      state.approvalsEnabled ? "Один раз, в ближайшие минуты" : "Выключено в настройках агента")}
    ${row(`id="more-passkey" ${passkeyReady ? "" : "disabled"}`, icon("shield"), "Вход по отпечатку",
      passkeyReady ? "Вместо пароля на этом телефоне" : "Нужен HTTPS — см. справку")}
  </div>

  <div class="group-title">Приложение</div>
  <div class="list">
    ${row('id="more-apk"', icon("download"), "Скачать приложение", app)}
    ${row('id="more-mic"', icon("mic"), "Проверить микрофон")}
    ${row('data-go="help"', icon("book-open"), "Как этим пользоваться")}
    ${row('id="more-docs"', icon("code"), "Документация API")}
  </div>

  <div class="group-title">Сеанс</div>
  <div class="list">
    ${row('id="more-logout"', icon("log-out"), "Выйти")}
    ${row('id="more-logout-all"', icon("users"), "Выйти на всех устройствах", "Если телефон потерялся", "danger")}
  </div>`;
}

function viewHelp() {
  return `
  <section class="card">
    <div class="card-head"><h2>Стримдек</h2></div>
    <div class="help">
      <p>Отдельная вкладка Stream Deck. Крупные кнопки листаются пальцем влево-вправо:
      сначала <b>Избранное</b>, потом по странице на каждую группу действий,
      в конце — <b>Питание</b>.</p>
      <p><b>Долгое нажатие на кнопке кладёт её в избранное</b> и убирает обратно.
      Телефон коротко вибрирует. Порядок — тот, в котором ты добавлял.</p>
      <p>Поверни телефон набок — кнопок в ряду станет больше, всё остальное
      останется прежним.</p>
      <p>Избранное хранится в этом браузере, а не в системе: у телефона и
      планшета могут быть разные наборы.</p>
    </div>
  </section>

  <section class="card">
    <div class="card-head"><h2>Компьютеры</h2></div>
    <div class="help">
      <p>Загрузка процессора, памяти, видеокарты и диска, а также кнопки
      питания и терминал.</p>
      <p>Если компьютер выключен, остаётся кнопка <b>Включить</b>: она шлёт
      magic packet. Загрузка занимает минуту-полторы — это нормально.</p>
    </div>
  </section>

  <section class="card">
    <div class="card-head"><h2>⏰ Расписание</h2></div>
    <div class="help">
      <p>Правила вида «в 23:00 по будням погасить подсветку». Время считает
      контроллер на домашнем ПК, поэтому правила срабатывают и с закрытым
      браузером.</p>
      <p>Список действий берётся у выбранного компьютера: для выключенного
      выбирать будет не из чего.</p>
    </div>
  </section>

  <section class="card">
    <div class="card-head"><h2>Если что-то не работает</h2></div>
    <div class="help">
      <p><b>Не открывается с телефона.</b> Включён ли Tailscale? Адрес — это
      тайлнет-адрес домашнего ПК; <code>127.0.0.1</code> означает «сам телефон».</p>
      <p><b>Компьютер не будится.</b> Wake-on-LAN должен быть включён в BIOS и
      в сетевой карте, а кабель — воткнут: по Wi-Fi это не работает.</p>
      <p>Подробное руководство — файл <code>MANUAL.md</code> в репозитории.</p>
    </div>
  </section>`;
}

/* ========================================================= отрисовка ==== */

async function render(force = false) {
  if (state.rendering) return;
  // Живые обновления приходят каждые несколько секунд. Перерисовка открытой
  // формы стёрла бы введённый текст прямо под пальцем.
  if (state.form.open && !force) return;
  // Идёт запись голоса: перерисовка убрала бы полоски громкости и таймер
  // из-под пальца, а человек решил бы, что кнопка не сработала.
  if (dict.on || dict.busy) return;
  // Палец ведёт ползунок громкости — ручку из-под него не забираем.
  if (state.sliding && !force) return;
  state.rendering = true;

  const current = screenNow();
  try {
    const [pcs, schedules] = await Promise.all([
      api("/api/pcs"),
      api("/api/schedules").catch(() => []),
    ]);
    state.pcs = pcs;
    state.schedules = schedules;
    state.online = true;
    state.syncedAt = Date.now();
    if (current === "more") state.auth = await api("/api/auth/status").catch(() => state.auth);

    // Запросы на подтверждение спрашиваем у активного ПК на каждой
    // перерисовке: человек уже стоит у компьютера и ждёт ответа, задержка
    // здесь заметнее, чем лишний запрос по локальной сети.
    const pc = activePc();
    if (pc && pc.state === "online") {
      const list = await api(`/api/pcs/${encodeURIComponent(pc.id)}/approvals`).catch(() => null);
      state.approvals = list?.items || [];
      state.approvalsEnabled = list?.enabled ?? false;
    } else {
      state.approvals = [];
    }
    if (current === "buttons") await loadEditor(force);
    if (current === "files") await loadFiles();
    if (current === "jarvis" || current === "deck") {
      const jpc = activePc();
      state.justday = jpc && jpc.state === "online"
        ? await api(`/api/pcs/${encodeURIComponent(jpc.id)}/justday`).catch(() => ({ available: false }))
        : null;
    }
    if (current === "jarvis" && pc && pc.state === "online") {
      state.plans = await api(`/api/pcs/${encodeURIComponent(pc.id)}/justday/plans`).catch(() => state.plans);
      state.day = await api(`/api/pcs/${encodeURIComponent(pc.id)}/justday/day`,
        { method: "POST", body: "{}" }).catch(() => state.day);
      state.work = await api(`/api/pcs/${encodeURIComponent(pc.id)}/justday/work`).catch(() => null);
      state.inbox = await api(`/api/pcs/${encodeURIComponent(pc.id)}/justday/inbox`).catch(() => null);
      await flushOutbox(pc.id);  // всё, что записали в дороге, уходит при первой встрече
    }
    rememberState();

    // Лист, на котором стоит палец, при обновлении данных сбрасываться
    // не должен.
    const kept = ["pager", "rail"].map((id) => [id, el(id)?.scrollLeft ?? 0]);

    syncChrome();
    // В стримдеке запрос на подтверждение не показываем карточкой: там нет
    // места для текста, и о нём сообщает строка в рейке.
    el("view").innerHTML = (deckMode() ? "" : approvalBlock()) + ROUTES[current].view();

    for (const [id, x] of kept) if (el(id)) el(id).scrollLeft = x;
    if (current === "deck") bindPager();
    if (current === "schedule" && state.form.open) {
      fillActionSelect(state.schedules.find((s) => s.id === state.form.editId)?.action_id);
    }
  } catch (error) {
    if (error.offline) {
      // Пульт остаётся рабочим: что знали — показываем, чего не знаем —
      // честно говорим. Написанное уйдёт, как только компьютер отзовётся.
      state.online = false;
      restoreState();
      state.pcs = state.pcs.map((pc) => ({ ...pc, state: "offline" }));
      state.approvals = [];
      state.justday = null;
      syncChrome();
      el("view").innerHTML = offlineBanner() + ROUTES[current].view();
    } else if (error.message !== "требуется вход") {
      el("view").innerHTML = `<div class="empty">Ошибка: ${esc(error.message)}</div>`;
    }
  } finally {
    state.rendering = false;
  }
}

/* Плашка «не в сети»: видно, когда были последние данные и сколько
   сообщений ждёт отправки. */
function offlineBanner() {
  const waiting = outbox().length;
  const seen = state.syncedAt ? `данные ${ago((Date.now() - state.syncedAt) / 1000)}` : "данных ещё не было";
  return `<div class="offline-note">
    <span class="ico">${icon("wifi-off")}</span>
    <div>
      <b>Компьютер не в сети</b>
      <span class="meta">${esc(seen)}${waiting ? ` · ${waiting} ${waiting === 1 ? "сообщение ждёт" : "сообщений ждут"} отправки` : ""}</span>
    </div>
    <button class="btn" data-refresh="1">${icon("refresh-cw")}</button>
  </div>`;
}

async function withBusy(button, fn) {
  button.classList.add("busy");
  button.disabled = true;
  try {
    return await fn();
  } finally {
    button.classList.remove("busy");
    button.disabled = false;
  }
}

/* Единая обёртка над вызовом API из кнопки: раньше try/catch с toast был
   переписан у каждого обработчика по-своему, и сообщения об ошибках
   отличались там, где отличаться не должны. */
async function run(button, request, onOk) {
  await withBusy(button, async () => {
    try {
      const result = await request();
      onOk?.(result);
    } catch (error) {
      toast(error.message, "err", error.requestId);
    }
  });
}

/* ====================================================== долгое нажатие ==

   Обычное нажатие выполняет действие, удержание — кладёт в избранное.
   Чтобы после удержания не сработало и действие, помечаем кнопку и гасим
   следующий click. */

let pressTimer = null;
let pressedButton = null;

document.addEventListener("pointerdown", (event) => {
  const button = event.target.closest("button.key, button.key-row");
  if (!button) return;
  pressedButton = button;
  // Если после прошлого удержания click почему-то не пришёл (кнопка успела
  // перерисоваться), метка осталась бы висеть и съела бы следующее нажатие.
  delete button.dataset.longpress;
  pressTimer = setTimeout(() => {
    pressTimer = null;
    button.dataset.longpress = "1";
    buzz([12, 40, 12]);
    keyMenu(button);
  }, 500);
});

const cancelPress = () => {
  clearTimeout(pressTimer);
  pressTimer = null;
  pressedButton = null;
};
document.addEventListener("pointerup", cancelPress);
document.addEventListener("pointercancel", cancelPress);
// Листание страницы пальцем не должно считаться удержанием.
document.addEventListener("pointermove", (event) => {
  if (pressedButton && Math.abs(event.movementX) + Math.abs(event.movementY) > 6) cancelPress();
});

/* Обложка не пришла (ничего не играет, файла нет) — прячем картинку и
   оставляем цветной квадрат. Слушаем на погружении: событие error у <img>
   не всплывает, поэтому обычный обработчик на document его не увидит.
   Обработчик в разметке сюда не годится — у страницы строгий CSP. */
document.addEventListener("error", (event) => {
  const image = event.target;
  if (image instanceof HTMLImageElement) image.style.display = "none";
}, true);

/* Удержание кнопки открывает её меню.

   Раньше удержание сразу кидало кнопку в избранное — и это был
   единственный способ что-либо с ней сделать: переставить местами было
   нельзя вовсе. Теперь удержание спрашивает, а не решает. */
async function keyMenu(button) {
  const pcId = button.dataset.keyPc;
  const id = button.dataset.keyAction;
  if (!pcId || !id) return;

  const pc = state.pcs.find((p) => p.id === pcId);
  const action = [...(pc?.actions || []), ...powerFor(pc || {}), ...jarvisKeysFor(pc), ...pcKeysFor(pc)]
    .find((a) => a.id === id);
  const name = action?.name || id;
  const fav = isFavorite(pcId, id);
  const place = favoriteAt(pcId, id);
  const inFavourites = fav && place.index >= 0;

  const items = [
    { id: "run", name: `Выполнить «${name}»`, icon: "circle-play" },
    fav
      ? { id: "unfav", name: "Убрать из избранного", icon: "star" }
      : { id: "fav", name: "В избранное", icon: "star" },
  ];
  // Двигать можно только там, где порядок вообще есть, — на первой странице.
  if (inFavourites && place.total > 1) {
    if (place.index > 0) items.push({ id: "left", name: "Левее", icon: "arrow-left",
      sub: `сейчас ${place.index + 1}-я из ${place.total}` });
    if (place.index < place.total - 1) items.push({ id: "right", name: "Правее", icon: "arrow-right",
      sub: `сейчас ${place.index + 1}-я из ${place.total}` });
  }
  if (action?.session) {
    items.push({ id: "term", name: "Открыть терминал", icon: "terminal",
      sub: `сессия «${action.session}»` });
  }
  if (action?.editable) {
    items.push({ id: "edit", name: "Изменить кнопку", icon: "pencil" });
  }

  const picked = await menuSheet({
    title: name,
    text: action?.description || "",
    icon: action?.icon?.startsWith("lucide:") ? action.icon : "",
    items,
  });
  if (!picked) return;

  if (picked === "run") {
    // Метку удержания снимаем сами: если палец сдвинулся и обычный click не
    // пришёл, она осталась бы висеть и съела бы это нажатие.
    delete button.dataset.longpress;
    return button.click();
  }
  if (picked === "fav" || picked === "unfav") {
    const added = toggleFavorite(pcId, id);
    toast(added ? "добавлено в избранное" : "убрано из избранного", "ok");
    return render(true);
  }
  if (picked === "left" || picked === "right") {
    if (!moveFavorite(pcId, id, picked === "left" ? -1 : 1)) return;
    return render(true);
  }
  if (picked === "term") return openTerminal(pcId, action.session);
  if (picked === "edit") {
    location.hash = "#/buttons";
    return;
  }
}

/* ============================================================ нажатия === */

/* Смена вида действия меняет набор полей. Введённое до этого сохраняем:
   человек уже написал название и значок, терять их из-за смены вида нельзя. */
/* Ползунки громкости. Подпись меняется сразу, а запрос уходит один раз —
   когда палец отпустил: по событию на каждое движение мы бы завалили
   ассистента полусотней «поставь 45, поставь 50, поставь 55». */
document.addEventListener("input", (event) => {
  const box = event.target.closest?.(".slider");
  if (!box) return;
  state.sliding = true;
  const val = box.querySelector(".val");
  if (val) val.textContent = `${event.target.value}%`;
  // Закрашенная часть дорожки — та же величина, что и подпись: без неё
  // ползунок выглядит пустым на любом значении.
  const max = Number(box.dataset.sliderMax) || 100;
  event.target.style.setProperty("--fill", `${Math.round((event.target.value / max) * 100)}%`);
});

// Палец убрали мимо ползунка (или экран перехватил жест) — запрет на
// перерисовку снимаем, иначе пульт замрёт до следующего касания.
for (const done of ["pointerup", "pointercancel"]) {
  document.addEventListener(done, () => {
    if (state.sliding) state.sliding = false;
  });
}

/* Фото-доказательство («домашка сделана»): уходит на ПК, смотрит ассистент. Своего хранилища на
   телефоне нет: нет связи — просто не отправится, и об этом сказано. */
async function sendProof(file) {
  const pc = activePc();
  if (!pc || !file) return;
  const ext = (file.name.match(/\.(jpe?g|png|webp)$/i) || [".jpg"])[0].toLowerCase();
  try {
    await api(`/api/pcs/${encodeURIComponent(pc.id)}/justday/photo?suffix=${encodeURIComponent(ext)}`,
      { method: "POST", body: file, raw: true });
    toast("Фото передал ассистенту", "ok");
  } catch (err) {
    toast(err.message || "фото не ушло", "err");
  }
}

document.addEventListener("change", async (event) => {
  if (event.target.id === "proof-file") {
    await sendProof(event.target.files?.[0]);
    event.target.value = "";
    return;
  }
  const box = event.target.closest?.(".slider");
  if (box) {
    state.sliding = false;
    const pc = activePc();
    if (!pc) return;
    const level = Number(event.target.value);
    try {
      await player(pc.id, box.dataset.slider, level);
      buzz(6);
    } catch (err) {
      toast(err.message || "не вышло", "err");
    }
    return;
  }
  if (!state.buttonForm) return;
  if (event.target.id === "f-step-add") {
    const id = event.target.value;
    if (!id) return;
    stashForm();
    state.buttonForm.steps = [...(state.buttonForm.steps || []), id];
    state.buttonForm.error = null;
    return render(true);
  }
  if (event.target.id !== "f-kind") return;
  stashForm();
  state.buttonForm.kind = event.target.value;
  state.buttonForm.error = null;
  render(true);
});

document.addEventListener("click", async (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  const d = button.dataset;

  /* --- JustDay --- */
  if (d.mic) {
    return dict.on ? dictStop() : dictStart();
  }
  if (d.justdayTerminal) {
    const pc = state.pcs.find((item) => item.id === d.justdayTerminal);
    const action = pc?.actions?.find((item) => item.id === "justday-terminal");
    if (!pc || !action || !pc.terminal_supported || action.available === false) {
      return toast("Терминал JustDay не настроен на этом компьютере", "err");
    }
    buzz(8);
    return run(button,
      () => api(`/api/pcs/${encodeURIComponent(pc.id)}/actions/${encodeURIComponent(action.id)}`, { method: "POST" }),
      () => openTerminal(pc.id, action.session));
  }
  if (d.setupJustdayTerminal) {
    location.hash = "#/buttons";
    return;
  }
  if (d.refresh) {
    return run(button, () => render(true));
  }
  if (d.planDone) {
    const pc = activePc();
    if (!pc || !state.online) return toast("нет связи с компьютером", "err");
    buzz(8);
    return run(button,
      () => api(`/api/pcs/${encodeURIComponent(pc.id)}/justday/plans`,
        { method: "POST", body: JSON.stringify({ text: d.planDone, done: true }) }),
      () => render(true));
  }
  if (d.dayGuide !== undefined) {
    const r = d.dayGuide === "0" ? state.day?.now : state.day?.next?.[Number(d.dayGuide) - 1];
    if (!r) return;
    const g = r.guide || {};
    const text = [g.what || r.note || "",
      g.steps?.length ? "По шагам:\n" + g.steps.map((x, i) => `${i + 1}. ${x}`).join("\n") : "",
      g.tips?.length ? "Советы:\n" + g.tips.map((x) => `• ${x}`).join("\n") : ""].filter(Boolean).join("\n\n");
    const links = (g.links || []).map((l, i) => ({ id: String(i), name: l.t, sub: l.u.replace(/^https:\/\//, ""), icon: "external-link" }));
    const picked = await menuSheet({ title: `${r.at}  ${r.what}`, text: text || "Здесь всё и так понятно.", items: links.length ? links : null });
    if (picked !== null && g.links?.[Number(picked)]) window.open(g.links[Number(picked)].u, "_blank", "noopener");
    return;
  }
  if (d.dayAct || d.dayAdd) {
    const pc = activePc();
    if (!pc || !state.online) return toast("нет связи с компьютером", "err");
    buzz(8);
    const body = d.dayAdd ? { action: "add", what: "дело вне плана", minutes: Number(d.dayAdd) }
      : { action: d.dayAct };
    return run(button,
      async () => {
        state.day = await api(`/api/pcs/${encodeURIComponent(pc.id)}/justday/day`,
          { method: "POST", body: JSON.stringify(body) });
        if (state.day.level_up) toast(`Новый уровень: ${state.day.level_up}`, "ok");
        else if (state.day.xp) toast(state.day.xp, "ok");
      },
      () => render(true));
  }
  if (d.outboxDrop) {
    dropMessage(d.outboxDrop);
    return render(true);
  }
  if (d.jarvisAsk) {
    buzz(8);
    return jarvisAsk(d.jarvisAsk);
  }
  if (d.jarvisVolume) {
    const pc = activePc();
    if (!pc) return;
    return run(button, () => volumeStep(pc.id, Number(d.jarvisVolume)), () => render(true));
  }
  if (d.jarvisPlayer) {
    const pc = activePc();
    if (!pc) return;
    return run(button,
      () => api(`/api/pcs/${encodeURIComponent(pc.id)}/justday/player`,
        { method: "POST", body: JSON.stringify({ action: d.jarvisPlayer }) }),
      () => render(true));
  }
  if (d.jarvisSession) {
    const closing = d.jarvisSession === "close";
    const open = state.justday?.session_apps || [];
    const ok = await confirmSheet({
      icon: closing ? "lucide:log-out" : "lucide:rotate-ccw",
      title: closing ? "Закрыть открытые программы?" : "Открыть то, что было закрыто?",
      text: closing
        ? "Список запомнится, и «я вернулся» откроет всё обратно. Программы закрываются как по крестику — несохранённое они спросят сами."
        : "Откроется всё из последнего списка, кроме того, что уже запущено.",
      yes: closing ? "Закрыть" : "Открыть",
      danger: closing,
    });
    if (!ok) return;
    const pc = activePc();
    if (!pc) return;
    return run(button,
      () => api(`/api/pcs/${encodeURIComponent(pc.id)}/justday/session/${d.jarvisSession}`, { method: "POST" }),
      (result) => {
        const names = (closing ? result.closed : result.started) || [];
        toast(names.length ? names.join(", ") : "ничего не изменилось", "ok");
        render(true);
      });
  }
  if (button.id === "jarvis-say") {
    const text = el("jarvis-text")?.value.trim();
    if (!text) return toast("Напишите, что сказать", "err");
    el("jarvis-text").value = "";
    return jarvisAsk(text, { aloud: true });
  }

  /* --- файлы --- */
  if (d.filesGo !== undefined) {
    return goFiles(d.filesGo);
  }
  if (d.filesOpen) {
    const pc = activePc();
    const entry = (state.files.listing?.entries || []).find((e) => e.path === d.filesOpen);
    if (!pc || !entry) return;
    buzz(8);
    if (entry.dir) return goFiles(entry.path);
    return withBusy(button, () => openFile(pc.id, entry));
  }

  /* --- кнопка пульта --- */
  if (d.keyAction) {
    if (d.longpress) {
      delete d.longpress;
      return;
    }
    const pcId = d.keyPc;
    const id = d.keyAction;

    if (id.startsWith("jarvis:")) {
      const key = JARVIS_KEYS.find((k) => k.id === id);
      if (!key) return;
      buzz(8);
      if (key.ask) return jarvisAsk(key.ask);
      if (key.player) {
        return run(button, () => player(pcId, key.player), () => render(true));
      }
      if (key.volume) {
        return run(button, () => volumeStep(pcId, key.volume),
          (result) => toast(result?.done || "готово", "ok"));
      }
      return run(button,
        () => api(`/api/pcs/${encodeURIComponent(pcId)}/justday/session/${key.session}`, { method: "POST" }),
        (result) => {
          const names = (key.session === "close" ? result.closed : result.started) || [];
          toast(names.length ? names.join(", ") : "ничего не изменилось", "ok");
        });
    }
    if (id.startsWith("scene:")) {
      buzz([10, 30, 10]);
      return run(button, () => player(pcId, "scene", id.slice(6)),
        (result) => toast(result?.done || "сценарий выполнен", "ok"));
    }
    if (id === "pc:screen") return showScreen(pcId, button);
    if (id === "pc:lock") {
      return run(button,
        () => api(`/api/pcs/${encodeURIComponent(pcId)}/actions/lock`, { method: "POST" }),
        (result) => toast(result.message || "экран заблокирован", result.success ? "ok" : "err"));
    }
    if (id === "pc:terminal") return openTerminal(pcId);
    if (id === "pc:files") {
      state.files = { path: "", listing: null, error: "" };
      location.hash = "#/files";
      return;
    }
    if (id === "power:wake") {
      return run(button, () => api(`/api/pcs/${encodeURIComponent(pcId)}/wake`, { method: "POST" }),
        (result) => {
          const ways = result.attempts.filter((a) => a.ok).map((a) => a.method).join(", ");
          toast(`Magic packet отправлен (${ways}). Ждём загрузки…`, "ok");
          setTimeout(() => render(true), 3000);
        });
    }
    if (id.startsWith("power:")) {
      const what = id.slice(6);
      const pc = state.pcs.find((p) => p.id === pcId);
      const ok = await confirmPower(pc, what);
      if (!ok) return;
      return run(button, () => api(`/api/pcs/${encodeURIComponent(pcId)}/${what}`, { method: "POST" }),
        (result) => {
          toast(result.message || "команда отправлена", result.success ? "ok" : "err");
          setTimeout(() => render(true), 2000);
        });
    }

    buzz(8);
    return run(button,
      () => api(`/api/pcs/${encodeURIComponent(pcId)}/actions/${encodeURIComponent(id)}`, { method: "POST" }),
      (result) => toast(result.message || (result.success ? "готово" : "не выполнено"),
        result.success ? "ok" : "err"));
  }

  /* --- свои кнопки --- */
  if (d.approve) {
    const ok = d.ok === "1";
    buzz(ok ? 12 : 6);
    return run(button,
      () => api(`/api/pcs/${encodeURIComponent(activePc().id)}/approvals/${encodeURIComponent(d.approve)}`,
        { method: "POST", body: JSON.stringify({ approved: ok }) }),
      () => {
        toast(ok ? "Подтверждено" : "Отклонено", ok ? "ok" : "err");
        render(true);
      });
  }

  if (button.id === "more-mic") {
    // Проверка отвечает на единственный вопрос: чинить это в приложении,
    // в настройках телефона или в адресе, по которому открыт пульт.
    return openSheet({
      icon: "lucide:mic",
      title: "Микрофон",
      text: await micReport(),
      yes: "",
      cancel: "Закрыть",
      danger: false,
    });
  }
  if (button.id === "more-session") {
    return run(button,
      () => api(`/api/pcs/${encodeURIComponent(activePc().id)}/approvals/session`, { method: "POST" }),
      (approval) => toast(`Следующий вход без пароля — ${approval.seconds_left} с`, "ok"));
  }

  if (button.id === "more-logout-all") {
    const ok = await confirmSheet({
      icon: "lucide:users",
      title: "Выйти на всех устройствах?",
      text: "Все сессии будут завершены, включая эту. Придётся войти заново везде.",
      yes: "Выйти везде",
    });
    if (!ok) return;
    return run(button, () => api("/api/auth/logout-everywhere", { method: "POST" }),
      () => { toast("Все сессии завершены", "ok"); showLogin(); });
  }

  if (button.id === "more-apk") {
    // Ссылку открываем в новой вкладке, а не через fetch: файл должен
    // уйти в «Загрузки» браузера, а не в память страницы.
    return run(button, async () => {
      const release = await api("/api/app/latest");
      window.location.href = "/api/app/download";
      return release;
    }, (release) => toast(`Версия ${release.version_name}`, "ok"));
  }

  if (button.id === "button-add") {
    const pc = editorPc();
    const limit = state.editor?.max_actions ?? 64;
    if ((pc?.actions || []).filter((a) => a.editable).length >= limit) {
      return toast(`Больше ${limit} своих кнопок нельзя`, "err");
    }
    state.buttonForm = { kind: "desktop", dangerous: false };
    state.form.open = true;
    return render(true);
  }
  if (d.editButton) {
    const found = (state.editor?.actions || []).find((a) => a.id === d.editButton);
    if (!found) return toast("не нашёл описание этой кнопки", "err");
    // Копия, а не сама запись: отмена должна оставлять список нетронутым.
    state.buttonForm = JSON.parse(JSON.stringify(found));
    state.form.open = true;
    return render(true);
  }
  if (state.buttonForm && (d.stepUp || d.stepDown || d.stepOut)) {
    stashForm();
    const steps = [...(state.buttonForm.steps || [])];
    const at = Number(d.stepUp ?? d.stepDown ?? d.stepOut);
    if (d.stepOut) steps.splice(at, 1);
    else {
      const to = d.stepUp ? at - 1 : at + 1;
      [steps[at], steps[to]] = [steps[to], steps[at]];
    }
    state.buttonForm.steps = steps;
    buzz(6);
    return render(true);
  }
  if (button.id === "f-starts-on") {
    stashForm();
    const next = !state.buttonForm.starts_on;
    state.buttonForm.starts_on = next;
    button.classList.toggle("on", next);
    button.setAttribute("aria-pressed", next ? "true" : "false");
    buzz(6);
    return;
  }
  if (button.id === "f-stop-on-error") {
    stashForm();
    const next = state.buttonForm.stop_on_error === false;
    state.buttonForm.stop_on_error = next;
    button.classList.toggle("on", next);
    button.setAttribute("aria-pressed", next ? "true" : "false");
    buzz(6);
    return;
  }
  if (button.id === "f-dangerous") {
    stashForm();
    state.buttonForm.dangerous = !state.buttonForm.dangerous;
    button.classList.toggle("on", state.buttonForm.dangerous);
    button.setAttribute("aria-pressed", state.buttonForm.dangerous ? "true" : "false");
    buzz(6);
    return;
  }
  if (button.id === "button-cancel") {
    state.buttonForm = null;
    state.form.open = false;
    return render(true);
  }
  if (button.id === "button-save") {
    const pc = editorPc();
    const draft = state.buttonForm;
    const body = collectForm();
    if (!body.name) {
      draft.error = "Без названия кнопку не найти на пульте";
      Object.assign(draft, body);
      return render(true);
    }
    if (body.kind === "macro" && !(body.steps || []).length) {
      draft.error = "Добавьте хотя бы один шаг";
      Object.assign(draft, body);
      return render(true);
    }
    const id = draft.id || slugify(body.name);
    return run(button,
      () => api(`/api/pcs/${encodeURIComponent(pc.id)}/action-editor/${encodeURIComponent(id)}`,
        { method: "PUT", body: JSON.stringify(body) }),
      async () => {
        state.buttonForm = null;
        state.form.open = false;
        toast(draft.id ? "Кнопка изменена" : "Кнопка добавлена", "ok");
        await loadEditor(true);
        render(true);
      });
  }
  if (button.id === "button-delete") {
    const pc = editorPc();
    const draft = state.buttonForm;
    const ok = await confirmSheet({
      icon: "lucide:trash",
      title: `Удалить «${draft.name}»?`,
      text: "Кнопка исчезнет с пульта. Сама программа на компьютере останется.",
      yes: "Удалить",
    });
    if (!ok) return;
    return run(button,
      () => api(`/api/pcs/${encodeURIComponent(pc.id)}/action-editor/${encodeURIComponent(draft.id)}`,
        { method: "DELETE" }),
      async () => {
        state.buttonForm = null;
        state.form.open = false;
        toast("Кнопка удалена", "ok");
        await loadEditor(true);
        render(true);
      });
  }

  /* --- карточка ПК --- */
  if (d.terminal) {
    location.href = `/terminal?pc=${encodeURIComponent(d.terminal)}`;
    return;
  }
  if (d.wake) {
    return run(button, () => api(`/api/pcs/${encodeURIComponent(d.wake)}/wake`, { method: "POST" }),
      (result) => {
        const ways = result.attempts.filter((a) => a.ok).map((a) => a.method).join(", ");
        toast(`Magic packet отправлен (${ways}). Ждём загрузки…`, "ok");
        setTimeout(() => render(true), 3000);
      });
  }
  if (d.power) {
    const pc = state.pcs.find((p) => p.id === d.pc);
    const ok = await confirmPower(pc, d.power);
    if (!ok) return;
    return run(button, () => api(`/api/pcs/${encodeURIComponent(d.pc)}/${d.power}`, { method: "POST" }),
      (result) => {
        toast(result.message || "команда отправлена", result.success ? "ok" : "err");
        setTimeout(() => render(true), 2000);
      });
  }

  /* --- выбор компьютера --- */
  if (button.id === "btn-pc") {
    // Перебор по кругу: выпадающий список в шапке пульта негде разместить.
    const index = state.pcs.findIndex((p) => p.id === activePc()?.id);
    store.set(KEY_PC, state.pcs[(index + 1) % state.pcs.length].id);
    await render(true);
    return;
  }
  if (d.pickPc) {
    store.set(KEY_PC, d.pickPc);
    toast("компьютер на пульте изменён", "ok");
    await render(true);
    return;
  }

  /* --- расписание --- */
  if (button.id === "sched-add") {
    state.form = { open: true, editId: null };
    return render(true);
  }
  if (button.id === "sf-cancel") {
    state.form = { open: false, editId: null };
    return render(true);
  }
  if (d.day !== undefined) {
    button.classList.toggle("on");
    return;
  }
  if (d.schedEdit) {
    state.form = { open: true, editId: d.schedEdit };
    return render(true);
  }
  if (d.schedToggle) {
    const entry = state.schedules.find((s) => s.id === d.schedToggle);
    return run(button,
      () => api(`/api/schedules/${encodeURIComponent(d.schedToggle)}`, {
        method: "PATCH", body: JSON.stringify({ enabled: !entry.enabled }),
      }),
      () => render(true));
  }
  if (d.schedRun) {
    return run(button,
      () => api(`/api/schedules/${encodeURIComponent(d.schedRun)}/run`, { method: "POST" }),
      (entry) => {
        toast(entry.last_ok ? "выполнено" : entry.last_message || "не выполнено",
          entry.last_ok ? "ok" : "err");
        render(true);
      });
  }
  if (d.schedDel) {
    const entry = state.schedules.find((s) => s.id === d.schedDel);
    const ok = await confirmSheet({
      icon: "lucide:trash", title: "Удалить правило?", text: entry?.name || "", yes: "Удалить",
    });
    if (!ok) return;
    return run(button,
      () => api(`/api/schedules/${encodeURIComponent(d.schedDel)}`, { method: "DELETE" }),
      () => {
        toast("правило удалено", "ok");
        render(true);
      });
  }
  // Снять задачу ночи: без подтверждения, как и «Ждут отправки» — это отмена своей же записи,
  // а не удаление чего-то, что потом не вернуть (текст можно написать заново).
  if (d.workDrop) {
    return run(button,
      () => api(`/api/pcs/${encodeURIComponent(activePc().id)}/justday/work/${encodeURIComponent(d.workDrop)}`,
        { method: "DELETE" }),
      (result) => {
        toast(result?.ok ? "Задача снята" : result?.error || "Не получилось", result?.ok ? "ok" : "err");
        render(true);
      });
  }

  /* --- «Ещё» --- */
  if (d.go) {
    location.hash = `#/${d.go}`;
    return;
  }
  if (button.id === "more-passkey") return withBusy(button, registerPasskey);
  if (button.id === "more-docs") {
    location.href = "/docs";
    return;
  }
  if (button.id === "more-logout") {
    const ok = await confirmSheet({ icon: "🚪", title: "Выйти?", yes: "Выйти" });
    if (!ok) return;
    await api("/api/auth/logout", { method: "POST" });
    location.reload();
    return;
  }
  if (button.id === "btn-refresh") {
    buzz(8);
    return render(true);
  }
});

document.addEventListener("change", (event) => {
  if (event.target.id === "sf-pc") fillActionSelect(null);
});

/* Слушатель на document, а не на форме: разметка пересоздаётся при каждой
   перерисовке, и обработчик на элементе умер бы вместе с ней. */
document.addEventListener("submit", async (event) => {
  if (event.target.id !== "sched-form") return;
  event.preventDefault();

  const days = [...document.querySelectorAll("#sf-days .day.on")].map((b) => Number(b.dataset.day));
  const actionId = el("sf-action").value;
  if (!actionId) {
    toast("нечего выполнять: у выбранного ПК нет доступных действий", "err");
    return;
  }

  const payload = {
    name: el("sf-name").value.trim(),
    at: el("sf-at").value,
    days,
    pc_id: el("sf-pc").value,
    action_id: actionId,
  };

  const submit = event.target.querySelector("button[type=submit]");
  await run(submit, async () => {
    if (state.form.editId) {
      await api(`/api/schedules/${encodeURIComponent(state.form.editId)}`, {
        method: "PATCH", body: JSON.stringify(payload),
      });
      toast("правило сохранено", "ok");
    } else {
      // Идентификатор пользователю не нужен: он служит адресом записи
      // в API и файле.
      payload.id = `s${Date.now().toString(36)}`;
      payload.enabled = true;
      await api("/api/schedules", { method: "POST", body: JSON.stringify(payload) });
      toast("правило добавлено", "ok");
    }
    state.form = { open: false, editId: null };
    await render(true);
  });
});

/* ==================================================== живые обновления == */

let eventSource = null;

function connectEvents() {
  eventSource?.close();
  eventSource = new EventSource("/api/events");
  eventSource.addEventListener("hello", () => {
    el("conn-status").textContent = "живое обновление";
  });
  eventSource.addEventListener("update", () => render());
  eventSource.onerror = () => {
    el("conn-status").textContent = "переподключение…";
    // Браузер переподключает EventSource сам; наша задача — не мешать.
  };
}

async function start() {
  syncChrome();
  await render(true);
  connectEvents();

  // Крупный заголовок уезжает при прокрутке, как в системных приложениях:
  // на маленьком экране место под содержимое дороже, чем название экрана.
  const view = el("view");
  view.addEventListener("scroll", () => {
    document.body.classList.toggle("scrolled", view.scrollTop > 14);
  }, { passive: true });
  // Подстраховка, если события не дойдут: редкий фоновый опрос.
  setInterval(() => {
    if (!document.hidden) render();
  }, 15000);
  setInterval(() => {
    if (!document.hidden) tickProgress();
  }, 1000);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) render();
  });
  // Телефон снова в сети — не ждём следующего опроса.
  window.addEventListener("online", () => render(true));
}

/* Оболочка в кэше: без неё приложение без связи вообще не открывалось —
   белый экран с ошибкой сети вместо пульта. */
function keepShellOffline() {
  if (!("serviceWorker" in navigator)) return;
  navigator.serviceWorker.register("/sw.js").catch((error) => {
    console.warn("[remo32] офлайн-режим недоступен:", error.message);
  });
}

(async () => {
  keepShellOffline();
  restoreState();
  // Без адреса в строке открываем экран, на котором ушли в прошлый раз.
  if (!location.hash) {
    const saved = store.get(KEY_ROUTE);
    location.replace(`#/${ROUTES[saved] ? saved : DEFAULT_ROUTE}`);
  }
  syncChrome();
  if (await refreshAuth()) await start();
})();
