/**
 * Lightweight inline SVG icons modeled on VidyaSetu's civic brand palette.
 * Each icon accepts `className` and stays under ~1 KB with zero extra HTTP requests.
 */

export function StudentSvg({ className = "h-5 w-5" }) {
  return (
    <svg viewBox="0 0 32 32" fill="none" aria-hidden="true" className={className}>
      {/* Mortarboard Cap + Tassel */}
      <path d="M16 4 L29 9.5 L16 15 L3 9.5 Z" fill="currentColor" />
      <path d="M9.5 12.2 V17.2 C11.8 19.2 20.2 19.2 22.5 17.2 V12.2 L16 15 Z" fill="currentColor" opacity="0.9" />
      <rect x="26.2" y="10.2" width="1.8" height="9" rx="0.9" fill="#F58220" />
      {/* Shoulders / Collar */}
      <path d="M6.5 28 C7.3 22.2 11.2 19.5 16 19.5 C20.8 19.5 24.7 22.2 25.5 28 H6.5 Z" fill="currentColor" />
      <path d="M13 19.7 L16 24.8 L19 19.7" stroke="#FFFFFF" strokeWidth="1.6" strokeLinejoin="round" fill="none" />
    </svg>
  );
}

export function BookSvg({ className = "h-5 w-5" }) {
  return (
    <svg viewBox="0 0 32 32" fill="none" aria-hidden="true" className={className}>
      {/* Outer Cover */}
      <path d="M4 9 V24 C8 22.8 12 23.2 15 25.5 M28 9 V24 C24 22.8 20 23.2 17 25.5" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round" />
      {/* Center Spine */}
      <line x1="16" y1="8.5" x2="16" y2="27" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
      {/* Inner Green Knowledge Pages */}
      <path d="M7.5 6.5 C10.8 6.8 13.5 8 15 10 V22 C12.5 20.6 9.8 20.3 7.5 20.7 Z" stroke="#138808" strokeWidth="2" strokeLinejoin="round" fill="none" />
      <path d="M24.5 6.5 C21.2 6.8 18.5 8 17 10 V22 C19.5 20.6 22.2 20.3 24.5 20.7 Z" stroke="#138808" strokeWidth="2" strokeLinejoin="round" fill="none" />
    </svg>
  );
}

export function CropSvg({ className = "h-5 w-5" }) {
  return (
    <svg viewBox="0 0 32 32" fill="none" aria-hidden="true" className={className}>
      {/* Tricolor Framing Arcs */}
      <path d="M8.5 8.5 A11.5 11.5 0 0 1 26.5 19.5" stroke="#F58220" strokeWidth="2.2" strokeLinecap="round" />
      <path d="M24.5 23.5 A11.5 11.5 0 0 1 6.5 10.5" stroke="#138808" strokeWidth="2.2" strokeLinecap="round" />
      {/* Sprout Leaves */}
      <path d="M15.4 26.5 C15.2 21 13 17.5 7.5 14 C12.8 14.4 16 17.2 16 22 C16.2 15.2 20.2 10 27.5 8.5 C24.5 15.8 20.8 19.5 16.8 21.8 L16.6 26.5 Z" fill="#16A34A" />
    </svg>
  );
}

export function SeniorSvg({ className = "h-5 w-5" }) {
  return (
    <svg viewBox="0 0 32 32" fill="none" aria-hidden="true" className={className}>
      {/* Left Senior + Cane */}
      <circle cx="11" cy="7.5" r="2.6" fill="currentColor" />
      <path d="M7.2 12.2 C7.2 11.2 8.2 10.6 11 10.6 C13.8 10.6 14.8 11.2 14.8 12.2 L15.4 19.5 H13.4 V27.5 H11.4 V21 H10.6 V27.5 H8.6 V19.5 H6.6 Z" fill="currentColor" />
      <path d="M5 27.5 V18.2 C5 16.8 6.8 16.8 6.8 18.2" stroke="#F58220" strokeWidth="1.7" strokeLinecap="round" />
      {/* Right Senior + Cane */}
      <circle cx="21" cy="8.5" r="2.5" fill="currentColor" />
      <path d="M17.5 13 C17.5 12 18.5 11.4 21 11.4 C23.5 11.4 24.5 12 24.5 13 L25.6 22 H23.2 V27.5 H21.4 V22 H20.6 V27.5 H18.8 V22 H16.4 Z" fill="currentColor" />
      <path d="M27 27.5 V19 C27 17.6 25.2 17.6 25.2 19" stroke="#F58220" strokeWidth="1.7" strokeLinecap="round" />
    </svg>
  );
}

export function PwdSvg({ className = "h-5 w-5" }) {
  return (
    <svg viewBox="0 0 32 32" fill="none" aria-hidden="true" className={className}>
      <circle cx="14.5" cy="6.5" r="2.6" fill="currentColor" />
      <path d="M13 10.5 H16.5 L17.5 16.5 H23 L25 22.5" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M12.5 13.5 A6.5 6.5 0 1 0 21 21.8" stroke="currentColor" strokeWidth="2.3" strokeLinecap="round" fill="none" />
      <circle cx="15" cy="20.5" r="2.2" fill="#F58220" />
    </svg>
  );
}

export function TractorSvg({ className = "h-5 w-5" }) {
  return (
    <svg viewBox="0 0 32 32" fill="none" aria-hidden="true" className={className}>
      <path d="M6 12 H17 L19 18 H6 Z" fill="#F58220" />
      <path d="M14 12 L16 8 H20" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
      <circle cx="9" cy="22.5" r="3.5" stroke="currentColor" strokeWidth="2.2" fill="#FFFFFF" />
      <circle cx="22.5" cy="20.5" r="5.5" stroke="currentColor" strokeWidth="2.5" fill="#FFFFFF" />
      <circle cx="22.5" cy="20.5" r="2" fill="#F58220" />
    </svg>
  );
}
