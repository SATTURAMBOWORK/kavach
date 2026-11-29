import { useCallback, useEffect, useRef, useState } from "react";
import { analyzeStream, type AnalyzeInput } from "./api";
import { Check } from "./Check";
import { Home } from "./Home";
import { Recovery, type RecoverySeed } from "./Recovery";
import { Result, type Analysis } from "./Result";
import { SettingsProvider, store, useSettings } from "./settings";
import { Icon } from "./ui";

type ViewName = "home" | "check" | "result" | "recovery";

/** Screens are history entries, so the phone's back button goes back a screen. */
function useNavigation() {
  const [view, setView] = useState<ViewName>("home");
  useEffect(() => {
    history.replaceState({ view: "home" }, "");
    const onPop = (e: PopStateEvent) => setView((e.state?.view as ViewName) ?? "home");
    addEventListener("popstate", onPop);
    return () => removeEventListener("popstate", onPop);
  }, []);
  const go = useCallback((next: ViewName) => {
    if (next === "home") history.replaceState({ view: "home" }, "");
    else history.pushState({ view: next }, "");
    setView(next);
    scrollTo(0, 0);
  }, []);
  return { view, go };
}

function Shell() {
  const { t, lang, setLang, bigText, setBigText } = useSettings();
  const { view, go } = useNavigation();
  const [analysis, setAnalysis] = useState<Analysis | null>(null);
  const [lastInput, setLastInput] = useState<AnalyzeInput | null>(null);
  const [checkText, setCheckText] = useState(""); // kept when going back, cleared on "check another"
  const [seed, setSeed] = useState<RecoverySeed | null>(null);
  const [savedCase, setSavedCase] = useState(() => store.get("recoveryCase"));
  const running = useRef<AbortController | null>(null);

  const check = (input: AnalyzeInput) => {
    running.current?.abort();
    const controller = new AbortController();
    running.current = controller;
    setLastInput(input);
    setCheckText(input.text);
    const update = (fn: (a: Analysis) => Analysis) =>
      !controller.signal.aborted && setAnalysis((a) => (a ? fn(a) : a));
    setAnalysis({
      status: "working",
      hasFile: Boolean(input.image || input.audio),
      steps: [],
      checks: [],
      response: null,
      explanation: "",
      error: null,
    });
    go("result");
    analyzeStream(
      input,
      {
        onStep: (step) => update((a) => ({ ...a, steps: [...a.steps, step] })),
        onChecks: (checks) => update((a) => ({ ...a, checks })),
        onVerdict: (response) => update((a) => ({ ...a, response })),
        onExplanation: (piece) => update((a) => ({ ...a, explanation: a.explanation + piece })),
        onDone: (response) =>
          update((a) => ({ ...a, status: "done", response, explanation: response.explanation })),
      },
      controller.signal,
    ).catch((e: unknown) => update((a) => ({ ...a, status: "error", error: e })));
  };

  const startRecovery = (next: RecoverySeed) => {
    setSeed(next);
    go("recovery");
  };

  const fromResult = () =>
    startRecovery({
      caseId: analysis?.response?.case_id ?? null,
      description: "",
      message: lastInput?.text ?? "",
      resume: false,
    });

  const saveCase = (id: string | null) => {
    store.set("recoveryCase", id);
    setSavedCase(id);
  };

  return (
    <div className="min-h-dvh pb-24">
      <header className="border-b-2 border-mist">
        <div className="mx-auto flex max-w-xl items-center gap-3 px-4 py-3">
          <button
            type="button"
            onClick={() => go("home")}
            className="mr-auto flex items-center gap-2 text-ink"
            aria-label="Kavach"
          >
            <Icon name="shield" className="size-8 fill-ink" />
            <span className="text-2xl leading-none font-extrabold" lang="hi">
              कवच
            </span>
            <span className="tagline text-sm leading-tight text-muted">
              Kavach
              <br />
              {t("appTagline")}
            </span>
          </button>
          <button
            type="button"
            onClick={() => setBigText(!bigText)}
            className="min-h-11 min-w-11 shrink-0 rounded-md border-2 border-line px-2 font-extrabold text-ink"
            aria-label={bigText ? t("normalText") : t("bigText")}
            aria-pressed={bigText}
          >
            {bigText ? "A−" : "A+"}
          </button>
          <button
            type="button"
            onClick={() => setLang(lang === "en" ? "hi" : "en")}
            className="min-h-11 shrink-0 rounded-md border-2 border-ink px-3 font-bold text-ink"
            aria-label={t("langSwitchLabel")}
            lang={lang === "en" ? "hi" : "en"}
          >
            {t("langSwitch")}
          </button>
        </div>
      </header>

      <main className="mx-auto max-w-xl px-4 py-6">
        {(view === "home" || (view === "result" && !analysis) || (view === "recovery" && !seed)) && (
          <Home
            onCheck={() => go("check")}
            onRecover={() =>
              startRecovery({ caseId: null, description: "", message: "", resume: false })
            }
            resumeCaseId={savedCase}
            onResume={() =>
              savedCase &&
              startRecovery({ caseId: savedCase, description: "", message: "", resume: true })
            }
          />
        )}
        {view === "check" && (
          <Check initialText={checkText} onCheck={check} onHome={() => go("home")} />
        )}
        {view === "result" && analysis && (
          <Result
            analysis={analysis}
            onRetry={() => lastInput && check(lastInput)}
            onHelp={fromResult}
            onCheckAnother={() => {
              setCheckText("");
              go("check");
            }}
            onHome={() => {
              setCheckText("");
              go("home");
            }}
          />
        )}
        {view === "recovery" && seed && (
          <Recovery
            key={seed.caseId ?? "new"}
            seed={seed}
            onCaseChange={saveCase}
            onHome={() => go("home")}
          />
        )}
      </main>

      <a
        href="tel:1930"
        className="fixed inset-x-0 bottom-0 flex min-h-14 items-center justify-center gap-2 bg-ink px-4 font-bold text-white"
      >
        <Icon name="phone" />
        {t("emergencyBar")}
      </a>
    </div>
  );
}

export default function App() {
  return (
    <SettingsProvider>
      <Shell />
    </SettingsProvider>
  );
}
