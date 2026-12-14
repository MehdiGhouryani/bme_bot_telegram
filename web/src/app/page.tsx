import Link from "next/link";

const features = [
  {
    number: "۰۱",
    title: "کتابخانه تجهیزات پزشکی",
    description: "جست‌وجو در تجهیزات، دسته‌بندی‌ها و اطلاعات فنی موجود در پایگاه داده.",
    href: "/equipment",
    link: "مشاهده کتابخانه",
    tone: "cyan",
  },
  {
    number: "۰۲",
    title: "مرکز محتوای آموزشی",
    description: "دسترسی یکپارچه به پرسش‌های متداول، سنسورها و قطعات الکترونیکی.",
    href: "/education",
    link: "رفتن به آموزش",
    tone: "green",
  },
  {
    number: "۰۳",
    title: "دستیار هوشمند",
    description: "پرسش درباره مهندسی پزشکی و دریافت پاسخ با تکیه بر اطلاعات مرجع تجهیزات.",
    href: "/assistant",
    link: "گفتگو با دستیار",
    tone: "slate",
  },
];

export default function HomePage() {
  return (
    <>
      <section className="hero-section">
        <div className="container hero-grid">
          <div className="hero-copy">
            <span className="eyebrow"><span className="eyebrow-dot" /> فضای یادگیری مهندسی پزشکی</span>
            <h1>دانش پزشکی را<br /><span>به فناوری</span> پیوند بزن.</h1>
            <p className="hero-description">
              یک نقطه شروع برای شناخت تجهیزات پزشکی، یادگیری مفاهیم کاربردی و پرسیدن سؤال‌های تخصصی.
            </p>
            <div className="hero-actions">
              <Link className="button button-primary" href="/equipment">کاوش تجهیزات <span aria-hidden="true">←</span></Link>
              <Link className="button button-quiet" href="/education">مطالب آموزشی</Link>
            </div>
            <div className="hero-note">
              <span className="hero-note-icon">✳</span>
              محتوای ساختارمند برای دانشجویان و علاقه‌مندان مهندسی پزشکی
            </div>
          </div>

          <div className="hero-art" aria-label="نماد پیوند مهندسی و زیست‌پزشکی">
            <div className="art-orbit orbit-one" />
            <div className="art-orbit orbit-two" />
            <div className="art-core">
              <span className="core-ring" />
              <span className="core-line line-a" />
              <span className="core-line line-b" />
              <span className="core-line line-c" />
              <span className="core-dot dot-a" />
              <span className="core-dot dot-b" />
              <span className="core-dot dot-c" />
              <span className="core-caption">BME</span>
            </div>
            <div className="floating-label label-top"><span className="label-pulse" /> Bio</div>
            <div className="floating-label label-bottom">Engineering <span>↗</span></div>
          </div>
        </div>
      </section>

      <section className="section container">
        <div className="section-heading">
          <div>
            <span className="eyebrow">مسیرهای اصلی</span>
            <h2>از جست‌وجو تا یادگیری</h2>
          </div>
          <p>ابزارهای اصلی StudentsBME در یک فضای ساده و یکپارچه.</p>
        </div>
        <div className="feature-grid">
          {features.map((feature) => (
            <article className={`feature-card tone-${feature.tone}`} key={feature.number}>
              <span className="feature-number">{feature.number}</span>
              <div className="feature-symbol" aria-hidden="true">
                {feature.number === "۰۱" ? "⌕" : feature.number === "۰۲" ? "▤" : "✳"}
              </div>
              <h3>{feature.title}</h3>
              <p>{feature.description}</p>
              <Link href={feature.href} className="text-link">{feature.link} <span aria-hidden="true">←</span></Link>
            </article>
          ))}
        </div>
      </section>

      <section className="learning-banner">
        <div className="container banner-inner">
          <div>
            <span className="eyebrow">همراه مسیر یادگیری</span>
            <h2>هر دستگاه، داستانی از علم و مهندسی دارد.</h2>
            <p>با شناخت ساختار، عملکرد و نکات ایمنی تجهیزات شروع کن.</p>
          </div>
          <Link href="/equipment" className="button button-light">شروع کاوش <span aria-hidden="true">←</span></Link>
        </div>
      </section>
    </>
  );
}
