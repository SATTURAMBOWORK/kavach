import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { translate, type Lang, type StringKey } from "./i18n";

// Browser storage can be missing or throw (private mode, blocked site data). It only holds
// conveniences, so every access is guarded and the app works without it.
export const store = {
  get(key: string): string | null {
    try {
      return localStorage.getItem(`kavach.${key}`);
    } catch {
      return null;
    }
  },
  set(key: string, value: string | null) {
    try {
      if (value === null) localStorage.removeItem(`kavach.${key}`);
      else localStorage.setItem(`kavach.${key}`, value);
    } catch {
      // ignore
    }
  },
};

function initialLang(): Lang {
  const saved = store.get("lang");
  if (saved === "en" || saved === "hi") return saved;
  return navigator.language?.toLowerCase().startsWith("hi") ? "hi" : "en";
}

type Settings = {
  lang: Lang;
  setLang: (l: Lang) => void;
  bigText: boolean;
  setBigText: (b: boolean) => void;
  t: (key: StringKey, vars?: Record<string, string | number>) => string;
};

const SettingsContext = createContext<Settings | null>(null);

export function SettingsProvider({ children }: { children: ReactNode }) {
  const [lang, setLangState] = useState<Lang>(initialLang);
  const [bigText, setBigTextState] = useState(() => store.get("bigText") === "1");

  useEffect(() => {
    document.documentElement.lang = lang;
    document.documentElement.classList.toggle("big-text", bigText);
  }, [lang, bigText]);

  const value = useMemo<Settings>(
    () => ({
      lang,
      setLang: (l) => {
        store.set("lang", l);
        setLangState(l);
      },
      bigText,
      setBigText: (b) => {
        store.set("bigText", b ? "1" : null);
        setBigTextState(b);
      },
      t: (key, vars) => translate(lang, key, vars),
    }),
    [lang, bigText],
  );
  return <SettingsContext.Provider value={value}>{children}</SettingsContext.Provider>;
}

export function useSettings(): Settings {
  const s = useContext(SettingsContext);
  if (!s) throw new Error("useSettings outside SettingsProvider");
  return s;
}
