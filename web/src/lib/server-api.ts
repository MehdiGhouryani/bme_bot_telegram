import "server-only";

import { cache } from "react";
import type {
  EducationContent,
  EquipmentCategory,
  EquipmentDetail,
  EquipmentPage,
  FaqContent,
} from "@/lib/api";

const READ_TIMEOUT_MS = 15000;
const apiOrigin = (process.env.API_ORIGIN || "http://127.0.0.1:8000").replace(/\/+$/, "");

async function getJson<T>(path: string): Promise<T | null> {
  try {
    const response = await fetch(`${apiOrigin}/api/v1${path}`, {
      headers: { Accept: "application/json" },
      cache: "no-store",
      signal: AbortSignal.timeout(READ_TIMEOUT_MS),
    });
    if (!response.ok) return null;
    return (await response.json()) as T;
  } catch {
    return null;
  }
}

export const getEquipmentCategories = cache(() =>
  getJson<{ items: EquipmentCategory[] }>("/equipment/categories"),
);

export const getInitialEquipmentPage = cache((suffix: string) =>
  getJson<EquipmentPage>(`/equipment${suffix}`),
);

export const getEquipmentDetail = cache(async (deviceId: string) => {
  const response = await fetch(
    `${apiOrigin}/api/v1/equipment/${encodeURIComponent(deviceId)}`,
    { headers: { Accept: "application/json" }, cache: "no-store", signal: AbortSignal.timeout(READ_TIMEOUT_MS) },
  );
  if (response.status === 404) return null;
  if (!response.ok) throw new Error("Equipment API is temporarily unavailable");
  return (await response.json()) as EquipmentDetail;
});

export const getFaqContent = cache(() => getJson<FaqContent>("/education/faq"));
export const getEducationContent = cache(() =>
  getJson<EducationContent>("/education/components"),
);
