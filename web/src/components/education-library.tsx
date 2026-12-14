"use client";

import { useCallback, useEffect, useState, type ReactNode } from "react";
import { apiRequest } from "@/lib/api";

type FaqContent = Record<string, string>;
type LinkLayoutItem = { label: string; key: string };
type EducationContent = {
  sensors: Record<string, string>;
  components: Record<string, string>;
  sensors_layout: LinkLayoutItem[][];
  components_layout: LinkLayoutItem[][];
};

function LinkedContent({ content }: { content: string }) {
  const pattern = /\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g;
  const parts: ReactNode[] = [];
  let cursor = 0;
  let match: RegExpExecArray | null;
  let key = 0;

  while ((match = pattern.exec(content)) !== null) {
    if (match.index > cursor) parts.push(content.slice(cursor, match.index));
    parts.push(
      <a href={match[2]} key={key++} target="_blank" rel="noopener noreferrer">
        {match[1]}
      </a>,
    );
    cursor = pattern.lastIndex;
  }
  if (cursor < content.length) parts.push(content.slice(cursor));
  return <p className="faq-copy">{parts}</p>;
}

export function EducationLibrary() {
  const [faq, setFaq] = useState<FaqContent | null>(null);
  const [content, setContent] = useState<EducationContent | null>(null);
  const [activeTab, setActiveTab] = useState<"faq" | "sensors" | "components">("faq");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [faqData, educationData] = await Promise.all([
        apiRequest<FaqContent>("/education/faq"),
        apiRequest<EducationContent>("/education/components"),
      ]);
      setFaq(faqData);
      setContent(educationData);
    } catch {
      setError("محتوای آموزشی در دسترس نیست. دوباره تلاش کن.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void Promise.resolve().then(load); }, [load]);

  if (loading) return <div className="state-panel"><span className="loading-spinner" /><p>در حال دریافت محتوای آموزشی...</p></div>;
  if (error || !faq || !content) {
    return <div className="state-panel state-error" role="alert"><p>{error || "محتوا دریافت نشد."}</p><button className="button button-outline button-small" onClick={() => void load()} type="button">تلاش دوباره</button></div>;
  }

  const layouts = activeTab === "sensors" ? content.sensors_layout : content.components_layout;
  const entries = activeTab === "sensors" ? content.sensors : content.components;

  return (
    <div className="education-library">
      <div className="education-tabs" role="tablist" aria-label="بخش‌های آموزشی">
        <button className={activeTab === "faq" ? "is-active" : ""} onClick={() => setActiveTab("faq")} type="button" role="tab" aria-selected={activeTab === "faq"}>پرسش‌های متداول</button>
        <button className={activeTab === "sensors" ? "is-active" : ""} onClick={() => setActiveTab("sensors")} type="button" role="tab" aria-selected={activeTab === "sensors"}>سنسورها</button>
        <button className={activeTab === "components" ? "is-active" : ""} onClick={() => setActiveTab("components")} type="button" role="tab" aria-selected={activeTab === "components"}>قطعات الکترونیکی</button>
      </div>

      {activeTab === "faq" ? (
        <div className="faq-grid">
          {Object.entries(faq).sort(([a], [b]) => a.localeCompare(b, "en")).map(([page, text]) => (
            <article className="faq-card" key={page}>
              <div className="faq-card-heading"><span>✳</span><h2>{page === "page1" ? "بخش اول پرسش‌ها" : "بخش دوم پرسش‌ها"}</h2></div>
              <LinkedContent content={text} />
            </article>
          ))}
        </div>
      ) : (
        <div className="education-content-panel">
          <div className="section-heading compact">
            <div><span className="eyebrow">{activeTab === "sensors" ? "Sensors" : "Electronic components"}</span><h2>{activeTab === "sensors" ? "سنسورهای پرکاربرد" : "قطعات پایه الکترونیک"}</h2></div>
            <p>برای مطالعه هر موضوع، کارت مربوط را انتخاب کن.</p>
          </div>
          <div className="education-link-grid">
            {layouts.flat().map((item) => {
              const href = entries[item.key];
              if (!href || !/^https?:\/\//i.test(href)) return null;
              return <a className="education-link-card" href={href} target="_blank" rel="noopener noreferrer" key={item.key}><span className="education-link-icon">↗</span><strong>{item.label.trim()}</strong><small>مشاهده مطلب</small></a>;
            })}
          </div>
        </div>
      )}
    </div>
  );
}
