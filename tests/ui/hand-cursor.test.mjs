// npm test   (ou : node --test tests/ui/) : aucun moteur ni navigateur nécessaire
import test from "node:test";
import assert from "node:assert/strict";
import { HandCursorState, POSE_IMAGE, HOTSPOTS } from "../../ui/hand-cursor.js";

const hand = (pose, extra = {}) => ({ pose, palm: [0.5, 0.5], landmarks: [], pose_duration: 0, ...extra });
const frame = (pose, pointer = [0.5, 0.5], extra) => ({ type: "frame", engaged: true, pointer, hand: pose ? hand(pose, extra) : null });

test("chaque image a un point actif", () => {
  for (const img of new Set([...Object.values(POSE_IMAGE), "swipe", "spread_closed"])) assert.ok(HOTSPOTS[img], img);
});

test("veille : paume estompée et anneau d'activation", () => {
  const s = new HandCursorState();
  s.apply({ type: "frame", engaged: false, pointer: null, hand: hand("open_palm", { pose_duration: 0.3 }) }, 0);
  const v = s.view(0);
  assert.equal(v.image, "palm");
  assert.equal(v.opacity, 0.55);
  assert.equal(v.engageProgress, 0.5);
});

test("une pose par image", () => {
  const s = new HandCursorState();
  for (const [pose, img] of [["point", "point"], ["victory", "victory"], ["rock", "rock"], ["thumb_down", "thumb_down"]]) {
    s.apply(frame(pose), 0);
    assert.equal(s.view(0).image, img);
  }
});

test("clic : la main pince même si la pose n'a pas encore suivi", () => {
  const s = new HandCursorState();
  s.apply(frame("open_palm"), 0);
  s.apply({ type: "intent", kind: "button_down", button: "left" }, 1);
  const v = s.view(1);
  assert.equal(v.image, "pinch");
  assert.ok(v.pressing && v.ripple);
});

test("clic droit : pouce + majeur", () => {
  const s = new HandCursorState();
  s.apply(frame("pinch_middle"), 0);
  s.apply({ type: "intent", kind: "button_down", button: "right" }, 1);
  assert.equal(s.view(1).image, "pinch_two");
});

test("glisser : badge dès que le pointeur bouge, pincement tenu", () => {
  const s = new HandCursorState();
  s.apply(frame("pinch", [0.5, 0.5]), 0);
  s.apply({ type: "intent", kind: "button_down", button: "left" }, 0);
  s.apply(frame("pinch", [0.6, 0.5]), 1);
  assert.equal(s.view(1).badge, "drag");
  s.apply({ type: "intent", kind: "button_up", button: "left" }, 2);
  assert.equal(s.view(3).pressing, false);
});

test("poing en mode bureau : curseur figé", () => {
  const s = new HandCursorState();
  s.apply(frame("fist"), 0);
  assert.equal(s.view(0).badge, "frozen");
});

test("balayage : montré en TV, ignoré en mode bureau", () => {
  const s = new HandCursorState();
  s.apply(frame("open_palm"), 0);
  s.apply({ type: "gesture", event: "swipe", direction: "left" }, 0);
  assert.equal(s.view(0.1).image, "palm");
  s.apply({ type: "status", mode: "tv", engaged: true, paused: false }, 0.1);
  s.apply({ type: "gesture", event: "swipe", direction: "left" }, 0.1);
  const v = s.view(0.2);
  assert.equal(v.image, "swipe");
  assert.equal(v.mirror, true);
});

test("main perdue : dernière main estompée ; pause : rien", () => {
  const s = new HandCursorState();
  s.apply(frame("point"), 0);
  s.view(0);
  s.apply(frame(null), 1);
  const v = s.view(1);
  assert.equal(v.image, "point");
  assert.equal(v.opacity, 0.4);
  s.apply({ type: "status", mode: "desktop", engaged: true, paused: true }, 2);
  assert.equal(s.view(2).visible, false);
});

test("retour visuel des commandes", () => {
  const s = new HandCursorState();
  s.apply(frame("thumb_up"), 0);
  s.apply({ type: "intent", kind: "command", command: "volume_up", repeat: true }, 0);
  assert.equal(s.view(0.1).toast, "Volume +");
});
