/** Full screen for one element: the Fullscreen API, falling back to covering the window. */
import { useCallback, useEffect, useState, type RefObject } from "react";

export function useFullscreen(ref: RefObject<HTMLElement | null>) {
  const [isNative, setNative] = useState(false);
  const [isFallback, setFallback] = useState(false);

  useEffect(() => {
    const onChange = () =>
      setNative(!!document.fullscreenElement && document.fullscreenElement === ref.current);
    document.addEventListener("fullscreenchange", onChange);
    return () => document.removeEventListener("fullscreenchange", onChange);
  }, [ref]);

  useEffect(() => {
    if (!isFallback) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setFallback(false);
    };
    document.addEventListener("keydown", onKey);
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = prev;
    };
  }, [isFallback]);

  const toggle = useCallback(async () => {
    if (isFallback) {
      setFallback(false);
      return;
    }
    if (document.fullscreenElement) {
      try {
        await document.exitFullscreen();
      } catch {
        /* ignore */
      }
      return;
    }
    const el = ref.current;
    if (el && typeof el.requestFullscreen === "function" && document.fullscreenEnabled) {
      try {
        await el.requestFullscreen();
        return;
      } catch {
        /* refused: fall through */
      }
    }
    setFallback(true);
  }, [isFallback, ref]);

  return { isFullscreen: isNative || isFallback, isFallback, toggle };
}
