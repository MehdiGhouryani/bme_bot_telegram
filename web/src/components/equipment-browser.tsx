"use client";

import Link from "next/link";
import { equipmentVisuals } from "@/lib/equipment-visuals";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { apiRequest, type EquipmentCategory, type EquipmentPage } from "@/lib/api";

const PAGE_SIZE = 18;
const SKELETON_COUNT = 6;

type EquipmentBrowserProps = {
  initialCategories: EquipmentCategory[];
  initialResult: EquipmentPage | null;
  initialError: string;
};

export function EquipmentBrowser({
  initialCategories,
  initialResult,
  initialError,
}: EquipmentBrowserProps) {
  const [categories, setCategories] = useState(initialCategories);
  const [categoryId, setCategoryId] = useState("");
  const [query, setQuery] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [page, setPage] = useState(1);
  const [result, setResult] = useState<EquipmentPage | null>(initialResult);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(initialError);

  const categoriesLoaded = useRef(initialCategories.length > 0);
  const firstLoad = useRef(true);
  const activeRequest = useRef<AbortController | null>(null);

  const loadEquipment = useCallback(async () => {
    activeRequest.current?.abort();

    const controller = new AbortController();
    activeRequest.current = controller;
    setLoading(true);
    setError("");

    const params = new URLSearchParams({
      page: String(page),
      page_size: String(PAGE_SIZE),
    });

    if (appliedQuery) {
      const exactName = Object.entries(equipmentVisuals).find(([, visual]) =>
        visual.english.toLowerCase() === appliedQuery.toLowerCase()
      );
      params.set("q", exactName?.[0] ?? appliedQuery);
    }
    if (categoryId) params.set("category_id", categoryId);

    try {
      const equipmentRequest = apiRequest<EquipmentPage>(
        `/equipment?${params.toString()}`,
        { signal: controller.signal },
      );
      const categoriesRequest = categoriesLoaded.current
        ? Promise.resolve(null)
        : apiRequest<{ items: EquipmentCategory[] }>(
            "/equipment/categories",
            { signal: controller.signal },
          );

      const [data, categoryData] = await Promise.all([
        equipmentRequest,
        categoriesRequest,
      ]);

      if (controller.signal.aborted) return;

      setResult(data);
      if (categoryData) {
        setCategories(categoryData.items);
        categoriesLoaded.current = true;
      }
    } catch {
      if (!controller.signal.aborted) {
        setError("بارگذاری فهرست تجهیزات با مشکل روبه‌رو شد. دوباره تلاش کن.");
        setResult(null);
      }
    } finally {
      if (activeRequest.current === controller) {
        activeRequest.current = null;
        setLoading(false);
      }
    }
  }, [appliedQuery, categoryId, page]);

  useEffect(() => {
    if (firstLoad.current) {
      firstLoad.current = false;
      return () => activeRequest.current?.abort();
    }

    void loadEquipment();
    return () => activeRequest.current?.abort();
  }, [loadEquipment]);

  function submitSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPage(1);
    setAppliedQuery(query.trim().replace(/ي/g, "ی").replace(/ك/g, "ک"));
  }

  function selectCategory(nextCategoryId: string) {
    setCategoryId(nextCategoryId);
    setPage(1);
  }

  function clearSearch() {
    setQuery("");
    setAppliedQuery("");
    setPage(1);
  }

  function resetFilters() {
    clearSearch();
    setCategoryId("");
  }

  const pageCount = result
    ? Math.max(1, Math.ceil(result.total / PAGE_SIZE))
    : 1;
  const selectedCategory = categories.find(
    (category) => category.id === categoryId,
  );
  const heading = categoryId
    ? selectedCategory?.label || "تجهیزات"
    : "همه تجهیزات";

  return (
    <div className="catalog-layout">
      <div className="catalog-main">
        <form className="search-panel" onSubmit={submitSearch}>
          <label className="search-field">
            <span aria-hidden="true">⌕</span>
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="نام فارسی یا انگلیسی دستگاه"
              type="search"
              dir="auto"
              aria-label="جست‌وجوی تجهیزات"
              maxLength={120}
            />
            {query && (
              <button
                type="button"
                className="clear-search"
                onClick={clearSearch}
                aria-label="پاک کردن جست‌وجو"
              >
                ×
              </button>
            )}
          </label>
          <button className="button button-primary" type="submit">
            جست‌وجو
          </button>
        </form>

        <div className="catalog-filter">
          <label htmlFor="equipment-category">دسته‌بندی</label>
          <select id="equipment-category" value={categoryId} onChange={(event) => selectCategory(event.target.value)}>
            <option value="">همه تجهیزات</option>
            {categories.map((category) => (
              <option key={category.id} value={category.id}>
                {category.label} ({category.device_count.toLocaleString("fa-IR")})
              </option>
            ))}
          </select>
          {(categoryId || appliedQuery) && <button type="button" className="filter-reset" onClick={resetFilters}>پاک کردن</button>}
        </div>
        <div className="results-heading" aria-live="polite">
          <div>
            <h2>{heading}</h2>
            <p>
              {loading
                ? "در حال دریافت اطلاعات..."
                : error ? "دریافت اطلاعات ناموفق بود" : `${(result?.total || 0).toLocaleString("fa-IR")} دستگاه`}
            </p>
          </div>
        </div>

        {error && (
          <div className="state-panel state-error" role="alert">
            <p>{error}</p>
            <button
              className="button button-outline button-small"
              onClick={() => void loadEquipment()}
              type="button"
            >
              تلاش دوباره
            </button>
          </div>
        )}

        {loading && (
          <div className="equipment-grid" aria-label="در حال بارگذاری">
            {Array.from({ length: SKELETON_COUNT }, (_, index) => (
              <div className="skeleton-card" key={index}>
                <span />
                <span />
                <span />
              </div>
            ))}
          </div>
        )}

        {!loading && !error && result && result.items.length === 0 && (
          <div className="state-panel">
            <span className="state-icon">⌕</span>
            <h3>موردی پیدا نشد</h3>
            <p>عبارت جست‌وجو یا دسته‌بندی را تغییر بده.</p>
            <button
              className="button button-quiet"
              type="button"
              onClick={resetFilters}
            >
              پاک کردن فیلترها
            </button>
          </div>
        )}

        {!loading && !error && result && result.items.length > 0 && (
          <>
            <div className="equipment-grid">
              {result.items.map((item) => {
                const visual = equipmentVisuals[item.id];
                return (
                <Link
                  href={`/equipment/${encodeURIComponent(item.id)}`}
                  className="equipment-card"
                  key={item.id}
                >
                  <span className="equipment-card-icon" aria-hidden="true">
                    <svg viewBox="0 0 32 32" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" width="34" height="34" data-device-icon={visual ? item.id : "fallback"}>
                      <path d={visual?.path ?? "M5 7h22v18H5zM9 16h14m-7-7v14"} />
                    </svg>
                  </span>
                  <div className="equipment-card-copy">
                    <h3>{item.id === "xray" ? "رادیوگرافی" : item.id === "ct_scan" ? "سی‌تی اسکن" : item.label.replace(/\s*\([^)]*[A-Za-z][^)]*\)\s*/g, " ").trim()}</h3>
                    <span className="equipment-card-id" lang="en" dir="ltr">{visual?.english ?? item.id.replaceAll("_", " ")}</span>
                    <span className="equipment-card-category">{item.category_path.at(-1)}</span>
                  </div>
                  <span className="card-arrow" aria-hidden="true">
                    ←
                  </span>
                </Link>
              ); })}
            </div>

            <div className="pagination">
              <button
                className="button button-outline button-small"
                type="button"
                disabled={page <= 1}
                onClick={() => setPage((value) => Math.max(1, value - 1))}
              >
                قبلی
              </button>
              <span>
                صفحه {page.toLocaleString("fa-IR")} از{" "}
                {pageCount.toLocaleString("fa-IR")}
              </span>
              <button
                className="button button-outline button-small"
                type="button"
                disabled={page >= pageCount}
                onClick={() =>
                  setPage((value) => Math.min(pageCount, value + 1))
                }
              >
                بعدی
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
