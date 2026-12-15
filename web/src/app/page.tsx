import Link from "next/link";

const paths = [
  {
    title: "آموزش مهندسی پزشکی",
    description: "تجهیزات پزشکی، اصول عملکرد، سنسورها و مفاهیم کاربردی را بشناس.",
    href: "/education",
    action: "ورود به آموزش",
    icon: "▤",
    tone: "learning",
  },
  {
    title: "دستیار هوشمند",
    description: "درباره تجهیزات و مفاهیم تخصصی سؤال بپرس و پاسخ آموزشی بگیر.",
    href: "/assistant",
    action: "شروع گفتگو",
    icon: "✳",
    tone: "assistant",
  },
];

export default function HomePage() {
  return (
    <section className="container home-section">
      <div className="home-intro">
        <span className="eyebrow"><span className="eyebrow-dot" /> StudentsBME</span>
        <h1>مهندسی پزشکی را<br /><span>ساده‌تر یاد بگیر.</span></h1>
        <p>از شناخت تجهیزات تا پرسش و پاسخ تخصصی، در یک فضای آموزشی.</p>
      </div>

      <div className="home-paths" aria-label="مسیرهای اصلی یادگیری">
        {paths.map((path) => (
          <Link className={`home-path path-${path.tone}`} href={path.href} key={path.href}>
            <span className="path-icon" aria-hidden="true">{path.icon}</span>
            <h2>{path.title}</h2>
            <p>{path.description}</p>
            <span className="path-action">{path.action} <span aria-hidden="true">←</span></span>
          </Link>
        ))}
      </div>

      <p className="home-access-note">مطالعه محتوای آموزشی بدون ورود؛ استفاده از دستیار با حساب تلگرام.</p>
    </section>
  );
}
