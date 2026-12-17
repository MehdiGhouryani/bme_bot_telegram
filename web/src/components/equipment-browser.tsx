"use client";

import Link from "next/link";
import { DeviceCard, DeviceArt, LibraryBar, feedback, nameOf } from "./device-library";
import { categoryArt } from "@/lib/category-art";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { apiRequest, type EquipmentCategory, type EquipmentPage } from "@/lib/api";

import { catalogSuffix, type CatalogFilters } from "@/lib/catalog-filters";

const SKELETON_COUNT = 6;

type EquipmentBrowserProps = {
  filters: CatalogFilters;
  initialCategories: EquipmentCategory[];
  initialResult: EquipmentPage | null;
  initialError: string;
};

export function EquipmentBrowser({
  filters,
  initialCategories,
  initialResult,
  initialError,
}: EquipmentBrowserProps) {
  const [categories, setCategories] = useState(initialCategories);
  const [categoryId, setCategoryId] = useState(filters.categoryId);
  const [query, setQuery] = useState(filters.q);
  const [appliedQuery, setAppliedQuery] = useState(filters.q);
  const [page, setPage] = useState(filters.page);
  const [result, setResult] = useState<EquipmentPage | null>(initialResult);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(initialError);

  const [suggest, setSuggest] = useState(false);
  const [matches, setMatches] = useState<EquipmentPage["items"]>([]);
  const [choice, setChoice] = useState(-1);
  const term = query.trim();
  useEffect(() => {
    if (!suggest || !term) return;
    const c = new AbortController();
    const params = new URLSearchParams({q: term, page_size: "5"});
    if (categoryId) params.set("category_id", categoryId);
    const timer = setTimeout(() => {
      apiRequest<EquipmentPage>("/equipment?" + params, {signal:c.signal})
        .then(data => { if (!c.signal.aborted) setMatches(data.items); })
        .catch(() => { if (!c.signal.aborted) setMatches([]); });
    }, 230);
    return () => { clearTimeout(timer); c.abort(); };
  }, [term, categoryId, suggest]);

  function dismiss() {
    setChoice(-1);
    setMatches([]);
    setSuggest(false);
  }

  const categoriesLoaded = useRef(initialCategories.length > 0);
  const current = { q: appliedQuery, categoryId, page };
  const suffix = catalogSuffix(current);
  const apiSuffix = catalogSuffix(current, true);
  const lastLoaded = useRef(catalogSuffix(filters, true));
  const activeRequest = useRef<AbortController | null>(null);

  const loadEquipment = useCallback(async () => {
    activeRequest.current?.abort();

    const controller = new AbortController();
    activeRequest.current = controller;
    setLoading(true);
    setError("");

    try {
      const equipmentRequest = apiRequest<EquipmentPage>(
        `/equipment${apiSuffix}`,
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
  }, [apiSuffix]);

  useEffect(() => {
    if (lastLoaded.current === apiSuffix) return;
    lastLoaded.current = apiSuffix;
    window.history.replaceState(null, "", "/equipment" + suffix);
    void loadEquipment();
  }, [apiSuffix, suffix, loadEquipment]);

  useEffect(() => () => activeRequest.current?.abort(), []);

  function submitSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (suggest && matches[choice]) {
      document.getElementById("match-" + choice)?.click();
      return;
    }
    dismiss();
    setPage(1);
    setAppliedQuery(query.trim());
  }

  function selectCategory(nextCategoryId: string) {
    dismiss();
    feedback();
    setCategoryId(nextCategoryId);
    setPage(1);
  }

  function changePage(next: number) {
    setPage(next);
    document.querySelector<HTMLElement>(".results-heading")?.focus();
  }

  function clearSearch() {
    dismiss();
    setQuery("");
    setAppliedQuery("");
    setPage(1);
  }

  function resetFilters() {
    clearSearch();
    setCategoryId("");
  }

  const pageCount = result
    ? Math.max(1, Math.ceil(result.total / result.page_size))
    : 1;
  const selectedCategory = categories.find(
    (category) => category.id === categoryId,
  );
  const heading = categoryId
    ? selectedCategory?.label || "تجهیزات"
    : "همه تجهیزات";

  return (
    <div className="catalog-layout">
      <div className="catalog-main" aria-busy={loading}>
        <form className="search-panel" onSubmit={submitSearch}
          onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget)) dismiss(); }}
          onKeyDown={e => {
            if (e.key === "Escape") dismiss();
            if (matches.length && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
              e.preventDefault();
              setChoice(i => e.key === "ArrowDown" ? (i + 1) % matches.length : i <= 0 ? matches.length - 1 : i - 1);
            }
          }}>
          <label className="search-field">
            <span aria-hidden="true">⌕</span>
            <input
              value={query}
              id="device-query" autoComplete="off"
              aria-autocomplete="list" aria-controls={matches.length ? "device-options" : undefined}
              aria-activedescendant={choice >= 0 ? "match-" + choice : undefined}
              onChange={event => {
                setQuery(event.target.value);
                setChoice(-1);
                setMatches([]);
                setSuggest(true);
              }}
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
          {suggest && matches.length > 0 && (
            <div className="device-options" id="device-options" role="listbox" aria-label="پیشنهاد دستگاه">
              {matches.map((item, index) => (
                <Link id={"match-" + index} key={item.id} role="option" aria-selected={choice === index}
                  prefetch={false} onMouseDown={e => e.preventDefault()}
                  href={"/equipment/" + encodeURIComponent(item.id) + catalogSuffix({q: term, categoryId, page: 1})}>
                  <DeviceArt id={item.id} size={26}/>{nameOf(item)}
                </Link>
              ))}
            </div>
          )}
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
        {categories.length > 0 && <div className="category-strip" role="group" aria-label="مرور تصویری دسته‌ها">
          {categories.filter(c => c.device_count > 0).map(c => (
            <button type="button" key={c.id} aria-pressed={categoryId === c.id}
              onClick={() => selectCategory(categoryId === c.id ? "" : c.id)}>
              <DeviceArt id={categoryArt[c.id]} size={28}/>
              <span>{c.label}</span>
            </button>
          ))}
        </div>}
        <LibraryBar backHref={"/equipment" + suffix}/>
        <div className="results-heading" tabIndex={-1} aria-live="polite">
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
            <h3>{result.total ? "این صفحه در دسترس نیست" : "موردی پیدا نشد"}</h3>
            {result.total > 0 && <button className="button button-outline" type="button" onClick={() => changePage(1)}>صفحه اول</button>}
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
              {result.items.map(item => <DeviceCard item={item} key={item.id} suffix={suffix}/> )}
            </div>

            <nav className="pagination" aria-label="صفحه‌بندی تجهیزات">
              <button
                className="button button-outline button-small"
                type="button"
                disabled={page <= 1}
                onClick={() => changePage(page - 1)}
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
                  changePage(page + 1)
                }
              >
                بعدی
              </button>
            </nav>
          </>
        )}
      </div>
    </div>
  );
}
