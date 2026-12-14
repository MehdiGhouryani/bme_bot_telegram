import type { Metadata } from "next";
import { AssistantChat } from "@/components/assistant-chat";

export const metadata: Metadata = {
  title: "دستیار هوشمند مهندسی پزشکی",
  description: "پرسش و پاسخ آموزشی درباره مهندسی پزشکی و تجهیزات.",
};

export default function AssistantPage() {
  return (
    <section className="page-section container">
      <div className="page-heading">
        <span className="eyebrow">پشتیبان یادگیری</span>
        <h1>دستیار هوشمند</h1>
        <p>سؤال خود را درباره مهندسی پزشکی یا یک تجهیز مشخص مطرح کن.</p>
      </div>
      <AssistantChat />
    </section>
  );
}
