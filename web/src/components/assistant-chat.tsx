"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { apiRequest, ApiError, type AuthSession, type ChatTurn } from "@/lib/api";
import { getWebSession } from "@/lib/telegram-session";

type AIResponse = { answer: string };

const MAX_CONVERSATION_CHARS = 12_000;
const MAX_CONVERSATION_TURNS = 20;

function getRecentConversation(messages: ChatTurn[]): ChatTurn[] {
  const recent: ChatTurn[] = [];
  let totalChars = 0;

  for (
    let index = messages.length - 1;
    index >= 0 && recent.length < MAX_CONVERSATION_TURNS;
    index -= 1
  ) {
    const message = messages[index];
    if (totalChars + message.content.length > MAX_CONVERSATION_CHARS) break;
    recent.push(message);
    totalChars += message.content.length;
  }

  return recent.reverse();
}

export function AssistantChat({ initialEquipmentId = "" }: { initialEquipmentId?: string }) {
  const [session, setSession] = useState<AuthSession | null>(null);
  const [checkingSession, setCheckingSession] = useState(true);
  const [messages, setMessages] = useState<ChatTurn[]>([
    { role: "assistant", content: "سلام! من دستیار آموزشی StudentsBME هستم. درباره تجهیزات پزشکی، اصول عملکرد یا مفاهیم مهندسی پزشکی چه سؤالی داری؟" },
  ]);
  const [input, setInput] = useState("");
  const [equipmentId, setEquipmentId] = useState(initialEquipmentId);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let active = true;
    const refresh = () => {
      void getWebSession()
        .then((data) => { if (active) setSession(data); })
        .catch(() => { if (active) setSession(null); })
        .finally(() => { if (active) setCheckingSession(false); });
    };
    refresh();
    window.addEventListener("studentsbme:auth-changed", refresh);
    return () => { active = false; window.removeEventListener("studentsbme:auth-changed", refresh); };
  }, []);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: "smooth" });
  }, [messages, busy]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const question = input.trim();
    if (!question || busy) return;
    const nextMessages: ChatTurn[] = [...messages, { role: "user", content: question }];
    setMessages(nextMessages);
    setInput("");
    setError("");
    setBusy(true);
    try {
      const response = await apiRequest<AIResponse>("/ai/ask", {
        method: "POST",
        body: JSON.stringify({
          messages: getRecentConversation(nextMessages),
          equipment_id: equipmentId.trim() || undefined,
        }),
      });
      setMessages((current) => [...current, { role: "assistant", content: response.answer }]);
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 401) {
        setSession(null);
        setError("نشست شما معتبر نیست. دوباره وارد شوید.");
      } else {
        setError(reason instanceof Error ? reason.message : "پاسخ‌گویی ممکن نشد.");
      }
    } finally {
      setBusy(false);
    }
  }

  if (checkingSession) return <div className="state-panel"><span className="loading-spinner" /><p>در حال بررسی نشست کاربری...</p></div>;
  if (!session) {
    return (
      <div className="state-panel auth-required">
        <span className="state-icon">🔐</span>
        <h2>برای استفاده از دستیار وارد شوید</h2>
        <p>دستیار هوشمند از سهمیه مشترک حساب تلگرام شما استفاده می‌کند.</p>
        <Link className="button button-primary" href="/sign-in">ورود با تلگرام</Link>
      </div>
    );
  }

  return (
    <div className="chat-shell">
      <div className="chat-topbar">
        <div className="assistant-avatar">✳</div>
        <div><strong>دستیار StudentsBME</strong><small><span className="online-dot" /> آماده پاسخ‌گویی آموزشی</small></div>
        {equipmentId && <span className="context-chip">زمینه تجهیز فعال</span>}
      </div>
      {equipmentId && (
        <div className="equipment-context">
          <span>پرسش درباره شناسه تجهیز:</span>
          <bdi dir="ltr">{equipmentId}</bdi>
          <button type="button" onClick={() => setEquipmentId("")} aria-label="حذف زمینه تجهیز">×</button>
        </div>
      )}
      <div className="chat-messages" ref={scrollRef} aria-live="polite">
        {messages.map((message, index) => (
          <div className={`chat-message ${message.role === "user" ? "from-user" : "from-assistant"}`} key={index}>
            <span className="message-author">{message.role === "user" ? "شما" : "دستیار"}</span>
            <p>{message.content}</p>
          </div>
        ))}
        {busy && <div className="chat-message from-assistant"><span className="message-author">دستیار</span><p className="typing-indicator">در حال آماده‌سازی پاسخ...</p></div>}
      </div>
      {error && <p className="chat-error" role="alert">{error}</p>}
      <form className="chat-composer" onSubmit={submit}>
        <label className="sr-only" htmlFor="assistant-input">متن پرسش</label>
        <textarea id="assistant-input" rows={2} maxLength={4000} value={input} onChange={(event) => setInput(event.target.value)} placeholder="سؤالت را اینجا بنویس..." disabled={busy} />
        <button className="button button-primary" type="submit" disabled={busy || !input.trim()}>ارسال <span aria-hidden="true">↑</span></button>
      </form>
      <p className="chat-disclaimer">پاسخ‌ها آموزشی‌اند و جایگزین دفترچه سازنده، دستورالعمل ایمنی یا نظر متخصص مسئول نیستند.</p>
    </div>
  );
}
