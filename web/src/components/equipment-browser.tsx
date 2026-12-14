"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { apiRequest, type EquipmentCategory, type EquipmentPage } from "@/lib/api";

const PAGE_SIZE = 18;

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
  const categoriesLoaded = useRef(initialCategories.length > 0);
  const firstLoad = useRef(true);
  const activeRequest = useRef<AbortController | null>(null);
  const [categoryId, setCategoryId] = useState("");
  const [query, setQuery] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [page, setPage] = useState(1);
  const [result, setResult] = useState<EquipmentPage | null>(initialResult);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(initialError);

  const loadEquipment = useCallback(async () => {
    activeRequest.current?.abort();
    const controller = new AbortController();
    activeRequest.current = controller;

    setLoading(true);
    setError("");
    const params = new URLSearchParams({ page: String(page), page_size: String(PAGE_SIZE) });
    if (appliedQuery) params.set("q", appliedQuery);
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
      const [data, categoryData] = await Promise.all([equipmentRequest, categoriesRequest]);
      if (!controller.signal.aborted) {
        setResult(data);
        if (categoryData) {
          setCategories(categoryData.items);
          categoriesLoaded.current = true;
        }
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
    setAppliedQuery(query.trim());
  }

  const pageCount = result ? Math.max(1, Math.ceil(result.total / PAGE_SIZE)) : 1;

  return (
    <div className="catalog-layout">
      <aside className="catalog-sidebar">
        <div className="sidebar-heading">
          <span className="sidebar-icon">⌘</span>
          <div><strong>دسته‌بندی‌ها</strong><small>انتخاب حوزه تجهیزات</small></div>
        </div>
        <button className={`category-option ${categoryId === "" ? "is-active" : ""}`} onClick={() => { setCategoryId(""); setPage(1); }} type="button">
          <span>همه تجهیزات</span><small>نمایش کامل</small>
        </button>
        {categories.map((category) => (
          <button
            className={`category-option ${categoryId === category.id ? "is-active" : ""}`}
            key={category.id}
            onClick={() => { setCategoryId(category.id); setPage(1); }}
            type="button"
          >
            <span>{category.label}</span><small>{category.device_count.toLocaleString("fa-IR")} دستگاه</small>
          </button>
        ))}
      </aside>

      <div className="catalog-main">
        <form className="search-panel" onSubmit={submitSearch}>
          <label className="search-field">
            <span aria-hidden="true">⌕</span>
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="نام دستگاه یا کلیدواژه را وارد کن..."
              aria-label="جست‌وجوی تجهیزات"
              maxLength={120}
            />
            {query && <button type="button" className="clear-search" onClick={() => { setQuery(""); setAppliedQuery(""); setPage(1); }} aria-label="پاک کردن جست‌وجو">×</button>}
          </label>
          <button className="button button-primary" type="submit">جست‌وجو</button>
        </form>

        <div className="results-heading">
          <div>
            <h2>{categoryId ? categories.find((item) => item.id === categoryId)?.label || "تجهیزات" : "همه تجهیزات"}</h2>
            <p>{loading ? "در حال دریافت اطلاعات..." : `${(result?.total || 0).toLocaleString("fa-IR")} نتیجه در پایگاه داده`}</p>
          </div>
          <span className="results-tag">مرجع تجهیزات</span>
        </div>

        {error && <div className="state-panel state-error" role="alert"><p>{error}</p><button className="button button-outline button-small" onClick={() => void loadEquipment()} type="button">تلاش دوباره</button></div>}
        {loading && <div className="equipment-grid">{Array.from({ length: 6 }).map((_, index) => <div className="skeleton-card" key={index}><span /><span /><span /></div>)}</div>}
        {!loading && !error && result && result.items.length === 0 && (
          <div className="state-panel"><span className="state-icon">⌕</span><h3>موردی پیدا نشد</h3><p>عبارت جست‌وجو یا دسته‌بندی را تغییر بده.</p><button className="button button-quiet" type="button" onClick={() => { setQuery(""); setAppliedQuery(""); setCategoryId(""); setPage(1); }}>پاک کردن فیلترها</button></div>
        )}
        {!loading && !error && result && result.items.length > 0 && (
          <>
            <div className="equipment-grid">
              {result.items.map((item) => (
                <Link href={`/equipment/${encodeURIComponent(item.id)}`} className="equipment-card" key={item.id}>
                  <span className="equipment-card-icon">✳</span>
                  <span className="equipment-card-category">{item.category_path.at(-1)}</span>
                  <h3>{item.label}</h3>
                  <span className="equipment-card-id" dir="ltr">{item.id}</span>
                  <span className="card-arrow" aria-hidden="true">←</span>
                </Link>
              ))}
            </div>
            <div className="pagination">
              <button className="button button-outline button-small" type="button" disabled={page <= 1} onClick={() => setPage((value) => Math.max(1, value - 1))}>قبلی</button>
              <span>صفحه {page.toLocaleString("fa-IR")} از {pageCount.toLocaleString("fa-IR")}</span>
              <button className="button button-outline button-small" type="button" disabled={page >= pageCount} onClick={() => setPage((value) => Math.min(pageCount, value + 1))}>بعدی</button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
