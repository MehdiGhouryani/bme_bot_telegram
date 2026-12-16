import axe from "axe-core";
import { readFileSync } from "node:fs";

const vitals = new URL("./web-vitals.iife.js", import.meta.resolve("web-vitals"));
process.stdout.write(JSON.stringify({ axe: axe.source, vitals: readFileSync(vitals, "utf8") }));
