/** GSAP for the app: plugin registration, a page-settle transition and the sign-in intro. Browser only. */
import { useRef, type RefObject } from "react";
import { gsap } from "gsap";
import { ScrollTrigger } from "gsap/ScrollTrigger";
import { ScrollToPlugin } from "gsap/ScrollToPlugin";
import { SplitText } from "gsap/SplitText";
import { useGSAP } from "@gsap/react";

if (typeof window !== "undefined") {
  gsap.registerPlugin(ScrollTrigger, SplitText, ScrollToPlugin, useGSAP);
}

export { gsap, ScrollTrigger, SplitText, ScrollToPlugin, useGSAP };

export const MAX_STAGGERED = 14;

export function reducedMotion(): boolean {
  if (typeof window === "undefined") return true;
  try {
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  } catch {
    return false;
  }
}

/** The page lifts in, then up to 14 cards stagger in. Only on a route change. */
export function usePageTransition(ref: RefObject<HTMLElement | null>, routeKey: string): void {
  const last = useRef<string | null>(null);
  useGSAP(
    () => {
      const el = ref.current;
      if (!el || last.current === routeKey) return;
      last.current = routeKey;
      if (reducedMotion()) {
        gsap.set(el, { autoAlpha: 1, y: 0 });
        return;
      }
      const tl = gsap.timeline();
      tl.fromTo(
        el,
        { autoAlpha: 0, y: 10 },
        { autoAlpha: 1, y: 0, duration: 0.38, ease: "power2.out", clearProps: "transform" },
      );
      const cards = Array.from(el.querySelectorAll<HTMLElement>(".glass, [data-enter]")).slice(
        0,
        MAX_STAGGERED,
      );
      if (cards.length) {
        tl.fromTo(
          cards,
          { autoAlpha: 0, y: 14 },
          {
            autoAlpha: 1,
            y: 0,
            duration: 0.45,
            stagger: 0.035,
            ease: "power2.out",
            clearProps: "transform,opacity,visibility",
          },
          "-=0.22",
        );
      }
    },
    { dependencies: [routeKey], scope: ref },
  );
}

/** The sign-in screen intro. `auth-pending` hides the elements until the animation starts. */
export function useAuthIntro(ref: RefObject<HTMLElement | null>): void {
  useGSAP(
    () => {
      const el = ref.current;
      if (!el) return;
      el.classList.remove("auth-pending");
      if (reducedMotion()) return;
      const tl = gsap.timeline({ defaults: { ease: "expo.out" } });
      const title = el.querySelector<HTMLElement>("[data-auth=title]");
      if (title) {
        const split = SplitText.create(title, { type: "words", mask: "words" });
        tl.from(split.words, { yPercent: 110, duration: 0.9, stagger: 0.05 });
      }
      const points = el.querySelectorAll("[data-auth=point]");
      if (points.length)
        tl.from(points, { x: -16, autoAlpha: 0, duration: 0.6, stagger: 0.07 }, "-=0.55");
      const form = el.querySelector("[data-auth=form]");
      if (form) {
        tl.from(form, { y: 24, autoAlpha: 0, duration: 0.7 }, "-=0.5");
        const fields = form.querySelectorAll("[data-auth=field]");
        if (fields.length)
          tl.from(fields, { y: 10, autoAlpha: 0, duration: 0.5, stagger: 0.06 }, "-=0.45");
      }
      el.querySelectorAll<HTMLElement>("[data-auth=glow]").forEach((g) => {
        gsap.to(g, {
          x: gsap.utils.random(-40, 40),
          y: gsap.utils.random(-30, 30),
          duration: 8,
          ease: "sine.inOut",
          yoyo: true,
          repeat: -1,
        });
      });
    },
    { scope: ref },
  );
}
