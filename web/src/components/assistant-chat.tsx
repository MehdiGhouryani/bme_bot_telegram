"use client";

import { equipmentRoute } from "@/lib/equipment-route";
import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { apiRequest, ApiError, type AuthSession, type ChatTurn } from "@/lib/api";
import { getWebSession } from "@/lib/telegram-session";

type AIResponse = { answer: string };

const MAX_CONVERSATION_CHARS = 12_000;
const MAX_CONVERSATION_TURNS = 20;

function getRecentConversation(messages: ChatTurn[]): ChatTurn[] {
  const last = messages[messages.length - 1];
  let total = last.content.length;
  let start = messages.length - 1;
  while (start >= 2 && messages.length - start + 2 <= MAX_CONVERSATION_TURNS) {
    const pair = messages.slice(start - 2, start);
    if (pair.some((turn) => turn.content.length > 4000)) break;
    total += pair[0].content.length + pair[1].content.length;
    if (total > MAX_CONVERSATION_CHARS) break;
    start -= 2;
  }
  return messages.slice(start);
}

export function AssistantChat({ initialEquipmentId = "" }: { initialEquipmentId?: string }) {
  const [session, setSession] = useState<AuthSession | null>(null);
  const [checkingSession, setCheckingSession] = useState(true);
  const [expired, setExpired] = useState(false);

  useEffect(() => {
    let generation = 0;
    const refresh = () => {
      const current = ++generation;
      setSession(null);
      setCheckingSession(true);
      void getWebSession()
        .then((data) => {
          if (current !== generation) return;
          const valid = data.expires_at * 1000 > Date.now();
          setSession(valid ? data : null);
          setExpired(!valid);
        })
        .catch(() => { if (current === generation) setSession(null); })
        .finally(() => { if (current === generation) setCheckingSession(false); });
    };
    void Promise.resolve().then(() => { if (!generation) refresh(); });
    window.addEventListener("studentsbme:auth-changed", refresh);
    return () => { generation++; window.removeEventListener("studentsbme:auth-changed", refresh); };
  }, []);

  useEffect(() => {
    if (!session) return;
    const expiresAt = session.expires_at * 1000;
    let timer: number;
    function checkExpiry() {
      const delay = expiresAt - Date.now();
      if (delay <= 0) expire();
      else timer = window.setTimeout(checkExpiry, Math.min(delay, 2_147_483_647));
    }
    checkExpiry();
    return () => clearTimeout(timer);
  }, [session]);

  function expire() {
    setExpired(true);
    setSession(null);
    window.dispatchEvent(new Event("studentsbme:session-expired"));
  }

  if (checkingSession) return <div className="state-panel"><span className="loading-spinner" /><p>در حال بررسی نشست کاربری...</p></div>;
  if (!session) {
    return (
      <div className="state-panel auth-required">
        <span className="state-icon">🔐</span>
        <h2>برای استفاده از دستیار وارد شوید</h2>
        {expired && <p role="alert">نشست شما پایان یافته است. دوباره وارد شوید.</p>}
        <p>دستیار هوشمند از سهمیه مشترک حساب تلگرام شما استفاده می‌کند.</p>
        <Link className="button button-primary" href={equipmentRoute("/sign-in", initialEquipmentId)}>ورود با تلگرام</Link>
      </div>
    );
  }

  return <Conversation key={JSON.stringify([session.user_id, initialEquipmentId])}
    initialEquipmentId={initialEquipmentId} onExpired={expire} />;
}

type Quota = { daily_limit: number | null; remaining: number | null };

function CopyAnswer({ text }: { text: string }) {
  const [status, setStatus] = useState("");
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setStatus("کپی شد");
    } catch {
      setStatus("متن پاسخ را انتخاب و کپی کن.");
    }
  }
  return <div className="answer-actions">
    <button className="button button-outline" type="button" onClick={copy}>کپی پاسخ</button>
    <span role="status">{status}</span>
  </div>;
}

function Conversation({ initialEquipmentId, onExpired }: { initialEquipmentId: string; onExpired: () => void }) {
  const [messages, setMessages] = useState<ChatTurn[]>([
    { role: "assistant", content: "سلام! من دستیار آموزشی StudentsBME هستم. درباره تجهیزات پزشکی، اصول عملکرد یا مفاهیم مهندسی پزشکی چه سؤالی داری؟" },
  ]);
  const [input, setInput] = useState("");
  const [equipmentId, setEquipmentId] = useState(initialEquipmentId);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const scrollRef = useRef<HTMLDivElement>(null);

  const active = useRef<AbortController | null>(null);
  const [quota, setQuota] = useState<Quota | null>(null);
  const [retry, setRetry] = useState(false);

  useEffect(() => () => {
    active.current?.abort();
    active.current = null;
  }, []);

  useEffect(() => {
    if (busy) return;
    const controller = new AbortController();
    apiRequest<Quota>("/ai/quota", { signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) setQuota(data); })
      .catch((reason) => {
        if (controller.signal.aborted) return;
        setQuota(null);
        if (reason instanceof ApiError && reason.status === 401) onExpired();
      });
    return () => controller.abort();
  }, [busy, onExpired]);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: "smooth" });
  }, [messages, busy]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void send();
  }

  function resetChat() {
    if (active.current) return;
    setMessages((current) => current.slice(0, 1));
    setError("");
    setRetry(false);
    setEquipmentId("");
    window.history.replaceState(null, "", "/assistant");
    document.getElementById("assistant-input")?.focus();
  }

  function stop() {
    const controller = active.current;
    if (!controller) return;
    active.current = null;
    controller.abort();
    setBusy(false);
    setRetry(true);
    setError("درخواست متوقف شد. اگر پردازش شروع شده باشد، سهمیه مصرف می‌شود.");
  }

  async function send() {
    const question = input.trim();
    if (!question || active.current) return;
    const controller = new AbortController();
    active.current = controller;
    const turn: ChatTurn = { role: "user", content: question };
    setBusy(true);
    setRetry(false);
    setError("");
    try {
      const response = await apiRequest<AIResponse>("/ai/ask", {
        method: "POST",
        signal: controller.signal,
        body: JSON.stringify({
          messages: getRecentConversation([...messages.slice(1), turn]),
          equipment_id: equipmentId || undefined,
        }),
      });
      if (controller.signal.aborted || active.current !== controller) return;
      if (!response?.answer?.trim()) throw new Error("پاسخی دریافت نشد.");
      setMessages((current) => [...current, turn, { role: "assistant", content: response.answer }]);
      setInput("");
    } catch (reason) {
      if (active.current !== controller) return;
      if (reason instanceof ApiError && reason.status === 401) {
        onExpired();
        return;
      }
      const status = reason instanceof ApiError ? reason.status : 0;
      setRetry(!status || status >= 500);
      setError(status === 429 && reason instanceof ApiError ? reason.message
        : status === 404 ? "تجهیز پیدا نشد. زمینه تجهیز را حذف کنید."
        : status === 0 ? "ارتباط قطع شد. پیش از ارسال مجدد سهمیه را بررسی کنید."
        : "پاسخ‌گویی ممکن نشد. کمی بعد دوباره تلاش کنید.");
    } finally {
      if (active.current === controller) {
        active.current = null;
        setBusy(false);
      }
    }
  }

  return (
    <div className="chat-shell">
      <div className="chat-topbar">
        <div className="assistant-avatar">✳</div>
        <div><strong>دستیار StudentsBME</strong><small><span className="online-dot" /> آماده پاسخ‌گویی آموزشی</small></div>
        <button type="button" className="button button-outline" disabled={busy}
          onClick={resetChat}>گفتگوی جدید</button>
      </div>
      <p className="chat-quota" role="status">{!quota ? "سهمیه در دسترس نیست" :
        quota.daily_limit === null ? "بدون محدودیت روزانه" :
        `سهمیه باقی‌مانده امروز: ${quota.remaining?.toLocaleString("fa-IR")} از ${quota.daily_limit.toLocaleString("fa-IR")}`}</p>
      {equipmentId && (
        <div className="equipment-context">
          <span>پرسش درباره شناسه تجهیز:</span>
          <bdi dir="ltr">{equipmentId}</bdi>
          <button type="button" disabled={busy} onClick={() => { setEquipmentId(""); window.history.replaceState(null, "", "/assistant"); setError(""); setRetry(false); }} aria-label="حذف زمینه تجهیز">×</button>
        </div>
      )}
      <div className="chat-messages" role="region" aria-label="پیام‌های گفتگو" tabIndex={0} ref={scrollRef} aria-live="polite">
        {messages.map((message, index) => (
          <div className={`chat-message ${message.role === "user" ? "from-user" : "from-assistant"}`} key={index}>
            <span className="message-author">{message.role === "user" ? "شما" : "دستیار"}</span>
            <p dir="auto">{message.content}</p>
            {index > 0 && message.role === "assistant" && <CopyAnswer text={message.content} />}
          </div>
        ))}
        {busy && <div className="chat-message from-assistant"><span className="message-author">دستیار</span><p className="typing-indicator">در حال آماده‌سازی پاسخ...</p></div>}
      </div>
      {error && <div className="chat-error" role="alert">{error}
        {retry && <button className="button button-outline" type="button" onClick={() => void send()}>تلاش دوباره</button>}
      </div>}
      <form className="chat-composer" onSubmit={submit}>
        <label className="sr-only" htmlFor="assistant-input">متن پرسش</label>
        <textarea id="assistant-input" rows={2} maxLength={4000} value={input} onChange={(event) => { setInput(event.target.value); setRetry(false); setError(""); }} placeholder="سؤالت را اینجا بنویس..." disabled={busy} />
        {busy ? <button key="stop" className="button button-outline" type="button" onClick={stop}>توقف</button> :
          <button key="send" className="button button-primary" type="submit" disabled={!input.trim()}>ارسال <span aria-hidden="true">↑</span></button>}
      </form>
      <p className="chat-disclaimer">پاسخ‌ها آموزشی‌اند و جایگزین دفترچه سازنده، دستورالعمل ایمنی یا نظر متخصص مسئول نیستند.</p>
    </div>
  );
}
