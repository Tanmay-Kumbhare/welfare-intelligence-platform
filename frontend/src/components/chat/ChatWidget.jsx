import { useState, useRef, useEffect, useCallback } from "react";
import { useLanguage } from "../../i18n/LanguageContext";
import { chatService } from "../../services/api";
import { getUser } from "../../services/auth";
import { getStoredCitizenId } from "../../utils/citizenStorage";
import { Maximize2, Minimize2, Volume2, Square } from "lucide-react";

function normalizeSpeechToken(value) {
  return String(value || "").normalize("NFKC").toLocaleLowerCase().match(/[\p{L}\p{N}_'-]+/gu)?.join("") || "";
}

function highlightSpokenWord(text, activeWord, activeOccurrence, occurrenceRef) {
  const token = normalizeSpeechToken(activeWord);
  if (!token || activeOccurrence < 0) return text;
  return String(text).split(/([\p{L}\p{N}_'-]+)/gu).map((part, idx) => {
    if (normalizeSpeechToken(part) !== token) return part;
    const occurrence = occurrenceRef.current;
    occurrenceRef.current += 1;
    return occurrence === activeOccurrence
      ? <mark key={`spoken-${idx}`} className="rounded bg-amber-200 text-amber-950 px-0.5">{part}</mark>
      : part;
  });
}

const WELCOME_MESSAGES = {
  en: "Hello! I’m VidyaSetu AI. I can help you explore welfare schemes, understand eligibility, prepare required documents, and make sense of your results. What would you like help with?",
  hi: "नमस्ते! मैं विद्यसेतु एआई हूँ। मैं सरकारी योजनाएँ खोजने, पात्रता समझने, ज़रूरी दस्तावेज़ जानने और आपके परिणाम समझने में मदद कर सकता हूँ। बताइए, आपको किस बारे में मदद चाहिए?",
  mr: "नमस्कार! मी विद्यसेतू एआय आहे. सरकारी योजना शोधणे, पात्रता समजून घेणे, आवश्यक कागदपत्रे जाणून घेणे आणि निकाल समजावून सांगणे यासाठी मी मदत करू शकतो. तुम्हाला कशाबद्दल मदत हवी आहे?",
  gu: "નમસ્તે! હું વિદ્યાસેતુ AI છું. સરકારી યોજનાઓ શોધવા, પાત્રતા સમજવા, જરૂરી દસ્તાવેજો જાણવા અને તમારા પરિણામો સમજવામાં હું મદદ કરી શકું છું. તમને શેમાં મદદ જોઈએ છે?",
  bn: "নমস্কার! আমি বিদ্যাসেতু AI। সরকারি প্রকল্প খুঁজতে, যোগ্যতা বুঝতে, প্রয়োজনীয় নথি জানতে এবং আপনার ফলাফল বুঝতে আমি সাহায্য করতে পারি। কীভাবে সাহায্য করব?",
  as: "নমস্কাৰ! মই বিদ্যাসেতু AI। চৰকাৰী আঁচনি বিচাৰি উলিওৱা, যোগ্যতা বুজা, প্ৰয়োজনীয় নথি জনা আৰু আপোনাৰ ফলাফল বুজাত মই সহায় কৰিব পাৰোঁ। আপোনাক কেনেদৰে সহায় কৰিম?",
  kn: "ನಮಸ್ಕಾರ! ನಾನು ವಿದ್ಯಾಸೇತು AI. ಸರ್ಕಾರಿ ಯೋಜನೆಗಳನ್ನು ಹುಡುಕಲು, ಅರ್ಹತೆಯನ್ನು ಅರ್ಥಮಾಡಿಕೊಳ್ಳಲು, ಅಗತ್ಯ ದಾಖಲೆಗಳನ್ನು ತಿಳಿಯಲು ಮತ್ತು ನಿಮ್ಮ ಫಲಿತಾಂಶಗಳನ್ನು ಅರ್ಥಮಾಡಿಕೊಳ್ಳಲು ಸಹಾಯ ಮಾಡುತ್ತೇನೆ. ನಿಮಗೆ ಯಾವ ಸಹಾಯ ಬೇಕು?",
  ml: "നമസ്കാരം! ഞാൻ വിദ്യാസേതു AI ആണ്. സർക്കാർ പദ്ധതികൾ കണ്ടെത്താനും അർഹത മനസ്സിലാക്കാനും ആവശ്യമായ രേഖകൾ അറിയാനും നിങ്ങളുടെ ഫലങ്ങൾ മനസ്സിലാക്കാനും ഞാൻ സഹായിക്കാം. എന്ത് സഹായമാണ് വേണ്ടത്?",
  or: "ନମସ୍କାର! ମୁଁ ବିଦ୍ୟାସେତୁ AI। ସରକାରୀ ଯୋଜନା ଖୋଜିବା, ଯୋଗ୍ୟତା ବୁଝିବା, ଆବଶ୍ୟକ ଦଲିଲ ଜାଣିବା ଏବଂ ଆପଣଙ୍କ ଫଳାଫଳ ବୁଝିବାରେ ମୁଁ ସାହାଯ୍ୟ କରିପାରିବି। କିପରି ସାହାଯ୍ୟ କରିବି?",
  pa: "ਸਤ ਸ੍ਰੀ ਅਕਾਲ! ਮੈਂ ਵਿਦਿਆਸੇਤੂ AI ਹਾਂ। ਸਰਕਾਰੀ ਯੋਜਨਾਵਾਂ ਲੱਭਣ, ਯੋਗਤਾ ਸਮਝਣ, ਲੋੜੀਂਦੇ ਦਸਤਾਵੇਜ਼ ਜਾਣਨ ਅਤੇ ਤੁਹਾਡੇ ਨਤੀਜੇ ਸਮਝਣ ਵਿੱਚ ਮੈਂ ਮਦਦ ਕਰ ਸਕਦਾ ਹਾਂ। ਤੁਹਾਨੂੰ ਕਿਸ ਗੱਲ ਵਿੱਚ ਮਦਦ ਚਾਹੀਦੀ ਹੈ?",
  ta: "வணக்கம்! நான் வித்யாசேது AI. அரசு திட்டங்களைக் கண்டறியவும், தகுதியைப் புரிந்துகொள்ளவும், தேவையான ஆவணங்களை அறியவும், உங்கள் முடிவுகளைப் புரிந்துகொள்ளவும் உதவுகிறேன். உங்களுக்கு என்ன உதவி வேண்டும்?",
  te: "నమస్కారం! నేను విద్యాసేతు AI. ప్రభుత్వ పథకాలను కనుగొనడం, అర్హతను అర్థం చేసుకోవడం, అవసరమైన పత్రాలను తెలుసుకోవడం, మీ ఫలితాలను వివరించడంలో సహాయపడతాను. మీకు ఏ సహాయం కావాలి?",
  ur: "السلام علیکم! میں ودیا سیتو AI ہوں۔ سرکاری اسکیمیں تلاش کرنے، اہلیت سمجھنے، ضروری دستاویزات جاننے اور اپنے نتائج سمجھنے میں میں آپ کی مدد کر سکتا ہوں۔ آپ کو کس بارے میں مدد چاہیے؟",
};

function getWelcomeMessage(language) {
  return WELCOME_MESSAGES[language] || WELCOME_MESSAGES.en;
}

function splitSpeechIntoChunks(text, maxLength = 180) {
  const source = String(text || "").trim();
  if (!source) return [];
  const sentences = typeof Intl.Segmenter === "function"
    ? [...new Intl.Segmenter(undefined, { granularity: "sentence" }).segment(source)].map((part) => part.segment)
    : source.match(/[^.!?।॥]+[.!?।॥]?/gu) || [source];
  const chunks = [];
  let current = "";
  const flush = () => {
    if (current.trim()) chunks.push(current.trim());
    current = "";
  };

  for (const sentence of sentences) {
    const value = sentence.trim();
    if (!value) continue;
    if (value.length <= maxLength && `${current} ${value}`.trim().length <= maxLength) {
      current = `${current} ${value}`.trim();
      continue;
    }
    flush();
    if (value.length <= maxLength) {
      current = value;
      continue;
    }
    let piece = "";
    for (const word of value.split(/\s+/u)) {
      if (piece && `${piece} ${word}`.length > maxLength) {
        chunks.push(piece);
        piece = "";
      }
      piece = `${piece} ${word}`.trim();
    }
    current = piece;
  }
  flush();
  return chunks;
}

const CHAT_HISTORY_KEY = "vidyasetu.chat.history.v1";
const CHAT_PANEL_KEY = "vidyasetu.chat.panel.v1";
const SPEECH_RATE = 1;

function loadChatHistory(language) {
  const welcome = [{ role: "assistant", content: getWelcomeMessage(language), sources: [], isWelcome: true }];
  try {
    const stored = JSON.parse(window.sessionStorage.getItem(CHAT_HISTORY_KEY) || "null");
    if (!Array.isArray(stored)) return welcome;
    const messages = stored
      .filter((message) => ["user", "assistant"].includes(message?.role) && typeof message.content === "string")
      .slice(-60)
      .map((message) => ({
        role: message.role,
        content: message.content,
        sources: Array.isArray(message.sources) ? message.sources : [],
        ...(message.isWelcome ? { isWelcome: true } : {}),
      }));
    return messages.length ? messages : welcome;
  } catch {
    return welcome;
  }
}

function loadPanelRect() {
  try {
    const rect = JSON.parse(window.sessionStorage.getItem(CHAT_PANEL_KEY) || "null");
    if (Number.isFinite(rect?.width) && Number.isFinite(rect?.height)) return rect;
  } catch {
    // Ignore unavailable or malformed session storage.
  }
  return null;
}

function renderInlineTokens(text, activeWord = "", activeOccurrence = -1, occurrenceRef = { current: 0 }) {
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
          {highlightSpokenWord(linkMatch[1], activeWord, activeOccurrence, occurrenceRef)}
        </a>
      );
    }

    const boldMatch = part.match(/^(?:\*\*([^*]+)\*\*|__([^_]+)__)$/);
    if (boldMatch) {
      return (
        <strong key={idx} className="font-semibold text-stone-900">
          {highlightSpokenWord(boldMatch[1] || boldMatch[2], activeWord, activeOccurrence, occurrenceRef)}
        </strong>
      );
    }

    const italicMatch = part.match(/^\*([^*\n]+)\*$/);
    if (italicMatch) {
      return (
        <em key={idx} className="italic text-stone-700">
          {highlightSpokenWord(italicMatch[1], activeWord, activeOccurrence, occurrenceRef)}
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
          {highlightSpokenWord(codeMatch[1], activeWord, activeOccurrence, occurrenceRef)}
        </code>
      );
    }

    return <span key={idx}>{highlightSpokenWord(part, activeWord, activeOccurrence, occurrenceRef)}</span>;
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

function renderFormattedMessage(text, activeWord = "", activeOccurrence = -1) {
  const lines = String(text || "").split("\n");
  const blocks = [];
  const occurrenceRef = { current: 0 };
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
                  {renderInlineTokens(h, activeWord, activeOccurrence, occurrenceRef)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-stone-200 bg-white">
              {rows.map((row, rIdx) => (
                <tr key={rIdx} className={rIdx % 2 === 1 ? "bg-stone-50/70" : ""}>
                  {headers.map((_, cIdx) => (
                    <td key={cIdx} className="px-2.5 py-2 align-top text-stone-700">
                      {renderInlineTokens(row[cIdx] ?? "", activeWord, activeOccurrence, occurrenceRef)}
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
          {renderInlineTokens(headingMatch[1], activeWord, activeOccurrence, occurrenceRef)}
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
          <span className="flex-1">{renderInlineTokens(numMatch[2], activeWord, activeOccurrence, occurrenceRef)}</span>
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
          <span className="flex-1">{renderInlineTokens(bulletMatch[1], activeWord, activeOccurrence, occurrenceRef)}</span>
        </div>
      );
      i += 1;
      continue;
    }

    // Regular paragraph line
    blocks.push(<div key={`p-${i}`}>{renderInlineTokens(line, activeWord, activeOccurrence, occurrenceRef)}</div>);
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
  const { t, language } = useLanguage();
  const [open, setOpen] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [input, setInput] = useState("");
  const [selectedFile, setSelectedFile] = useState(null);
  const [previewItem, setPreviewItem] = useState(null);
  const [loading, setLoading] = useState(false);
  const [listening, setListening] = useState(false);
  const [speakingIndex, setSpeakingIndex] = useState(null);
  const [speakingWord, setSpeakingWord] = useState("");
  const [speakingOccurrence, setSpeakingOccurrence] = useState(-1);
  const [speechStatus, setSpeechStatus] = useState("");
  const [speechStatusIndex, setSpeechStatusIndex] = useState(null);
  const [messages, setMessages] = useState(() => loadChatHistory(language));
  const [panelRect, setPanelRect] = useState(loadPanelRect);
  const endRef = useRef(null);
  const fileInputRef = useRef(null);
  const recognitionRef = useRef(null);
  const baseInputRef = useRef("");
  const widgetRef = useRef(null);
  const panelRef = useRef(null);
  const resizeRef = useRef(null);
  const speechRunRef = useRef(0);
  const speechWorkerRef = useRef(null);
  const speechAudioRef = useRef(null);
  const speechSourceRef = useRef(null);
  const speechProgressRef = useRef(null);
  const speechPendingRef = useRef(new Map());
  const speechRequestRef = useRef(0);
  const speechReadyRef = useRef(null);
  const speechLanguageRef = useRef(language);

  const stopSpeech = useCallback(() => {
    speechRunRef.current += 1;
    window.speechSynthesis?.cancel();
    try { speechSourceRef.current?.stop?.(); } catch { /* The audio may have ended already. */ }
    speechSourceRef.current = null;
    if (speechProgressRef.current) window.clearInterval(speechProgressRef.current);
    speechProgressRef.current = null;
    speechWorkerRef.current?.postMessage({ type: "stop" });
    for (const pending of speechPendingRef.current.values()) {
      pending.rejectPlan?.(new Error("Speech stopped."));
      pending.reject(new Error("Speech stopped."));
    }
    speechPendingRef.current.clear();
    setSpeakingIndex(null);
    setSpeakingWord("");
    setSpeakingOccurrence(-1);
    setSpeechStatus("");
    setSpeechStatusIndex(null);
    window.dispatchEvent(new CustomEvent("a11y-speech-status", { detail: { status: "" } }));
  }, []);

  const ensureIndicSpeechWorker = useCallback(() => {
    if (speechReadyRef.current) return speechReadyRef.current;
    speechReadyRef.current = new Promise((resolve, reject) => {
      const worker = new Worker(`${import.meta.env.BASE_URL}mithi/worker.mjs`, { type: "module" });
      speechWorkerRef.current = worker;
      let ready = false;
      worker.onmessage = ({ data }) => {
        if (data.type === "progress") {
          const loaded = Math.max(0, Number(data.loaded) || 0);
          const total = Math.max(1, Number(data.total) || 1);
          setSpeechStatus(data.stage?.startsWith("Downloading")
            ? `Preparing voice (${Math.min(99, Math.round(loaded * 100 / total))}%)…`
            : "Preparing voice…");
        } else if (data.type === "ready") {
          ready = true;
          setSpeechStatus("");
          resolve(worker);
        } else if (data.type === "error") {
          const pending = speechPendingRef.current.get(data.id);
          if (pending) {
            speechPendingRef.current.delete(data.id);
            const error = new Error(data.message || "Speech generation failed.");
            pending.rejectPlan?.(error);
            pending.reject(error);
          } else if (!ready) {
            speechReadyRef.current = null;
            reject(new Error(data.message || "Could not prepare the speech model."));
          }
        } else if (data.type === "plan") {
          const pending = speechPendingRef.current.get(data.id);
          if (pending) pending.resolvePlan(data);
        } else if (data.type === "chunk") {
          speechPendingRef.current.get(data.id)?.chunks.push(data);
        } else if (data.type === "done") {
          const pending = speechPendingRef.current.get(data.id);
          if (pending) {
            speechPendingRef.current.delete(data.id);
            pending.resolve({ plan: pending.plan, chunks: pending.chunks });
          }
        }
      };
      worker.onerror = (event) => {
        speechReadyRef.current = null;
        reject(event.error || new Error("Could not load the speech model."));
      };
      worker.postMessage({
        type: "init",
        base: "https://huggingface.co/Oomni/mithi-v1-edge/resolve/main/",
        threads: 2,
      });
    });
    return speechReadyRef.current;
  }, []);

  useEffect(() => {
    if (speechLanguageRef.current === language) return;
    speechLanguageRef.current = language;
    if (!({ en: 1, hi: 1, mr: 1, gu: 1, bn: 1, kn: 1, ml: 1, or: 1, pa: 1, ta: 1, te: 1 })[language]) return;
    setSpeechStatus("Preparing voice…");
    ensureIndicSpeechWorker().catch((error) => {
      setSpeechStatus(error.message || "Could not prepare the speech model.");
    });
  }, [language, ensureIndicSpeechWorker]);

  // Warm the speech model while the user is using the chat, instead of making
  // the first speaker-button press wait for model initialization/download.
  useEffect(() => {
    if (!open) return;
    const supported = ["en", "hi", "mr", "gu", "bn", "kn", "ml", "or", "pa", "ta", "te"];
    if (supported.includes(language)) ensureIndicSpeechWorker().catch(() => {});
  }, [open, language, ensureIndicSpeechWorker]);

  useEffect(() => {
    try {
      const persisted = messages.slice(-40).map(({ role, content, sources, isWelcome }) => ({
        role,
        content: String(content || "").slice(0, 20000),
        sources: Array.isArray(sources) ? sources.slice(0, 8) : [],
        isWelcome,
      }));
      window.sessionStorage.setItem(CHAT_HISTORY_KEY, JSON.stringify(persisted));
    } catch {
      // Keep the current conversation usable when browser storage is unavailable.
    }
  }, [messages]);

  useEffect(() => {
    try {
      if (panelRect) window.sessionStorage.setItem(CHAT_PANEL_KEY, JSON.stringify(panelRect));
      else window.sessionStorage.removeItem(CHAT_PANEL_KEY);
    } catch {
      // Keep resizing usable when browser storage is unavailable.
    }
  }, [panelRect]);

  useEffect(() => {
    const handlePointerMove = (event) => {
      const start = resizeRef.current;
      if (!start) return;
      const dx = event.clientX - start.x;
      const dy = event.clientY - start.y;
      const maxWidth = Math.max(300, Math.min(1100, window.innerWidth - 24));
      const maxHeight = Math.max(360, Math.min(1000, window.innerHeight - 24));
      const width = Math.min(maxWidth, Math.max(300, start.width + (start.direction.includes("w") ? -dx : start.direction.includes("e") ? dx : 0)));
      const height = Math.min(maxHeight, Math.max(360, start.height + (start.direction.includes("n") ? -dy : start.direction.includes("s") ? dy : 0)));
      setPanelRect({
        width,
        height,
        right: start.direction.includes("e") ? Math.max(12, start.right - (width - start.width)) : start.right,
        bottom: start.direction.includes("s") ? Math.max(12, start.bottom - (height - start.height)) : start.bottom,
      });
    };
    const handlePointerUp = () => { resizeRef.current = null; };
    document.addEventListener("pointermove", handlePointerMove);
    document.addEventListener("pointerup", handlePointerUp);
    return () => {
      document.removeEventListener("pointermove", handlePointerMove);
      document.removeEventListener("pointerup", handlePointerUp);
    };
  }, []);

  const beginResize = (event, direction) => {
    event.preventDefault();
    event.stopPropagation();
    const rect = panelRef.current?.getBoundingClientRect();
    if (!rect) return;
    resizeRef.current = {
      direction,
      x: event.clientX,
      y: event.clientY,
      width: rect.width,
      height: rect.height,
      right: window.innerWidth - rect.right,
      bottom: window.innerHeight - rect.bottom,
    };
  };

  useEffect(() => {
    setMessages((current) => {
      if (current.length !== 1 || !current[0]?.isWelcome) return current;
      return [{ ...current[0], content: getWelcomeMessage(language) }];
    });
  }, [language]);

  useEffect(() => {
    if (open) {
      endRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [messages, open, loading]);

  useEffect(() => {
    return () => {
      recognitionRef.current?.stop();
      stopSpeech();
      speechWorkerRef.current?.terminate();
      speechAudioRef.current?.close?.();
    };
  }, [stopSpeech]);

  useEffect(() => {
    if (!open) return undefined;
    const handleOutsidePointer = (event) => {
      if (!widgetRef.current?.contains(event.target) && !previewItem) {
        stopSpeech();
        setOpen(false);
      }
    };
    document.addEventListener("pointerdown", handleOutsidePointer);
    return () => document.removeEventListener("pointerdown", handleOutsidePointer);
  }, [open, previewItem, stopSpeech]);

  const toggleSpeech = async (message, messageIndex, forceStart = false) => {
    if (speakingIndex === messageIndex && !forceStart) {
      stopSpeech();
      return;
    }
    if (speakingIndex !== null || speechStatus) stopSpeech();
    const runId = speechRunRef.current + 1;
    speechRunRef.current = runId;
    setSpeakingWord("");
    setSpeakingOccurrence(-1);
    setSpeakingIndex(messageIndex);
    setSpeechStatus("Preparing voice…");
    setSpeechStatusIndex(messageIndex);
    if (messageIndex === "a11y") window.dispatchEvent(new CustomEvent("a11y-speech-status", { detail: { status: "Preparing voice…" } }));
    const speechText = String(message || "")
        .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, "$1")
        .replace(/[#*_`>|]/g, " ")
        .replace(/\s+/g, " ")
        .trim();
    const langCode = ({ en: "en", hi: "hi", mr: "mr", gu: "gu", bn: "bn", kn: "kn", ml: "ml", or: "or", pa: "pa", ta: "ta", te: "te" })[language];
    if (!speechText || !langCode) {
      setSpeechStatus("Speech is unavailable for this language.");
      setSpeakingIndex(null);
      if (messageIndex === "a11y") window.dispatchEvent(new CustomEvent("a11y-speech-status", { detail: { status: "Speech is unavailable for this language." } }));
      return;
    }
    try {
      const AudioContextClass = window.AudioContext || window.webkitAudioContext;
      if (!AudioContextClass) throw new Error("This browser does not support audio playback.");
      if (!speechAudioRef.current || speechAudioRef.current.state === "closed") {
        speechAudioRef.current = new AudioContextClass({ sampleRate: 24000 });
      }
      await speechAudioRef.current.resume();
      const worker = await ensureIndicSpeechWorker();
      if (speechRunRef.current !== runId) return;
      const id = ++speechRequestRef.current;
      let resolvePlan;
      let rejectPlan;
      const planPromise = new Promise((resolve, reject) => { resolvePlan = resolve; rejectPlan = reject; });
      let resolveDone;
      let rejectDone;
      const donePromise = new Promise((resolve, reject) => { resolveDone = resolve; rejectDone = reject; });
      speechPendingRef.current.set(id, { plan: null, chunks: [], resolvePlan: (plan) => { speechPendingRef.current.get(id).plan = plan; resolvePlan(plan); }, rejectPlan, resolve: resolveDone, reject: rejectDone });
      worker.postMessage({ type: "synth", id, text: speechText, lang: langCode, voice: "jahnavi", opts: { speed: SPEECH_RATE } });
      const plan = await planPromise;
      speechPendingRef.current.get(id).plan = plan;
      setSpeechStatus("Generating speech…");
      const result = await donePromise;
      if (speechRunRef.current !== runId) return;
      if (messageIndex === "a11y") window.dispatchEvent(new CustomEvent("a11y-speech-status", { detail: { status: "Reading selected text…" } }));

      const ordered = [...result.chunks].sort((a, b) => a.piece - b.piece);
      const pieceChunks = [];
      for (const chunk of ordered) (pieceChunks[chunk.piece] ||= []).push(chunk);
      const pieceOffsets = [];
      let sampleCount = 0;
      for (let piece = 0; piece < pieceChunks.length; piece += 1) {
        if (piece > 0) sampleCount += 3600;
        pieceOffsets[piece] = sampleCount;
        sampleCount += pieceChunks[piece].reduce((total, chunk) => total + chunk.audio.length, 0);
      }
      const audioData = new Float32Array(sampleCount);
      const wordTimes = [];
      for (let piece = 0; piece < pieceChunks.length; piece += 1) {
        let cursor = pieceOffsets[piece];
        for (const chunk of pieceChunks[piece]) {
          audioData.set(chunk.audio, cursor);
          cursor += chunk.audio.length;
          for (const [wordIndex, seconds] of chunk.words || []) wordTimes[piece] ||= [], wordTimes[piece][wordIndex] = seconds;
        }
      }
      const audioBuffer = speechAudioRef.current.createBuffer(1, audioData.length, 24000);
      audioBuffer.copyToChannel(audioData, 0);
      const source = speechAudioRef.current.createBufferSource();
      source.buffer = audioBuffer;
      source.connect(speechAudioRef.current.destination);
      speechSourceRef.current = source;
      setSpeechStatus("");
      setSpeechStatusIndex(null);
      const phraseList = plan.text || [];
      const startAt = speechAudioRef.current.currentTime + 0.05;
      speechProgressRef.current = window.setInterval(() => {
        if (speechRunRef.current !== runId) return;
        const elapsed = speechAudioRef.current.currentTime - startAt;
        let activePiece = -1;
        for (let piece = pieceOffsets.length - 1; piece >= 0; piece -= 1) {
          if (elapsed >= pieceOffsets[piece] / 24000) { activePiece = piece; break; }
        }
        const phrase = phraseList[activePiece];
        if (phrase) {
          const localTime = elapsed - pieceOffsets[activePiece] / 24000;
          const words = wordTimes[activePiece] || [];
          const activeWord = words.reduce((best, time, index) => Number.isFinite(time) && time <= localTime ? index : best, -1);
          const spokenToken = normalizeSpeechToken(phrase.words?.[activeWord]);
          if (spokenToken) {
            const occurrence = phraseList.slice(0, activePiece).reduce((total, item) =>
              total + (item.words || []).filter((word) => normalizeSpeechToken(word) === spokenToken).length, 0)
              + (phrase.words || []).slice(0, activeWord).filter((word) => normalizeSpeechToken(word) === spokenToken).length;
            setSpeakingWord(phrase.words[activeWord]);
            setSpeakingOccurrence(occurrence);
          } else {
            setSpeakingWord("");
            setSpeakingOccurrence(-1);
          }
        }
      }, 100);
      source.onended = () => {
        if (speechRunRef.current !== runId) return;
        if (speechProgressRef.current) window.clearInterval(speechProgressRef.current);
        speechProgressRef.current = null;
        speechSourceRef.current = null;
        setSpeakingIndex(null);
        setSpeakingWord("");
        setSpeakingOccurrence(-1);
        setSpeechStatus("");
        setSpeechStatusIndex(null);
        if (messageIndex === "a11y") window.dispatchEvent(new CustomEvent("a11y-speech-status", { detail: { status: "" } }));
      };
      source.start(startAt);
    } catch (error) {
      if (speechRunRef.current !== runId) return;
      setSpeakingIndex(null);
      setSpeechStatus(error.message || "Could not generate speech.");
      setSpeechStatusIndex(messageIndex);
      if (messageIndex === "a11y") window.dispatchEvent(new CustomEvent("a11y-speech-status", { detail: { status: error.message || "Could not generate speech." } }));
    }
  };

  useEffect(() => {
    const handlePrepareVoice = async () => {
      const supported = ["en", "hi", "mr", "gu", "bn", "kn", "ml", "or", "pa", "ta", "te"];
      if (!supported.includes(language)) {
        window.dispatchEvent(new CustomEvent("a11y-speech-status", { detail: { status: "Speech is unavailable for this language." } }));
        return;
      }
      setSpeechStatusIndex("a11y");
      setSpeechStatus("Preparing voice…");
      try {
        await ensureIndicSpeechWorker();
        setSpeechStatusIndex(null);
        setSpeechStatus("");
        window.dispatchEvent(new CustomEvent("a11y-speech-status", { detail: { status: "Voice ready. Select text to read aloud." } }));
      } catch (error) {
        const message = error.message || "Could not prepare the speech model.";
        setSpeechStatusIndex(null);
        setSpeechStatus("");
        window.dispatchEvent(new CustomEvent("a11y-speech-status", { detail: { status: message } }));
      }
    };
    const handleReadSelection = (event) => {
      if (event.detail?.text) void toggleSpeech(event.detail.text, "a11y", true);
    };
    const handleStopReading = () => stopSpeech();
    window.addEventListener("a11y-prepare-voice", handlePrepareVoice);
    window.addEventListener("a11y-read-selection", handleReadSelection);
    window.addEventListener("a11y-stop-reading", handleStopReading);
    return () => {
      window.removeEventListener("a11y-prepare-voice", handlePrepareVoice);
      window.removeEventListener("a11y-read-selection", handleReadSelection);
      window.removeEventListener("a11y-stop-reading", handleStopReading);
    };
  }, [toggleSpeech, stopSpeech, ensureIndicSpeechWorker, language]);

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

  const resizeHandles = [
    { direction: "n", label: "top edge", className: "top-0 inset-x-16 h-2 cursor-n-resize" },
    { direction: "s", label: "bottom edge", className: "bottom-0 inset-x-16 h-2 cursor-s-resize" },
    { direction: "e", label: "right edge", className: "right-0 inset-y-16 w-2 cursor-e-resize" },
    { direction: "w", label: "left edge", className: "left-0 inset-y-16 w-2 cursor-w-resize" },
  ];

  return (
    <div
      id="vidyasetu-chat-widget"
      ref={widgetRef}
      className="fixed z-50"
      style={{
        right: `${panelRect?.right ?? 20}px`,
        bottom: `${panelRect?.bottom ?? 20}px`,
        maxWidth: "calc(100vw - 24px)",
        maxHeight: "calc(100vh - 24px)",
        ...(open ? {
          width: panelRect ? `${panelRect.width}px` : expanded ? "min(760px, 94vw)" : "min(420px, calc(100vw - 32px))",
          height: panelRect ? `${panelRect.height}px` : expanded ? "min(780px, 86vh)" : "540px",
        } : {}),
      }}
    >
      {open ? (
        <div
          ref={panelRef}
          style={{ width: "100%", height: "100%", minWidth: "min(300px, 90vw)", minHeight: "360px", maxWidth: "calc(100vw - 24px)", maxHeight: "calc(100vh - 24px)" }}
          className="relative bg-white border border-amber-200 rounded-2xl shadow-2xl flex flex-col overflow-hidden"
        >
          {resizeHandles.map((handle) => (
            <div
              key={handle.direction}
              aria-hidden="true"
              onPointerDown={(event) => beginResize(event, handle.direction)}
              className={`absolute z-40 touch-none hover:bg-amber-500/25 ${handle.className}`}
            />
          ))}
          <div className="bg-[#0B2C52] border-b-2 border-[#F58220] text-white px-4 py-3 flex items-center justify-between">
            <div className="flex items-center gap-2.5 min-w-0">
              <span className="inline-flex items-center justify-center h-8 w-8 rounded-full bg-white shadow-xs shrink-0">
                <VidyaSetuAiIcon className="h-5 w-5" />
              </span>
              <div className="min-w-0">
                <div className="font-semibold text-sm truncate">{t("chat.title")}</div>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => {
                  setPanelRect(null);
                  setExpanded((prev) => !prev);
                }}
                className="inline-flex items-center justify-center h-8 w-8 text-amber-100 hover:text-white border border-amber-700 hover:border-amber-400 rounded-lg transition-colors"
                title={expanded ? t("chat.collapse") : t("chat.expand")}
                aria-label={expanded ? t("chat.collapse") : t("chat.expand")}
              >
                {expanded ? <Minimize2 className="h-4 w-4" aria-hidden="true" /> : <Maximize2 className="h-4 w-4" aria-hidden="true" />}
              </button>
              <button
                type="button"
                onClick={() => {
                  stopSpeech();
                  setOpen(false);
                }}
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
                      : renderFormattedMessage(
                          m.content,
                          speakingIndex === idx ? speakingWord : "",
                          speakingIndex === idx ? speakingOccurrence : -1
                        )}
                  </div>
                  {m.role === "assistant" && m.content && (
                    <>
                    <button
                      type="button"
                      onClick={() => toggleSpeech(m.content, idx)}
                      className="mt-2 inline-flex h-7 w-7 items-center justify-center rounded-md text-stone-500 hover:bg-amber-50 hover:text-amber-900 focus-visible:outline-2 focus-visible:outline-amber-700"
                      aria-label={speakingIndex === idx ? "Stop reading response aloud" : "Read response aloud"}
                      title={speakingIndex === idx ? "Stop reading aloud" : "Read aloud"}
                    >
                      {speakingIndex === idx ? <Square className="h-3.5 w-3.5" aria-hidden="true" /> : <Volume2 className="h-4 w-4" aria-hidden="true" />}
                    </button>
                    {speechStatus && speechStatusIndex === idx && (
                      <span className="ml-2 text-[11px] text-stone-500" role="status">{speechStatus}</span>
                    )}
                    </>
                  )}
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
