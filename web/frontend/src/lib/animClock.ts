/**
 * Shared low-frequency animation clock (Alma p3_animclock pattern).
 * - Foreground tab: 25fps (40ms interval)
 * - Background tab: 10fps (100ms interval)
 * - Reduced motion (`data-motion="reduced"` or `prefers-reduced-motion: reduce`): paused (no timer ticks)
 * - Automatically starts when first subscriber attaches and stops when last detaches.
 */

export type AnimClockListener = (now: number, dt: number) => void;

const FG_INTERVAL_MS = 40; // 25 fps
const BG_INTERVAL_MS = 100; // 10 fps

function isReducedMotion(): boolean {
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

function isHidden(): boolean {
  return typeof document !== "undefined" && document.visibilityState === "hidden";
}

export class AnimClock {
  private listeners = new Set<AnimClockListener>();
  private timer: number | null = null;
  private lastTick = 0;
  private runningInterval = 0;
  private listeningVisibility = false;

  private onVisibilityOrMotionChange = () => {
    this.syncTimer();
  };

  subscribe(listener: AnimClockListener): () => void {
    this.listeners.add(listener);
    if (!this.listeningVisibility && typeof document !== "undefined") {
      document.addEventListener("visibilitychange", this.onVisibilityOrMotionChange);
      this.listeningVisibility = true;
    }
    this.syncTimer();
    return () => {
      this.listeners.delete(listener);
      if (this.listeners.size === 0) {
        this.stop();
        if (this.listeningVisibility && typeof document !== "undefined") {
          document.removeEventListener("visibilitychange", this.onVisibilityOrMotionChange);
          this.listeningVisibility = false;
        }
      }
    };
  }

  get subscriberCount(): number {
    return this.listeners.size;
  }

  get intervalMs(): number {
    return this.runningInterval;
  }

  tick(now = Date.now()): void {
    const dt = this.lastTick ? Math.max(0, now - this.lastTick) : 0;
    this.lastTick = now;
    for (const listener of this.listeners) {
      listener(now, dt);
    }
  }

  private stop(): void {
    if (this.timer !== null) {
      window.clearInterval(this.timer);
      this.timer = null;
    }
    this.runningInterval = 0;
    this.lastTick = 0;
  }

  syncTimer(): void {
    if (typeof window === "undefined" || this.listeners.size === 0 || isReducedMotion()) {
      this.stop();
      return;
    }
    const desired = isHidden() ? BG_INTERVAL_MS : FG_INTERVAL_MS;
    if (this.timer !== null && this.runningInterval === desired) return;
    this.stop();
    this.lastTick = Date.now();
    this.runningInterval = desired;
    this.timer = window.setInterval(() => this.tick(), desired);
  }
}

export const sharedAnimClock = new AnimClock();
