// The playhead lives outside React state so playback never re-renders the editor (60 fps without lag).
type Fn = (t: number) => void;
let cur = 0;
const subs = new Set<Fn>();
export const timeStore = {
  get: () => cur,
  set(t: number) {
    if (t === cur) return;
    cur = t;
    subs.forEach((f) => f(t));
  },
  sub(f: Fn) {
    subs.add(f);
    return () => { subs.delete(f); };
  },
};

import { useEffect, useState } from "react";
/** Time as React state, throttled (for small UI parts that must show it). */
export function useTime(fps = 12): number {
  const [t, setT] = useState(cur);
  useEffect(() => {
    let last = 0, pend = 0;
    const un = timeStore.sub((x) => {
      const now = performance.now();
      if (now - last > 1000 / fps) { last = now; setT(x); }
      else { clearTimeout(pend); pend = window.setTimeout(() => setT(timeStore.get()), 1000 / fps); }
    });
    return () => { un(); clearTimeout(pend); };
  }, [fps]);
  return t;
}
