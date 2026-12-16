export type CatalogFilters = { q: string; categoryId: string; page: number };
export type SearchParams = Record<string, string | string[] | undefined>;

export function readFilters(params: SearchParams): CatalogFilters {
  const { q, category_id: category, page } = params;
  return {
    q: typeof q === "string" ? q.trim().slice(0, 120) : "",
    categoryId: typeof category === "string" ? category.trim().slice(0, 128) : "",
    page: typeof page === "string" && /^[1-9]\d{0,5}$/.test(page) ? Number(page) : 1,
  };
}

export function catalogSuffix({ q, categoryId, page }: CatalogFilters, forApi = false) {
  const params = new URLSearchParams();
  if (page > 1 || forApi) params.set("page", String(page));
  if (forApi) params.set("page_size", "18");
  if (q) params.set("q", q);
  if (categoryId) params.set("category_id", categoryId);
  return params.size ? "?" + params.toString() : "";
}
