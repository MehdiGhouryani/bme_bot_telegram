"use client";

import { useEffect, useState } from "react";

type Theme = "light" | "dark";
function initialTheme(): Theme {
  try {
    const stored = localStorage.getItem("studentsbme-theme");
    if (stored === "dark" || stored === "light") return stored;
  } catch { /* Storage can be unavailable in webviews. */ }
  return matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>("light");
  useEffect(() => {
    const value = initialTheme();
    document.documentElement.dataset.theme = value;
    // Defer state sync until hydration has completed.
    const id = requestAnimationFrame(() => setTheme(value));
    return () => cancelAnimationFrame(id);
  }, []);
  function toggle() {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    setTheme(next);
    try { localStorage.setItem("studentsbme-theme", next); } catch { /* optional */ }
  }
  return <button type="button" className="theme-toggle" aria-label="تغییر حالت نمایش" aria-pressed={theme === "dark"} onClick={toggle}>{theme === "dark" ? "☀" : "☾"}</button>;
}
