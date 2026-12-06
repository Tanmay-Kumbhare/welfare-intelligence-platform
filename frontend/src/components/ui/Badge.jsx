// Two shapes from the mockup:
//  - status badge: mono font, sharp corners (.badge / .badge-ok / .badge-excl)
//  - chip: sans font, fully rounded (.chip) -- used for document/category tags
const STATUS_VARIANTS = {
  ok: "bg-[#DCFCE7] text-[#166534] border border-[#BBF7D0]",
  excl: "bg-[#FEE2E2] text-[#991B1B] border border-[#FECACA]",
  neutral: "bg-[#F1F5F9] text-[#475569] border border-[#E2E8F0]",
};

export default function Badge({ variant = "neutral", pill = false, className = "", children }) {
  if (pill) {
    return (
      <span
        className={`inline-flex items-center rounded-full border border-line bg-paper px-2.5 py-1 text-xs text-ink-soft font-sans ${className}`}
      >
        {children}
      </span>
    );
  }
  return (
    <span
      className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium whitespace-nowrap ${STATUS_VARIANTS[variant]} ${className}`}
    >
      {children}
    </span>
  );
}
