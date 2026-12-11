import { useState, useRef, useEffect } from "react";
import { useLanguage } from "../../i18n/LanguageContext";
import { chatService } from "../../services/api";
import { getUser } from "../../services/auth";
import { getStoredCitizenId } from "../../utils/citizenStorage";

function renderInlineTokens(text) {
  // Handle <br>, [label](url), **bold**, __bold__, *italic*, and `code`
  const tokenRegex =
    /(<br\s*\/?>|\[[^\]]+\]\(https?:\/\/[^\s)]+\)|\*\*[^*]+\*\*|__[^_]+__|\*[^*\n]+\*|`[^`\n]+`)/gi;
  const parts = String(text || "").split(tokenRegex);

  return parts.map((part, idx) => {
    if (!part) return null;

    if (/^<br\s*\/?>$/i.test(part)) {
      return <br key={idx} />;
    }

    const linkMatch = part.match(/^\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)$/);
    if (linkMatch) {
      return (
        <a
          key={idx}
          href={linkMatch[2]}
          target="_blank"
          rel="noopener noreferrer"
          className="underline font-medium text-amber-800 hover:text-amber-950 break-words"
        >
          {linkMatch[1]}
        </a>
      );
    }

    const boldMatch = part.match(/^(?:\*\*([^*]+)\*\*|__([^_]+)__)$/);
    if (boldMatch) {
      return (
        <strong key={idx} className="font-semibold text-stone-900">
          {boldMatch[1] || boldMatch[2]}
        </strong>
      );
    }

    const italicMatch = part.match(/^\*([^*\n]+)\*$/);
    if (italicMatch) {
      return (
        <em key={idx} className="italic text-stone-700">
          {italicMatch[1]}
        </em>
      );
    }

    const codeMatch = part.match(/^`([^`\n]+)`$/);
    if (codeMatch) {
      return (
        <code
          key={idx}
          className="bg-stone-100 text-stone-800 px-1 py-0.5 rounded text-[12px] font-mono"
        >
          {codeMatch[1]}
        </code>
      );
    }

    return <span key={idx}>{part}</span>;
  });
}

function parseTableRow(line) {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split("|").map((cell) => cell.trim());
}

function isTableSeparator(line) {
  const trimmed = line.trim();
  return /^\|?(\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?$/.test(trimmed);
}

function isTableLine(line) {
  const trimmed = line.trim();
  return trimmed.startsWith("|") && trimmed.includes("|", 1);
}

function renderFormattedMessage(text) {
  const lines = String(text || "").split("\n");
  const blocks = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      blocks.push(<div key={`sp-${i}`} className="h-1.5" />);
      i += 1;
      continue;
    }

    // Horizontal rule
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      blocks.push(<hr key={`hr-${i}`} className="border-stone-200 my-2" />);
      i += 1;
      continue;
    }

    // Markdown table block
    if (
      isTableLine(line) &&
      i + 1 < lines.length &&
      isTableSeparator(lines[i + 1])
    ) {
      const headers = parseTableRow(line);
      const rows = [];
      i += 2; // skip header and separator
      while (i < lines.length && isTableLine(lines[i])) {
        rows.push(parseTableRow(lines[i]));
        i += 1;
      }

      blocks.push(
        <div
          key={`tbl-${i}`}
          className="my-2 overflow-x-auto rounded-lg border border-stone-200"
        >
          <table className="w-full text-left text-xs border-collapse">
            <thead className="bg-amber-50 text-amber-950 border-b border-stone-200">
              <tr>
                {headers.map((h, hIdx) => (
                  <th
                    key={hIdx}
                    className="px-2.5 py-2 font-semibold whitespace-nowrap"
                  >
                    {renderInlineTokens(h)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-stone-200 bg-white">
              {rows.map((row, rIdx) => (
                <tr key={rIdx} className={rIdx % 2 === 1 ? "bg-stone-50/70" : ""}>
                  {headers.map((_, cIdx) => (
                    <td key={cIdx} className="px-2.5 py-2 align-top text-stone-700">
                      {renderInlineTokens(row[cIdx] ?? "")}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      continue;
    }

    // Headings (#, ##, ###, ####)
    const headingMatch = trimmed.match(/^#{1,4}\s+(.+)$/);
    if (headingMatch) {
      blocks.push(
        <div
          key={`h-${i}`}
          className="font-semibold text-stone-900 pt-1.5 text-[14px]"
        >
          {renderInlineTokens(headingMatch[1])}
        </div>
      );
      i += 1;
      continue;
    }

    // Numbered list item (1. , 2. )
    const numMatch = trimmed.match(/^(\d+)\.\s+(.+)$/);
    if (numMatch) {
      blocks.push(
        <div key={`ol-${i}`} className="flex items-start gap-2 pl-1">
          <span className="font-semibold text-amber-900 shrink-0 min-w-[1.1rem]">
            {numMatch[1]}.
          </span>
          <span className="flex-1">{renderInlineTokens(numMatch[2])}</span>
        </div>
      );
      i += 1;
      continue;
    }

    // Bullet list item (- , * , • )
    const bulletMatch = trimmed.match(/^(?:[-*•])\s+(.+)$/);
    if (bulletMatch) {
      blocks.push(
        <div key={`ul-${i}`} className="flex items-start gap-2 pl-1">
          <span className="mt-1.5 h-1.5 w-1.5 rounded-full bg-amber-700 shrink-0" />
          <span className="flex-1">{renderInlineTokens(bulletMatch[1])}</span>
        </div>
      );
      i += 1;
      continue;
    }

    // Regular paragraph line
    blocks.push(<div key={`p-${i}`}>{renderInlineTokens(line)}</div>);
    i += 1;
  }

  return <div className="space-y-1">{blocks}</div>;
}

function VidyaSetuAiIcon({ className = "h-5 w-5" }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 32 32"
      fill="none"
      aria-hidden="true"
      className={className}
    >
      {/* AI Four-Point Spark */}
      <path
        d="M16 2.5 L17.6 6.9 L22 8.5 L17.6 10.1 L16 14.5 L14.4 10.1 L10 8.5 L14.4 6.9 Z"
        fill="#F58220"
      />
      <circle cx="8" cy="11.5" r="2" fill="#0B2C52" />
      <circle cx="24" cy="11.5" r="2" fill="#138808" />
      {/* Bridge Arch & Pillars */}
      <path
        d="M3.5 21 C10 13.5, 22 13.5, 28.5 21 C21.8 16.4, 10.2 16.4, 3.5 21 Z"
        fill="#0B2C52"
      />
      <rect x="9" y="18.2" width="1.9" height="5" rx="0.4" fill="#0B2C52" />
      <rect x="15.05" y="17.2" width="1.9" height="5.5" rx="0.4" fill="#0B2C52" />
      <rect x="21.1" y="18.2" width="1.9" height="5" rx="0.4" fill="#0B2C52" />
      {/* Tricolor Sweep */}
      <path d="M6.5 26.5 C12.5 23, 19.5 21.8, 26.5 22.2 C19.8 23.2, 13.2 24.6, 7.5 27.4 Z" fill="#F58220" />
      <path d="M11 27.8 C16 25.2, 21 24, 25.5 24 C21.2 25, 16.8 26.3, 12.2 28.5 Z" fill="#138808" />
    </svg>
  );
}

export default function ChatWidget() {
  const { t } = useLanguage();
  const [open, setOpen] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [input, setInput] = useState("");
  const [selectedFile, setSelectedFile] = useState(null);
  const [previewItem, setPreviewItem] = useState(null);
  const [loading, setLoading] = useState(false);
  const [listening, setListening] = useState(false);
  const [messages, setMessages] = useState([
    {
      role: "assistant",
      content:
        "Hi! I'm VidyaSetu AI. Ask me in English, Hindi, or Marathi—or attach a PDF/image (Aadhaar, marksheet, certificate) to get matched.",
      sources: [],
    },
  ]);
  const endRef = useRef(null);
  const fileInputRef = useRef(null);
  const recognitionRef = useRef(null);
  const baseInputRef = useRef("");

  useEffect(() => {
    if (open) {
      endRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [messages, open, loading]);

  useEffect(() => {
    return () => {
      recognitionRef.current?.stop();
    };
  }, []);

  useEffect(() => {
    setMessages((current) => current.map((message) => {
      if (message.role === "assistant" && /^Assistant temporarily unavailable:/i.test(message.content || "")) {
        return { ...message, content: "I couldn't complete that earlier reply. Please ask the question again.", sources: [] };
      }
      if (message.sources?.some((source) => /^Rule Admin Test\b/i.test(source.scheme_name || ""))) {
        return { ...message, sources: message.sources.filter((source) => !/^Rule Admin Test\b/i.test(source.scheme_name || "")) };
      }
      return message;
    }));
  }, []);

  const toggleVoiceInput = () => {
    if (listening) {
      recognitionRef.current?.stop();
      setListening(false);
      return;
    }

    const SpeechRecognition =
      window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRecognition) {
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content:
            "Voice input is not supported in this browser. Please use Chrome or Edge, or type your question.",
          sources: [],
        },
      ]);
      return;
    }

    const recognition = new SpeechRecognition();
    recognition.lang = navigator.language || "en-IN";
    recognition.interimResults = true;
    recognition.maxAlternatives = 1;
    baseInputRef.current = input.trim();

    recognition.onstart = () => setListening(true);
    recognition.onresult = (event) => {
      let transcript = "";
      for (let i = 0; i < event.results.length; i += 1) {
        transcript += event.results[i][0]?.transcript || "";
      }
      const combined = baseInputRef.current
        ? `${baseInputRef.current} ${transcript.trim()}`
        : transcript.trim();
      setInput(combined);
    };
    recognition.onerror = (event) => {
      setListening(false);
      if (event?.error === "not-allowed" || event?.error === "service-not-allowed") {
        setMessages((prev) => [
          ...prev,
          {
            role: "assistant",
            content:
              "Microphone permission was blocked. Please allow microphone access in your browser and try again.",
            sources: [],
          },
        ]);
      }
    };
    recognition.onend = () => setListening(false);

    recognitionRef.current = recognition;
    recognition.start();
  };

  const handleFileChange = (e) => {
    const file = e.target.files?.[0];
    if (file) {
      setSelectedFile({
        file,
        name: file.name,
        type: file.type,
        previewUrl: URL.createObjectURL(file),
      });
    }
    e.target.value = "";
  };

  const handleSend = async (e) => {
    e?.preventDefault();
    const trimmed = input.trim();
    if ((!trimmed && !selectedFile) || loading) return;

    const history = messages
      .filter((m) => m.role === "user" || m.role === "assistant")
      .slice(-6)
      .map((m) => ({ role: m.role, content: m.content }));

    const fileEntry = selectedFile;
    const fileToSend = fileEntry?.file || null;
    const displayMsg = trimmed || `Uploaded ${fileToSend.name} for analysis`;

    setMessages((prev) => [
      ...prev,
      {
        role: "user",
        content: displayMsg,
        attachmentName: fileEntry?.name || null,
        attachmentUrl: fileEntry?.previewUrl || null,
        attachmentType: fileEntry?.type || "",
      },
    ]);
    setInput("");
    setSelectedFile(null);
    setLoading(true);

    try {
      const currentUser = getUser();
      const citizenId = currentUser?.user_id ? getStoredCitizenId() : null;
      const res = fileToSend
        ? await chatService.sendWithFile(fileToSend, trimmed, history, citizenId)
        : await chatService.sendMessage(trimmed, history, citizenId);
      const data = res.data || {};
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content: data.answer || "No response received.",
          sources: data.sources || [],
          provider: data.provider,
        },
      ]);
    } catch (err) {
      const status = err?.response?.status;
      const msg = status === 401
        ? "Please sign in again to use your profile in chat."
        : status === 403
          ? "I couldn't access that profile. Please refresh and try again."
          : "I couldn't complete that answer right now. Please try again shortly.";
      setMessages((prev) => [
        ...prev,
        { role: "assistant", content: msg, sources: [] },
      ]);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="fixed bottom-4 end-4 sm:bottom-5 sm:end-5 z-50">
      {open ? (
        <div
          className={`bg-white border border-amber-200 rounded-2xl shadow-2xl flex flex-col overflow-hidden transition-all duration-200 ${
            expanded
              ? "w-[min(760px,94vw)] h-[min(780px,86vh)]"
              : "w-[360px] sm:w-[420px] h-[540px]"
          }`}
        >
          <div className="bg-[#0B2C52] border-b-2 border-[#F58220] text-white px-4 py-3 flex items-center justify-between">
            <div className="flex items-center gap-2.5 min-w-0">
              <span className="inline-flex items-center justify-center h-8 w-8 rounded-full bg-white shadow-xs shrink-0">
                <VidyaSetuAiIcon className="h-5 w-5" />
              </span>
              <div className="min-w-0">
                <div className="font-semibold text-sm truncate">{t("chat.title")}</div>
                <div className="text-[11px] text-amber-200 truncate">
                  {t("chat.subtitle")}
                </div>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setExpanded((prev) => !prev)}
                className="text-amber-100 hover:text-white text-xs border border-amber-700 hover:border-amber-400 rounded px-2 py-0.5 transition-colors"
                title={expanded ? t("chat.collapse") : t("chat.expand")}
                aria-label={expanded ? t("chat.collapse") : t("chat.expand")}
              >
                {expanded ? t("chat.collapse") : t("chat.expand")}
              </button>
              <button
                type="button"
                onClick={() => setOpen(false)}
                className="text-amber-100 hover:text-white text-lg leading-none px-1"
                aria-label="Close chat"
              >
                &times;
              </button>
            </div>
          </div>

          <div className="flex-1 overflow-y-auto p-3 space-y-3 bg-stone-50 text-sm">
            {messages.map((m, idx) => (
              <div
                key={idx}
                className={`flex flex-col ${
                  m.role === "user" ? "items-end" : "items-start"
                }`}
              >
                <div
                  className={`max-w-[92%] rounded-xl px-3.5 py-2.5 leading-relaxed ${
                    m.role === "user"
                      ? "bg-amber-800 text-white whitespace-pre-wrap"
                      : "bg-white border border-stone-200 text-stone-800 shadow-xs"
                  }`}
                >
                  {m.attachmentName && (
                    <button
                      type="button"
                      onClick={() =>
                        m.attachmentUrl &&
                        setPreviewItem({
                          name: m.attachmentName,
                          url: m.attachmentUrl,
                          type: m.attachmentType,
                        })
                      }
                      title="Click to preview document"
                      className="mb-1 inline-flex items-center gap-1 rounded bg-amber-950/30 hover:bg-amber-950/50 px-2 py-0.5 text-[11px] font-medium underline-offset-2 hover:underline"
                    >
                      <span>{m.attachmentName}</span>
                    </button>
                  )}
                  <div>
                    {m.role === "user"
                      ? m.content
                      : renderFormattedMessage(m.content)}
                  </div>
                </div>

                {m.sources && m.sources.length > 0 && (
                  <div className="mt-1.5 flex flex-wrap gap-1 max-w-[92%]">
                    {m.sources.filter((src) => !/^Rule Admin Test\b/i.test(src.scheme_name || "")).map((src, sIdx) =>
                      src.official_url ? (
                        <a
                          key={sIdx}
                          href={src.official_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="text-[11px] bg-amber-50 border border-amber-200 text-amber-900 px-2 py-0.5 rounded-full hover:bg-amber-100"
                        >
                          {src.scheme_name} &nearr;
                        </a>
                      ) : (
                        <span
                          key={sIdx}
                          className="text-[11px] bg-stone-100 border border-stone-200 text-stone-700 px-2 py-0.5 rounded-full"
                        >
                          {src.scheme_name}
                        </span>
                      )
                    )}
                  </div>
                )}
              </div>
            ))}

            {loading && (
              <div className="flex items-start">
                <div className="bg-white border border-amber-200 rounded-xl px-3.5 py-2.5 shadow-xs flex items-center gap-2.5">
                  <span className="flex items-center gap-1">
                    <span className="h-2 w-2 rounded-full bg-amber-700 animate-bounce [animation-delay:-0.3s]" />
                    <span className="h-2 w-2 rounded-full bg-amber-700 animate-bounce [animation-delay:-0.15s]" />
                    <span className="h-2 w-2 rounded-full bg-amber-700 animate-bounce" />
                  </span>
                  <span className="text-xs font-medium text-amber-900 animate-pulse">
                    Searching schemes &amp; generating answer…
                  </span>
                </div>
              </div>
            )}
            <div ref={endRef} />
          </div>

          <div className="border-t border-stone-200 bg-white">
            {selectedFile && (
              <div className="px-3 pt-2 flex items-center justify-between text-xs text-amber-900 bg-amber-50/70 pb-1.5 border-b border-amber-100">
                <button
                  type="button"
                  onClick={() =>
                    setPreviewItem({
                      name: selectedFile.name,
                      url: selectedFile.previewUrl,
                      type: selectedFile.type,
                    })
                  }
                  className="truncate font-medium hover:underline text-left"
                  title="Click to preview"
                >
                  {selectedFile.name}
                </button>
                <button
                  type="button"
                  onClick={() => setSelectedFile(null)}
                  className="ml-2 text-stone-500 hover:text-stone-900 font-bold"
                  aria-label="Remove attached file"
                >
                  &times;
                </button>
              </div>
            )}
            <form onSubmit={handleSend} className="p-2.5 flex items-center gap-1.5">
              <input
                ref={fileInputRef}
                type="file"
                accept=".pdf,.png,.jpg,.jpeg,.webp"
                onChange={handleFileChange}
                className="hidden"
              />
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                disabled={loading}
                title="Attach PDF or image (Aadhaar, marksheet, certificate)"
                aria-label="Attach document or image"
                className="border border-stone-300 text-stone-700 hover:bg-stone-100 rounded-lg p-2 transition-colors disabled:opacity-50"
              >
                <svg
                  xmlns="http://www.w3.org/2000/svg"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  className="w-4 h-4"
                >
                  <path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48" />
                </svg>
              </button>
              <button
                type="button"
                onClick={toggleVoiceInput}
                disabled={loading}
                title={listening ? "Stop listening" : "Speak your question"}
                aria-label={listening ? "Stop voice input" : "Start voice input"}
                className={`border rounded-lg p-2 transition-colors disabled:opacity-50 ${
                  listening
                    ? "border-red-500 bg-red-50 text-red-600 animate-pulse"
                    : "border-stone-300 text-stone-700 hover:bg-stone-100"
                }`}
              >
                <svg
                  xmlns="http://www.w3.org/2000/svg"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  className="w-4 h-4"
                >
                  <path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z" />
                  <path d="M19 10v2a7 7 0 0 1-14 0v-2" />
                  <line x1="12" x2="12" y1="19" y2="22" />
                </svg>
              </button>
              <input
                type="text"
                value={input}
                onChange={(e) => setInput(e.target.value)}
                placeholder={
                  listening
                    ? t("chat.placeholder_listening")
                    : selectedFile
                    ? t("chat.placeholder_file")
                    : t("chat.placeholder")
                }
                className="flex-1 min-w-0 text-sm border border-stone-300 rounded-lg px-3 py-1.5 focus:outline-none focus:border-amber-700"
              />
              <button
                type="submit"
                disabled={loading || (!input.trim() && !selectedFile)}
                className="bg-amber-800 text-white text-sm font-medium px-3.5 py-1.5 rounded-lg hover:bg-amber-900 disabled:opacity-50"
              >
                {t("chat.send")}
              </button>
            </form>
          </div>
        </div>
      ) : (
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="bg-[#0B2C52] hover:bg-[#123A69] text-white font-semibold text-xs sm:text-sm pl-2.5 pr-4 py-2 rounded-full shadow-lg shadow-[#0B2C52]/30 ring-2 ring-[#F58220]/80 hover:scale-[1.02] flex items-center gap-2 transition-all"
        >
          <span className="inline-flex items-center justify-center h-7 w-7 rounded-full bg-white shrink-0">
            <VidyaSetuAiIcon className="h-5 w-5" />
          </span>
          <span>{t("chat.ask_ai")}</span>
        </button>
      )}

      {previewItem && (
        <div
          className="fixed inset-0 z-[60] bg-black/70 flex items-center justify-center p-4"
          onClick={() => setPreviewItem(null)}
        >
          <div
            className="bg-white rounded-xl shadow-2xl max-w-3xl w-full max-h-[88vh] flex flex-col overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-4 py-2.5 bg-amber-900 text-white flex items-center justify-between text-sm">
              <span className="truncate font-medium">{previewItem.name}</span>
              <button
                type="button"
                onClick={() => setPreviewItem(null)}
                className="text-amber-100 hover:text-white text-lg leading-none px-1"
                aria-label="Close preview"
              >
                &times;
              </button>
            </div>
            <div className="p-3 overflow-auto flex-1 bg-stone-100 flex items-center justify-center">
              {previewItem.type === "application/pdf" ||
              previewItem.name.toLowerCase().endsWith(".pdf") ? (
                <iframe
                  src={previewItem.url}
                  title={previewItem.name}
                  className="w-full h-[72vh] rounded border border-stone-300 bg-white"
                />
              ) : (
                <img
                  src={previewItem.url}
                  alt={previewItem.name}
                  className="max-h-[75vh] max-w-full object-contain rounded"
                />
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
