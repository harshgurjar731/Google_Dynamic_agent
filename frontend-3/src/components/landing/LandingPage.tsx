/**
 * The public marketing landing page, shown at `/` to signed-out visitors and at `/welcome`: the
 * hero, the sections, the sign-in calls to action and a theme toggle. The `landing-pending` class
 * hides the hero until GSAP takes over, which avoids a flash.
 */
import { useRef } from "react";
import { Link } from "@tanstack/react-router";
import { ArrowRight, Sparkles } from "lucide-react";

import { ThemeToggle } from "@/components/layout/ThemeToggle";
import { Button } from "@/components/ui/button";
import { PROVIDER } from "@/lib/provider";
import { useUiConfig } from "@/lib/uiConfig";

import { useLandingMotion } from "./motion";
import {
  Bento,
  IntegrationStrip,
  Integrations,
  Manifesto,
  Personas,
  Problem,
  ProductReveal,
  Security,
  Solution,
  UseCases,
} from "./sections";
import { LiveBuild } from "./visuals";

const NAV = [
  { href: "#solution", label: "How it works" },
  { href: "#features", label: "Features" },
  { href: "#use-cases", label: "Use cases" },
  { href: "#security", label: "Security" },
];

export function LandingPage() {
  const ref = useRef<HTMLDivElement>(null);
  const ui = useUiConfig();
  useLandingMotion(ref);
  const brand = `${ui.UI_BRAND_TITLE}${ui.UI_BRAND_SUBTITLE ? ` ${ui.UI_BRAND_SUBTITLE}` : ""}`;

  return (
    <div
      ref={ref}
      data-landing
      className="landing-pending relative min-h-screen overflow-x-hidden bg-background text-foreground"
    >
      <div data-a="progress" className="fixed top-0 right-0 left-0 z-50 h-0.5 bg-primary" />
      <header className="sticky top-0 z-40 border-b border-border/60 bg-background/70 backdrop-blur">
        <div className="mx-auto flex max-w-6xl items-center gap-6 px-6 py-3">
          <span className="flex items-center gap-2 font-display font-semibold">
            <Sparkles className="h-4 w-4 text-primary" /> {brand}
          </span>
          <nav className="hidden gap-5 text-sm text-muted-foreground md:flex">
            {NAV.map((n) => (
              <a key={n.href} href={n.href} className="hover:text-foreground">
                {n.label}
              </a>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-2">
            <ThemeToggle />
            <Button size="sm" asChild>
              <Link to="/login">Sign in</Link>
            </Button>
          </div>
        </div>
      </header>

      <section className="relative mx-auto max-w-6xl px-6 pt-20 pb-16">
        <div
          data-a="parallax"
          data-speed="0.4"
          className="pointer-events-none absolute -top-20 left-1/2 h-[480px] w-[720px] -translate-x-1/2 rounded-full bg-primary/15 blur-3xl"
        />
        <p
          data-a="hero-sub"
          className="mb-4 font-mono text-xs tracking-widest text-primary uppercase"
        >
          Agentic workflow composer · built on {PROVIDER.cloud}
        </p>
        <h1
          data-a="hero-title"
          className="max-w-4xl font-display text-4xl leading-[1.05] font-semibold tracking-tight md:text-7xl"
        >
          Turn a business goal into a governed, running workflow.
        </h1>
        <p data-a="hero-sub" className="mt-6 max-w-2xl text-lg text-muted-foreground">
          Describe the outcome. The platform designs the agents, builds the tools they lack,
          composes the workflow and tests it — on {PROVIDER.cloud} — one workspace per team, every
          step traced.
        </p>
        <div data-a="hero-cta" className="mt-8 flex flex-wrap gap-3">
          <Button size="lg" asChild data-a="magnetic">
            <Link to="/login">
              Get started <ArrowRight />
            </Link>
          </Button>
          <Button size="lg" variant="outline" asChild>
            <a href="#solution">See how it works</a>
          </Button>
        </div>
        <div data-a="hero-visual" className="mt-14">
          <LiveBuild />
        </div>
      </section>

      <IntegrationStrip />
      <Manifesto />
      <Problem />
      <Solution />
      <ProductReveal />
      <Bento />
      <UseCases />
      <Integrations />
      <Security />
      <Personas />

      <section className="mx-auto max-w-4xl px-6 py-28 text-center" data-a="closing">
        <h2 className="font-display text-3xl font-semibold md:text-5xl">
          Describe the outcome. Ship the workflow.
        </h2>
        <p className="mt-4 text-muted-foreground">
          Sign in to your workspace and start with a goal.
        </p>
        <Button size="lg" className="mt-8" asChild data-a="magnetic">
          <Link to="/login">
            Sign in <ArrowRight />
          </Link>
        </Button>
      </section>

      <footer className="border-t border-border py-8 text-center text-xs text-muted-foreground">
        <p>
          © {new Date().getFullYear()} {brand}. Built on {PROVIDER.cloud}. Google Cloud, Gemini and
          Vertex AI are trademarks of Google LLC; other marks belong to their owners.
        </p>
      </footer>
    </div>
  );
}
