import { useState, type ButtonHTMLAttributes, type ReactNode } from "react";
import { useSettings } from "./settings";

type Variant = "primary" | "secondary" | "danger" | "urgent" | "quiet";

const VARIANTS: Record<Variant, string> = {
  primary: "bg-ink text-white hover:bg-ink-dark disabled:bg-line disabled:text-muted",
  secondary: "border-2 border-ink bg-white text-ink hover:bg-mist",
  danger: "border-2 border-scam bg-white text-scam hover:bg-red-50",
  urgent: "bg-scam text-white hover:bg-red-800",
  quiet: "text-ink underline underline-offset-4 hover:text-ink-dark",
};

export function Button({
  variant = "primary",
  className = "",
  children,
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant }) {
  const shape = variant === "quiet" ? "py-2" : "min-h-[3.25rem] rounded-lg px-4 py-2";
  return (
    <button
      type="button"
      className={`inline-flex items-center justify-center gap-2 font-bold disabled:cursor-not-allowed ${shape} ${VARIANTS[variant]} ${className}`}
      {...rest}
    >
      {children}
    </button>
  );
}

export function LinkButton({
  href,
  variant = "secondary",
  className = "",
  children,
  ...rest
}: {
  href: string;
  variant?: Variant;
  className?: string;
  children: ReactNode;
  download?: string;
  target?: string;
  rel?: string;
}) {
  return (
    <a
      href={href}
      className={`inline-flex min-h-[3.25rem] items-center justify-center gap-2 rounded-lg px-4 py-2 font-bold no-underline ${VARIANTS[variant]} ${className}`}
      {...rest}
    >
      {children}
    </a>
  );
}

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    // Clipboard API needs HTTPS; fall back to a hidden textarea.
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    return ok;
  }
}

export function CopyButton({ text, label }: { text: string; label?: string }) {
  const { t } = useSettings();
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      onClick={async () => {
        if (await copyText(text)) {
          setCopied(true);
          setTimeout(() => setCopied(false), 2000);
        }
      }}
      className="inline-flex min-h-11 shrink-0 items-center gap-1.5 rounded-md border border-line px-3 text-sm font-bold text-ink hover:bg-mist"
      aria-label={label ? `${t("copy")}: ${label}` : t("copy")}
    >
      <Icon name={copied ? "check" : "copy"} />
      <span aria-live="polite">{copied ? t("copied") : t("copy")}</span>
    </button>
  );
}

const PATHS: Record<string, ReactNode> = {
  shield: <path d="M12 2 4 5v6c0 5 3.4 9.4 8 11 4.6-1.6 8-6 8-11V5z" />,
  camera: (
    <>
      <path d="M4 7h3l2-3h6l2 3h3v13H4z" />
      <circle cx="12" cy="13" r="3.5" />
    </>
  ),
  mic: (
    <>
      <rect x="9" y="3" width="6" height="11" rx="3" />
      <path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
    </>
  ),
  phone: (
    <path d="M5 3h4l2 5-2.5 1.5a11 11 0 0 0 6 6L16 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 5a2 2 0 0 1 2-2z" />
  ),
  check: <path d="m5 12 5 5 9-10" />,
  x: <path d="M6 6l12 12M18 6 6 18" />,
  copy: (
    <>
      <rect x="9" y="9" width="11" height="11" rx="2" />
      <path d="M5 15V5a1 1 0 0 1 1-1h9" />
    </>
  ),
  download: <path d="M12 4v11m-5-5 5 5 5-5M5 20h14" />,
  chevron: <path d="m9 6 6 6-6 6" />,
  external: <path d="M14 4h6v6M20 4l-9 9M18 14v6H4V6h6" />,
  search: (
    <>
      <circle cx="10.5" cy="10.5" r="6" />
      <path d="m15 15 5 5" />
    </>
  ),
};

export function Icon({ name, className = "size-5" }: { name: keyof typeof PATHS; className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      className={className}
      fill="none"
      stroke="currentColor"
      strokeWidth={2.2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {PATHS[name]}
    </svg>
  );
}

export function ErrorNote({ children }: { children: ReactNode }) {
  return (
    <p role="alert" className="rounded-lg border-2 border-scam bg-red-50 p-3 font-bold text-scam">
      {children}
    </p>
  );
}
