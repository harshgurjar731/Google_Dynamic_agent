/**
 * The landing page's motion in one place. Elements opt in with `data-a="…"` attributes; the
 * choreography uses GSAP, ScrollTrigger and SplitText inside one `gsap.matchMedia()` context.
 * Reduced motion gives the finished page at once; pointer effects apply only on fine pointers;
 * everything is reverted on unmount; ScrollTrigger is refreshed after every trigger exists and
 * again once the fonts settle.
 */
import type { RefObject } from "react";

import { gsap, ScrollTrigger, SplitText, useGSAP } from "@/lib/gsap";

type Root = HTMLElement;
const all = <T extends Element = HTMLElement>(root: Root, sel: string) =>
  Array.from(root.querySelectorAll<T & HTMLElement>(sel));

function splitReveal(el: HTMLElement, opts: { delay?: number; scroll?: boolean } = {}) {
  const split = SplitText.create(el, { type: "words", mask: "words", wordsClass: "split-word" });
  return gsap.from(split.words, {
    yPercent: 110,
    duration: 0.9,
    ease: "expo.out",
    stagger: 0.045,
    delay: opts.delay ?? 0,
    ...(opts.scroll ? { scrollTrigger: { trigger: el, start: "top 85%" } } : {}),
  });
}

function hero(root: Root) {
  root.classList.remove("landing-pending");
  const tl = gsap.timeline({ defaults: { ease: "expo.out" } });
  const title = root.querySelector<HTMLElement>("[data-a=hero-title]");
  if (title) {
    const split = SplitText.create(title, {
      type: "words",
      mask: "words",
      wordsClass: "split-word",
    });
    tl.from(split.words, { yPercent: 110, duration: 1, stagger: 0.06 });
  }
  tl.from(all(root, "[data-a=hero-sub]"), { y: 20, autoAlpha: 0, duration: 0.8 }, "-=0.6")
    .from(
      all(root, "[data-a=hero-cta] > *"),
      { y: 14, autoAlpha: 0, duration: 0.6, stagger: 0.08 },
      "-=0.5",
    )
    .from(
      all(root, "[data-a=hero-visual]"),
      { y: 40, autoAlpha: 0, scale: 0.97, duration: 1.1 },
      "-=0.6",
    )
    .add(() => root.dispatchEvent(new CustomEvent("landing:hero-done")));
}

function parallax(root: Root) {
  for (const el of all(root, "[data-a=parallax]")) {
    const speed = Number(el.dataset["speed"] ?? 0.2);
    gsap.to(el, {
      yPercent: -30 * speed,
      ease: "none",
      scrollTrigger: { trigger: el, scrub: true },
    });
  }
}

function marquee(root: Root) {
  for (const track of all(root, "[data-a=marquee]")) {
    gsap.to(track, { xPercent: -50, duration: 40, ease: "none", repeat: -1 });
  }
}

function headings(root: Root) {
  for (const el of all(root, "[data-a=heading]")) splitReveal(el, { scroll: true });
}

function reveals(root: Root) {
  for (const el of all(root, "[data-a=reveal]")) {
    gsap.from(el, {
      y: 28,
      autoAlpha: 0,
      duration: 0.8,
      ease: "power3.out",
      scrollTrigger: { trigger: el, start: "top 88%" },
    });
  }
}

function cards(root: Root) {
  for (const group of all(root, "[data-a=cards]")) {
    gsap.from(group.children, {
      y: 36,
      autoAlpha: 0,
      duration: 0.7,
      stagger: 0.08,
      ease: "power3.out",
      scrollTrigger: { trigger: group, start: "top 85%" },
    });
  }
}

function sideCards(root: Root) {
  for (const el of all(root, "[data-a=side-card]")) {
    const from = el.dataset["side"] === "right" ? 40 : -40;
    gsap.from(el, {
      x: from,
      autoAlpha: 0,
      duration: 0.8,
      ease: "power3.out",
      scrollTrigger: { trigger: el, start: "top 85%" },
    });
  }
}

function solution(root: Root) {
  const steps = all(root, "[data-a=solution-step]");
  if (!steps.length) return;
  gsap.from(steps, {
    y: 30,
    autoAlpha: 0,
    stagger: 0.15,
    duration: 0.8,
    ease: "power3.out",
    scrollTrigger: { trigger: steps[0]!.parentElement, start: "top 80%" },
  });
}

function bento(root: Root) {
  for (const grid of all(root, "[data-a=bento]")) {
    gsap.from(grid.children, {
      scale: 0.94,
      autoAlpha: 0,
      duration: 0.7,
      stagger: { each: 0.06, from: "center" },
      ease: "back.out(1.4)",
      scrollTrigger: { trigger: grid, start: "top 82%" },
    });
  }
}

function manifesto(root: Root) {
  const words = all(root, ".manifesto-word");
  if (!words.length) return;
  ScrollTrigger.create({
    trigger: root.querySelector("[data-a=manifesto]"),
    start: "top 75%",
    end: "bottom 45%",
    scrub: true,
    onUpdate: (self) => {
      const lit = Math.round(self.progress * words.length);
      words.forEach((w, i) => w.classList.toggle("is-lit", i < lit));
    },
  });
}

function iris(root: Root) {
  for (const el of all(root, "[data-a=iris]")) {
    gsap.fromTo(
      el,
      { clipPath: "circle(12% at 50% 50%)" },
      {
        clipPath: "circle(75% at 50% 50%)",
        ease: "none",
        scrollTrigger: { trigger: el, start: "top 85%", end: "top 25%", scrub: true },
      },
    );
  }
}

function stack(root: Root) {
  const items = all(root, "[data-a=stack-item]");
  items.forEach((el, i) => {
    gsap.from(el, {
      y: 60 + i * 10,
      autoAlpha: 0,
      duration: 0.8,
      ease: "power3.out",
      scrollTrigger: { trigger: el, start: "top 90%" },
    });
  });
}

function productPinned(root: Root) {
  const section = root.querySelector<HTMLElement>("[data-a=product]");
  if (!section) return;
  const captions = all(section, "[data-a=product-caption]");
  const tl = gsap.timeline({
    scrollTrigger: {
      trigger: section,
      start: "top top",
      end: `+=${captions.length * 400}`,
      pin: true,
      scrub: true,
    },
  });
  captions.forEach((c, i) => {
    if (i) tl.from(c, { autoAlpha: 0, y: 30 }).to(captions[i - 1]!, { autoAlpha: 0.25 }, "<");
  });
}

function productStatic(root: Root) {
  for (const c of all(root, "[data-a=product-caption]")) {
    gsap.from(c, {
      autoAlpha: 0,
      y: 20,
      duration: 0.7,
      scrollTrigger: { trigger: c, start: "top 88%" },
    });
  }
}

function horizontal(root: Root) {
  const wrap = root.querySelector<HTMLElement>("[data-a=horizontal]");
  const track = wrap?.querySelector<HTMLElement>("[data-a=horizontal-track]");
  if (!wrap || !track) return;
  gsap.to(track, {
    x: () => -(track.scrollWidth - wrap.clientWidth),
    ease: "none",
    scrollTrigger: {
      trigger: wrap,
      start: "top top",
      end: () => `+=${track.scrollWidth - wrap.clientWidth}`,
      pin: true,
      scrub: true,
      invalidateOnRefresh: true,
    },
  });
}

function tilt(root: Root): () => void {
  const offs: Array<() => void> = [];
  for (const el of all(root, "[data-a=tilt]")) {
    const move = (e: PointerEvent) => {
      const r = el.getBoundingClientRect();
      const x = (e.clientX - r.left) / r.width - 0.5;
      const y = (e.clientY - r.top) / r.height - 0.5;
      gsap.to(el, { rotateY: x * 8, rotateX: -y * 8, transformPerspective: 900, duration: 0.4 });
      el.style.setProperty("--x", `${(x + 0.5) * 100}%`);
      el.style.setProperty("--y", `${(y + 0.5) * 100}%`);
    };
    const leave = () => gsap.to(el, { rotateX: 0, rotateY: 0, duration: 0.6 });
    el.addEventListener("pointermove", move);
    el.addEventListener("pointerleave", leave);
    offs.push(() => {
      el.removeEventListener("pointermove", move);
      el.removeEventListener("pointerleave", leave);
    });
  }
  return () => offs.forEach((f) => f());
}

function magnetic(root: Root): () => void {
  const offs: Array<() => void> = [];
  for (const el of all(root, "[data-a=magnetic]")) {
    const move = (e: PointerEvent) => {
      const r = el.getBoundingClientRect();
      gsap.to(el, {
        x: (e.clientX - r.left - r.width / 2) * 0.25,
        y: (e.clientY - r.top - r.height / 2) * 0.25,
        duration: 0.3,
      });
    };
    const leave = () => gsap.to(el, { x: 0, y: 0, duration: 0.5, ease: "elastic.out(1, 0.4)" });
    el.addEventListener("pointermove", move);
    el.addEventListener("pointerleave", leave);
    offs.push(() => {
      el.removeEventListener("pointermove", move);
      el.removeEventListener("pointerleave", leave);
    });
  }
  return () => offs.forEach((f) => f());
}

function progressBar(root: Root) {
  const bar = root.querySelector<HTMLElement>("[data-a=progress]");
  if (bar)
    gsap.fromTo(
      bar,
      { scaleX: 0 },
      {
        scaleX: 1,
        ease: "none",
        transformOrigin: "left",
        scrollTrigger: { start: 0, end: "max", scrub: true },
      },
    );
}

function closingCta(root: Root) {
  const el = root.querySelector<HTMLElement>("[data-a=closing]");
  if (el)
    gsap.from(el, {
      scale: 0.92,
      autoAlpha: 0,
      duration: 1,
      ease: "expo.out",
      scrollTrigger: { trigger: el, start: "top 80%" },
    });
}

function smoothAnchors(root: Root): () => void {
  const click = (e: MouseEvent) => {
    const a = (e.target as HTMLElement).closest<HTMLAnchorElement>("a[href^='#']");
    if (!a) return;
    const target = root.querySelector(a.getAttribute("href") ?? "");
    if (!target) return;
    e.preventDefault();
    gsap.to(window, { scrollTo: { y: target, offsetY: 72 }, duration: 0.9, ease: "power3.inOut" });
  };
  root.addEventListener("click", click);
  return () => root.removeEventListener("click", click);
}

export function useLandingMotion(ref: RefObject<HTMLElement | null>): void {
  useGSAP(
    () => {
      const root = ref.current;
      if (!root) return;
      const mm = gsap.matchMedia();
      mm.add(
        {
          reduce: "(prefers-reduced-motion: reduce)",
          fine: "(pointer: fine)",
          wide: "(min-width: 1024px)",
        },
        (ctx) => {
          const { reduce, fine, wide } = ctx.conditions as {
            reduce: boolean;
            fine: boolean;
            wide: boolean;
          };
          if (reduce) {
            root.classList.remove("landing-pending");
            all(root, ".manifesto-word").forEach((w) => w.classList.add("is-lit"));
            root.dispatchEvent(new CustomEvent("landing:hero-done"));
            return;
          }
          hero(root);
          parallax(root);
          marquee(root);
          headings(root);
          reveals(root);
          cards(root);
          sideCards(root);
          solution(root);
          bento(root);
          manifesto(root);
          iris(root);
          stack(root);
          if (wide) {
            productPinned(root);
            horizontal(root);
          } else productStatic(root);
          progressBar(root);
          closingCta(root);
          const offs = [smoothAnchors(root)];
          if (fine) offs.push(tilt(root), magnetic(root));
          ScrollTrigger.refresh();
          void document.fonts?.ready.then(() => ScrollTrigger.refresh());
          return () => offs.forEach((f) => f());
        },
      );
      return () => mm.revert();
    },
    { scope: ref },
  );
}
