// Branche HandCursorState sur un moteur lancé (ex. `horizonx demo --mode desktop`) et résume ce que la main afficherait.
// Usage : npm run probe -- [ws://127.0.0.1:8765/ws] [durée en s]
import { HandCursorState } from "../ui/hand-cursor.js";
const url = process.argv[2] || "ws://127.0.0.1:8765/ws";
const secs = Number(process.argv[3] || 14);
const st = new HandCursorState();
const ws = new WebSocket(url);
const seen = []; let last = ""; const t0 = Date.now()/1000; let frames = 0, withPointer = 0;
ws.onmessage = (e) => {
  const m = JSON.parse(e.data); const now = Date.now()/1000;
  if (m.type === "frame") { frames++; if (m.pointer) withPointer++; }
  st.apply(m, now);
  const v = st.view(now);
  const key = `${v.visible?"visible":"caché"} image=${v.image} op=${v.opacity}${v.pressing?" APPUI":""}${v.badge?" badge="+v.badge:""}${v.engageProgress>0&&v.engageProgress<1?" activation":""}${v.toast?" toast="+v.toast:""}`;
  if (key !== last) { seen.push(`${(now-t0).toFixed(1)}s ${key}`); last = key; }
};
setTimeout(() => { console.log(seen.join("\n")); console.log(`frames=${frames} avec pointer=${withPointer} mode=${st.mode}`); process.exit(0); }, secs*1000);
