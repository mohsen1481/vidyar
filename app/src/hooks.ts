import { useEffect, useRef } from "react";

/** Toggles the "active" class on the child [data-i] whose [s,e) contains `time`, without re-rendering the list. */
export function useActiveIndex<T extends { s: number; e: number }>(items: T[], time: number, scroll = true) {
  const ref = useRef<HTMLDivElement>(null);
  const prev = useRef<number>(-1);
  useEffect(() => {
    // binary search
    let lo = 0, hi = items.length - 1, idx = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (items[mid].s <= time) { idx = mid; lo = mid + 1; } else hi = mid - 1;
    }
    if (idx >= 0 && time >= items[idx].e) idx = -1;
    if (idx === prev.current || !ref.current) return;
    ref.current.querySelector(`[data-i="${prev.current}"]`)?.classList.remove("active");
    if (idx >= 0) {
      const el = ref.current.querySelector(`[data-i="${idx}"]`) as HTMLElement | null;
      el?.classList.add("active");
      if (scroll && el) {
        const box = ref.current;
        const top = el.offsetTop - box.offsetTop;
        if (top < box.scrollTop || top > box.scrollTop + box.clientHeight - 40) box.scrollTop = top - box.clientHeight / 3;
      }
    }
    prev.current = idx;
  }, [items, time, scroll]);
  return ref;
}
