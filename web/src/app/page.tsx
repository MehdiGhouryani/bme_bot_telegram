import Link from "next/link";
import { BrandEmblem } from "@/components/brand-emblem";

const paths = [
  {
    title: "کتابخانه تجهیزات پزشکی",
    description: "تجهیزات پزشکی، اصول عملکرد، سنسورها و مفاهیم کاربردی را بشناس.",
    href: "/equipment",
    action: "مشاهده کتابخانه",
    icon: "book",
    tone: "learning",
  },
  {
    title: "دستیار هوشمند",
    description: "درباره تجهیزات و مفاهیم تخصصی سؤال بپرس و پاسخ آموزشی بگیر.",
    href: "/assistant",
    action: "شروع گفتگو",
    icon: "chat",
    tone: "assistant",
  },
];

export default function HomePage() {
  return (
    <section className="container home-section">
      <div className="home-intro">
        <BrandEmblem />
        <h1>دسترسی آسان به <span>دنیای مهندسی پزشکی</span></h1>
        <p>از شناخت تجهیزات تا پرسش و پاسخ تخصصی، در یک فضای آموزشی.</p>
      </div>

      <div className="home-paths" aria-label="مسیرهای اصلی یادگیری">
        {paths.map((path) => (
          <Link className={`home-path path-${path.tone}`} href={path.href} key={path.href}>
            <span className="path-icon" aria-hidden="true">
              <svg width="25" height="25" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
                {path.icon === "book" ? <path d="M12 5C9 3 5 3 3 4v15c3-1 6-1 9 1 3-2 6-2 9-1V4c-2-1-6-1-9 1Zm0 0v15" /> : <><path d="M20.5 11.5a8.5 8.5 0 0 1-8.5 8.5 9 9 0 0 1-3.5-.7L4 21l1.3-4.4A8.5 8.5 0 1 1 20.5 11.5Z"/><path d="M8 11.5h.01m4 0h.01m4 0h.01" strokeWidth="2.8"/></>}
              </svg>
            </span>
            <h2>{path.title}</h2>
            <p>{path.description}</p>
            <span className="path-action">{path.action} <span aria-hidden="true">←</span></span>
          </Link>
        ))}
      </div>
    </section>
  );
}
