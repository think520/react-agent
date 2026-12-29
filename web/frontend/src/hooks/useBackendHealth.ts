import { useCallback, useEffect, useRef, useState } from "react";

import { api } from "../lib/api";

export type BackendState = "connected" | "disconnected" | "reconnecting";

const RETRY_DELAYS_MS = [2000, 5000, 10000, 30000];
const HEARTBEAT_MS = 30000;
const SILENT_GRACE_MS = 1500;
const MANUAL_RETRY_MS = 10000;

/**
 * 后端连通性：启动探活、单链退避重连、30 秒心跳与 1.5s 静默宽限 / 10s 手动重试。
 * - 防重叠：同一时刻只允许一条 check/timer 链路，消除 >30s 断线时的无限重连泄漏。
 * - 冷启动自动恢复：断线后首次探活成功时自动触发 `onReconnected` 刷新设置与资料库。
 */
export function useBackendHealth(onReconnected?: () => Promise<unknown> | void) {
  const [state, setState] = useState<BackendState>("connected");
  const [attempt, setAttempt] = useState(0);
  const [showBanner, setShowBanner] = useState(false);
  const [showManualRetry, setShowManualRetry] = useState(false);
  const onReconnectedRef = useRef(onReconnected);

  useEffect(() => {
    onReconnectedRef.current = onReconnected;
  }, [onReconnected]);

  useEffect(() => {
    let cancelled = false;
    let inFlight = false;
    let retryTimer: number | undefined;
    let graceTimer: number | undefined;
    let manualTimer: number | undefined;
    let hadFailure = false;

    const clearRetry = () => {
      if (retryTimer !== undefined) {
        window.clearTimeout(retryTimer);
        retryTimer = undefined;
      }
    };

    const clearGraceTimers = () => {
      if (graceTimer !== undefined) {
        window.clearTimeout(graceTimer);
        graceTimer = undefined;
      }
      if (manualTimer !== undefined) {
        window.clearTimeout(manualTimer);
        manualTimer = undefined;
      }
    };

    const startGraceTimers = () => {
      if (graceTimer === undefined) {
        graceTimer = window.setTimeout(() => {
          if (!cancelled) setShowBanner(true);
        }, SILENT_GRACE_MS);
      }
      if (manualTimer === undefined) {
        manualTimer = window.setTimeout(() => {
          if (!cancelled) setShowManualRetry(true);
        }, MANUAL_RETRY_MS);
      }
    };

    const check = async (tries = 0) => {
      if (cancelled || inFlight) return;
      inFlight = true;
      clearRetry();
      try {
        await api.health();
        if (cancelled) return;
        const recovered = hadFailure;
        hadFailure = false;
        clearGraceTimers();
        setState("connected");
        setAttempt(0);
        setShowBanner(false);
        setShowManualRetry(false);
        if (recovered) {
          void onReconnectedRef.current?.();
        }
      } catch {
        if (cancelled) return;
        hadFailure = true;
        setState("disconnected");
        setAttempt(tries + 1);
        startGraceTimers();
        retryTimer = window.setTimeout(() => {
          if (cancelled) return;
          setState("reconnecting");
          void check(tries + 1);
        }, RETRY_DELAYS_MS[Math.min(tries, RETRY_DELAYS_MS.length - 1)]);
      } finally {
        inFlight = false;
      }
    };

    void check();
    const interval = window.setInterval(() => {
      // Only probe on heartbeat when not already in an active retry loop.
      if (cancelled || inFlight || retryTimer !== undefined) return;
      void api.health().catch(() => void check(0));
    }, HEARTBEAT_MS);

    return () => {
      cancelled = true;
      window.clearInterval(interval);
      clearRetry();
      clearGraceTimers();
    };
  }, []);

  const reconnect = useCallback(async () => {
    setState("reconnecting");
    try {
      await api.health();
      setState("connected");
      setAttempt(0);
      setShowBanner(false);
      setShowManualRetry(false);
      await onReconnectedRef.current?.();
    } catch {
      setState("disconnected");
      setShowBanner(true);
      setShowManualRetry(true);
    }
  }, []);

  return { state, attempt, showBanner, showManualRetry, reconnect };
}
