export default function Loading() {
  return (
    <section className="page-section container" aria-live="polite" aria-busy="true">
      <div className="state-panel">
        <span className="loading-spinner" />
        <p>در حال آماده‌سازی صفحه...</p>
      </div>
    </section>
  );
}
