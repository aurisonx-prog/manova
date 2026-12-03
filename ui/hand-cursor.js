// Manova · curseur main
// Affiche une petite main 3D à la place de la flèche, à partir de l'API WebSocket du moteur
// (docs/PROTOCOL.md, protocole v1). Aucune vision ici : le moteur décide, la main montre.
//
// Deux parties :
//   - HandCursorState : logique pure (messages du moteur -> ce qu'il faut afficher), testable sans navigateur.
//   - mountHandCursor : rendu dans une page (fenêtre de surcouche Tauri ou page de test).

/** Pose du moteur -> image du pack HAND_CURSOR. Les poses pas encore reconnues par le moteur sont prêtes. */
export const POSE_IMAGE = {
  open_palm: "palm",
  point: "point",
  pinch: "pinch",
  pinch_middle: "pinch_two",
  fist: "fist",
  victory: "victory",
  rock: "rock",
  thumb_up: "thumb_up",
  thumb_down: "thumb_down",
  unknown: "palm",
  // à venir côté moteur (phase 2) : déjà câblées
  pinch_three: "pinch_three",
  spread: "spread_open",
};

/** Point qui clique, en fraction de l'image (0..1). Il est posé exactement sur `frame.pointer`. */
export const HOTSPOTS = {
  palm: [0.5, 0.55],
  point: [0.42, 0.06],
  pinch: [0.23, 0.45],
  pinch_two: [0.46, 0.31],
  pinch_three: [0.49, 0.11],
  fist: [0.53, 0.55],
  victory: [0.5, 0.4],
  rock: [0.5, 0.45],
  thumb_up: [0.5, 0.5],
  thumb_down: [0.5, 0.5],
  spread_open: [0.41, 0.06],
  spread_closed: [0.41, 0.08],
  swipe: [0.55, 0.55],
};

const ENGAGE_S = 0.6; // engagement.palm_hold par défaut
const SWIPE_FLASH_S = 0.45;
const PRESS_FLASH_S = 0.25;
const TOAST_S = 0.9;

const TOASTS = {
  volume_up: "Volume +", volume_down: "Volume −", play_pause: "Lecture / pause", mute: "Muet",
  double_click: "Double-clic", next_track: "Suivant", previous_track: "Précédent",
  select: "OK", back: "Retour", home: "Accueil", menu: "Menu",
};

export class HandCursorState {
  constructor() {
    this.mode = "desktop";
    this.engaged = false;
    this.paused = false;
    this.hand = null;          // dernier frame.hand
    this.pointer = null;       // [x, y] 0..1, mode desktop
    this.lastImage = "palm";
    this.buttonDown = false;   // pincement tenu (clic ou glisser)
    this.lastPointerAtDown = null;
    this.pressAt = -1;         // horodatage local du dernier appui (animation)
    this.swipe = null;         // { dir, at }
    this.toast = null;         // { text, at }
    this.scrollAt = -1;
    this.pressImage = "pinch";
  }

  /** Applique un message du moteur. `now` = horloge locale en secondes. */
  apply(msg, now) {
    switch (msg.type) {
      case "hello":
      case "status": {
        const s = msg.type === "hello" ? msg.status : msg;
        if (s.mode) this.mode = s.mode;
        if (typeof s.engaged === "boolean") this.engaged = s.engaged;
        if (typeof s.paused === "boolean") this.paused = s.paused;
        break;
      }
      case "engagement":
        this.engaged = !!msg.engaged;
        if (!this.engaged) this.buttonDown = false;
        break;
      case "frame":
        this.hand = msg.hand || null;
        this.pointer = msg.pointer || null;
        if (typeof msg.engaged === "boolean") this.engaged = msg.engaged;
        break;
      case "gesture":
        if (msg.event === "swipe") this.swipe = { dir: msg.direction, at: now };
        if (msg.event === "hand_lost") this.buttonDown = false;
        break;
      case "intent":
        if (msg.kind === "button_down") {
          this.buttonDown = true; this.pressAt = now; this.lastPointerAtDown = this.pointer;
          this.pressImage = msg.button === "right" ? "pinch_two" : "pinch";
        }
        else if (msg.kind === "button_up") this.buttonDown = false;
        else if (msg.kind === "scroll") this.scrollAt = now;
        else if (msg.kind === "command") {
          if (msg.command === "click" || msg.command === "right_click" || msg.command === "double_click" || msg.command === "select") {
            this.pressAt = now;
            this.pressImage = msg.command === "right_click" ? "pinch_two" : "pinch";
          }
          if (TOASTS[msg.command]) this.toast = { text: TOASTS[msg.command], at: now };
        }
        break;
    }
  }

  /** Ce qu'il faut dessiner maintenant. */
  view(now) {
    const out = {
      visible: false, image: this.lastImage, opacity: 1, pointer: this.pointer,
      pressing: false, ripple: false, badge: null, engageProgress: 0, toast: null, mirror: false,
    };
    if (this.paused) return out; // en pause : la flèche système revient, la main disparaît
    if (this.toast && now - this.toast.at < TOAST_S) out.toast = this.toast.text;

    if (!this.hand) {
      // main perdue : on garde la dernière main, estompée, au même endroit
      out.visible = this.pointer != null || this.engaged;
      out.opacity = 0.4;
      out.badge = this.engaged ? "lost" : null;
      return out;
    }

    const pose = this.hand.pose;
    let image = POSE_IMAGE[pose] || "palm";

    if (!this.engaged) {
      // veille : paume estompée + anneau d'activation qui se remplit en 0,6 s
      out.visible = true;
      out.opacity = 0.55;
      out.image = "palm";
      out.engageProgress = pose === "open_palm" ? Math.min(1, (this.hand.pose_duration || 0) / ENGAGE_S) : 0;
      this.lastImage = "palm";
      return out;
    }

    // un balayage ne fait rien en mode bureau : on ne le montre qu'en TV et en présentation
    if (this.mode !== "desktop" && this.swipe && now - this.swipe.at < SWIPE_FLASH_S) {
      image = "swipe";
      out.mirror = this.swipe.dir === "left";
    }
    if (pose === "fist" && this.mode === "desktop") out.badge = "frozen";
    if (this.buttonDown) {
      out.pressing = true;
      const p0 = this.lastPointerAtDown, p1 = this.pointer;
      if (p0 && p1 && Math.hypot(p1[0] - p0[0], p1[1] - p0[1]) > 0.01) out.badge = "drag";
    }
    if (now - this.pressAt < PRESS_FLASH_S) { out.pressing = true; out.ripple = now - this.pressAt < 0.05; }
    // pendant un appui, la main montre toujours le pincement, même si la pose de l'image suivante n'est pas arrivée
    if (out.pressing && image !== "pinch_two") image = this.pressImage;
    if (now - this.scrollAt < 0.3) out.badge = "scroll";

    out.visible = true;
    out.image = image;
    this.lastImage = image;
    return out;
  }
}

/**
 * Monte le curseur dans `root` (élément plein écran, fond transparent).
 * options.url        : WebSocket du moteur (défaut ws://127.0.0.1:8765/ws)
 * options.assets     : dossier des images (défaut "./cursors")
 * options.size       : taille affichée en px CSS (24 = taille de la flèche Windows)
 * options.cursorPos  : facultatif, () => [x, y] en px écran : position réelle du curseur système
 *                      (dans Tauri). Sinon on lisse frame.pointer (30 Hz) comme le moteur à 120 Hz.
 * options.onMessage  : facultatif, (msg) => void : chaque message du moteur, après mise à jour de l'état.
 * options.onClose    : facultatif, () => void : connexion au moteur perdue (avant la reconnexion).
 */
export function mountHandCursor(root, options = {}) {
  const url = options.url || "ws://127.0.0.1:8765/ws";
  const assets = options.assets || "./cursors";
  const size = options.size || 24;
  const res = size <= 24 ? 48 : 96;
  const state = new HandCursorState();

  const el = document.createElement("div");
  el.className = "mnv-cursor";
  el.setAttribute("aria-hidden", "true");
  el.innerHTML = `
    <svg class="mnv-ring" viewBox="0 0 36 36"><circle cx="18" cy="18" r="15"/></svg>
    <img class="mnv-hand" alt="" draggable="false">
    <span class="mnv-ripple"></span>
    <span class="mnv-badge"></span>`;
  const toastEl = document.createElement("div");
  toastEl.className = "mnv-toast";
  root.append(el, toastEl);
  const img = el.querySelector(".mnv-hand"), ring = el.querySelector(".mnv-ring circle");
  const ripple = el.querySelector(".mnv-ripple"), badge = el.querySelector(".mnv-badge");
  el.style.setProperty("--s", size + "px");

  // préchargement : changer de pose ne doit jamais attendre le réseau
  for (const name of new Set(Object.values(POSE_IMAGE).concat(["swipe"]))) new Image().src = `${assets}/${name}@${res}.png`;

  let shown = null; // position lissée en px
  let ws, retry = 0;
  const connect = () => {
    ws = new WebSocket(url);
    ws.onopen = () => { retry = 0; ws.send(JSON.stringify({ type: "subscribe", topics: ["status", "frame", "gesture", "intent", "engagement"] })); };
    ws.onmessage = (e) => {
      const msg = JSON.parse(e.data);
      state.apply(msg, performance.now() / 1000);
      options.onMessage?.(msg);
    };
    ws.onclose = () => {
      options.onClose?.();
      setTimeout(connect, Math.min(5000, 500 * 2 ** retry++));
    };
  };
  connect();

  const BADGES = { frozen: "⏸", drag: "✥", scroll: "↕", lost: "?" };
  let lastImg = "";
  const frame = () => {
    const now = performance.now() / 1000;
    const v = state.view(now);
    el.style.display = v.visible ? "block" : "none";
    toastEl.textContent = v.toast || "";
    toastEl.style.opacity = v.toast ? 1 : 0;
    if (v.visible) {
      let target = null;
      if (options.cursorPos) target = options.cursorPos();
      else if (v.pointer) target = [v.pointer[0] * innerWidth, v.pointer[1] * innerHeight];
      else if (state.hand) target = [state.hand.palm[0] * innerWidth, state.hand.palm[1] * innerHeight];
      if (target) shown = !shown || options.cursorPos ? target : [shown[0] + (target[0] - shown[0]) * 0.35, shown[1] + (target[1] - shown[1]) * 0.35];
      if (shown) {
        const [hx, hy] = HOTSPOTS[v.image] || [0.5, 0.5];
        el.style.transform = `translate(${shown[0] - hx * size}px, ${shown[1] - hy * size}px)`;
        el.style.setProperty("--hx", hx * 100 + "%");
        el.style.setProperty("--hy", hy * 100 + "%");
      }
      if (v.image !== lastImg) { img.src = `${assets}/${v.image}@${res}.png`; lastImg = v.image; }
      el.style.opacity = v.opacity;
      el.classList.toggle("pressing", v.pressing);
      el.classList.toggle("mirror", v.mirror);
      if (v.ripple) { ripple.classList.remove("go"); void ripple.offsetWidth; ripple.classList.add("go"); }
      badge.textContent = v.badge ? BADGES[v.badge] : "";
      badge.style.display = v.badge ? "flex" : "none";
      ring.style.strokeDashoffset = String(94.25 * (1 - v.engageProgress));
      ring.parentNode.style.display = v.engageProgress > 0 && v.engageProgress < 1 ? "block" : "none";
    }
    requestAnimationFrame(frame);
  };
  requestAnimationFrame(frame);
  return { state, close: () => ws && ws.close() };
}

export const HAND_CURSOR_CSS = `
.mnv-cursor{position:fixed;left:0;top:0;width:var(--s);height:var(--s);pointer-events:none;z-index:2147483647;will-change:transform}
.mnv-hand{width:100%;height:100%;display:block;transform-origin:var(--hx) var(--hy);transition:transform .1s cubic-bezier(.3,.7,.2,1);
  filter:drop-shadow(1px 0 0 #fff) drop-shadow(-1px 0 0 #fff) drop-shadow(0 1px 0 #fff) drop-shadow(0 -1px 0 #fff)
         drop-shadow(.8px 0 0 rgba(27,26,34,.55)) drop-shadow(-.8px 0 0 rgba(27,26,34,.55)) drop-shadow(0 .8px 0 rgba(27,26,34,.55)) drop-shadow(0 -.8px 0 rgba(27,26,34,.55))
         drop-shadow(0 1px 1.5px rgba(0,0,0,.3))}
.mnv-cursor.pressing .mnv-hand{transform:scale(.88)}
.mnv-cursor.mirror .mnv-hand{transform:scaleX(-1)}
.mnv-ripple{position:absolute;left:var(--hx);top:var(--hy);width:10px;height:10px;margin:-5px 0 0 -5px;border-radius:50%;border:2px solid #f06bc0;opacity:0}
.mnv-ripple.go{animation:mnv-ripple .45s ease-out}
@keyframes mnv-ripple{from{transform:scale(.5);opacity:1}to{transform:scale(2.6);opacity:0}}
.mnv-badge{position:absolute;left:72%;top:70%;min-width:12px;height:12px;padding:0 2px;border-radius:6px;background:#1b1a22;color:#fff;border:1px solid #fff;font:700 8px/1 system-ui;display:none;align-items:center;justify-content:center}
.mnv-ring{position:absolute;inset:-35%;width:170%;height:170%;transform:rotate(-90deg);display:none}
.mnv-ring circle{fill:none;stroke:#f06bc0;stroke-width:3;stroke-linecap:round;stroke-dasharray:94.25;stroke-dashoffset:94.25}
.mnv-toast{position:fixed;left:50%;bottom:48px;transform:translateX(-50%);padding:8px 16px;border-radius:999px;background:rgba(27,26,34,.92);color:#fff;font:600 14px system-ui;opacity:0;transition:opacity .15s;pointer-events:none}
@media (prefers-reduced-motion:reduce){.mnv-hand{transition:none}.mnv-ripple.go{animation-duration:.01s}}
`;
