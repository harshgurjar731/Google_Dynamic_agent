/**
 * A feature's renamable texts (Settings → Layout → Navigation menu). `FeatureTitle` and
 * `FeatureDescription` render their children (the page's styled default) unless an override
 * is saved, so an untouched page renders exactly as designed.
 */
import { useMemo, type ReactNode } from "react";

import { useUiConfig } from "@/lib/uiConfig";

import { parseNavLayout, type FeatureTextOverride } from "./nav-items";

export function useFeatureText(feature: string): FeatureTextOverride {
  const cfg = useUiConfig();
  return useMemo(
    () => parseNavLayout(cfg.UI_NAV_LAYOUT).texts[feature] ?? {},
    [cfg.UI_NAV_LAYOUT, feature],
  );
}

function BrandText({ text }: { text: string }) {
  return <>{text}</>;
}

export function FeatureTitle({ feature, children }: { feature: string; children: ReactNode }) {
  const t = useFeatureText(feature);
  return t.title ? <BrandText text={t.title} /> : <>{children}</>;
}

export function FeatureDescription({
  feature,
  children,
}: {
  feature: string;
  children: ReactNode;
}) {
  const t = useFeatureText(feature);
  return t.description ? <BrandText text={t.description} /> : <>{children}</>;
}
