import { useEffect, useState } from "react";

export type PresencePhase = "entering" | "entered" | "exiting";

export interface AnimatePresenceState {
  shouldRender: boolean;
  phase: PresencePhase;
}

function prefersReducedMotion(): boolean {
  if (typeof window === "undefined") return false;
  if (document.documentElement?.dataset?.motion === "reduced") return true;
  if (typeof window.matchMedia === "function") {
    try {
      return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    } catch {
      return false;
    }
  }
  return false;
}

/**
 * Zero-dependency CSS exit animation presence hook (OpenHanako pattern).
 * Keeps the element mounted during `exitMs` with `phase === "exiting"` so
 * CSS transitions/keyframes can finish cleanly before unmounting.
 */
export function useAnimatePresence(open: boolean, exitMs = 120): AnimatePresenceState {
  const [shouldRender, setShouldRender] = useState(open);
  const [phase, setPhase] = useState<PresencePhase>(open ? "entered" : "exiting");

  useEffect(() => {
    const reduced = prefersReducedMotion();
    if (open) {
      setShouldRender(true);
      if (reduced) {
        setPhase("entered");
        return;
      }
      setPhase("entering");
      const raf = typeof window.requestAnimationFrame === "function"
        ? window.requestAnimationFrame(() => setPhase("entered"))
        : window.setTimeout(() => setPhase("entered"), 16);
      return () => {
        if (typeof window.cancelAnimationFrame === "function") {
          window.cancelAnimationFrame(raf);
        } else {
          window.clearTimeout(raf);
        }
      };
    }

    if (!shouldRender) return;
    if (reduced || exitMs <= 0) {
      setPhase("exiting");
      setShouldRender(false);
      return;
    }
    setPhase("exiting");
    const timer = window.setTimeout(() => {
      setShouldRender(false);
    }, exitMs);
    return () => window.clearTimeout(timer);
  }, [exitMs, open, shouldRender]);

  return { shouldRender, phase };
}
