"use client";

import { useEffect, useRef } from "react";

export function BrandEmblem() {
  const host = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const node = host.current;
    if (!node || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    let active = true;
    let dispose: (() => void) | undefined;
    void import("@/lib/brand-renderer").then(async ({ renderBrand }) => {
      if (!active) return;
      const cleanup = await renderBrand(node);
      if (active) dispose = cleanup;
      else cleanup();
    }).catch(() => { /* Keep the exact vector fallback. */ });
    return () => { active = false; dispose?.(); };
  }, []);
  return <div className="brand-emblem" ref={host} aria-hidden="true">
    {/* eslint-disable-next-line @next/next/no-img-element */}
    <img src="/brand-symbol.svg" alt="" width={144} height={144} />
  </div>;
}
