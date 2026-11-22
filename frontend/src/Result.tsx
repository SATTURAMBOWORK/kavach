import { useEffect, useState } from "react";
import { errorKey, type AnalyzeResponse, type Check, type Label, type Step } from "./api";
import { checkName, scamTypeName, type StringKey } from "./i18n";
import { useSettings } from "./settings";
import { Button, ErrorNote, Icon, LinkButton } from "./ui";

export type Analysis = {
  status: "working" | "done" | "error";
  hasFile: boolean;
  steps: Step[];
  checks: Check[];
  response: AnalyzeResponse | null; // set as soon as the verdict is decided
  explanation: string; // grows while streaming
  error: unknown;
};

const STAMP: Record<Label, { key: StringKey; color: string }> = {
  scam: { key: "stampScam", color: "text-scam" },
  suspicious: { key: "stampSuspicious", color: "text-warn" },
  likely_safe: { key: "stampSafe", color: "text-safe" },
  unsure: { key: "stampUnsure", color: "text-unsure" },
};

export function Result({
  analysis,
  onRetry,
  onHelp,
  onHome,
}: {
  analysis: Analysis;
  onRetry: () => void;
  onHelp: () => void;
  onHome: () => void;
}) {
  const { t } = useSettings();
  const { response, status } = analysis;

  if (status === "error") {
    return (
      <div className="flex flex-col gap-4">
        <h1 className="text-2xl font-extrabold">{t("errorTitle")}</h1>
        <ErrorNote>{errorText(analysis.error, t)}</ErrorNote>
        <Button onClick={onRetry}>{t("tryAgain")}</Button>
        <Button variant="quiet" onClick={onHome} className="self-start">
          {t("backHome")}
        </Button>
      </div>
    );
  }
  if (!response) return <Progress analysis={analysis} />;

  const { verdict } = response;
  const streaming = status === "working";
  const explanation = (
    <p aria-live="polite" className={`text-lg ${streaming ? "typing" : ""}`}>
      {analysis.explanation}
    </p>
  );

  if (response.intent === "recovery") {
    return (
      <div className="flex flex-col gap-6">
        <h1 className="text-[1.75rem] leading-tight font-extrabold text-scam">
          {t("recoveryIntentTitle")}
        </h1>
        {explanation}
        <StepsList title={t("whatToDo")} steps={verdict.what_to_do} />
        <LinkButton href="tel:1930" variant="urgent">
          <Icon name="phone" />
          {t("call1930")}
        </LinkButton>
        <Button onClick={onHelp}>{t("startRecovery")}</Button>
        <Button variant="quiet" onClick={onHome} className="self-start">
          {t("checkAnother")}
        </Button>
      </div>
    );
  }

  const stamp = STAMP[verdict.label];
  const warn = verdict.label !== "likely_safe";
  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col items-start gap-3">
        <h1 className={`stamp text-[2.6rem] ${stamp.color}`}>{t(stamp.key)}</h1>
        <p className="text-muted">
          {t("sureness", { pct: Math.round(verdict.confidence * 100) })}
          {verdict.scam_type && warn && (
            <>
              <br />
              {t("scamType", { type: scamTypeName(verdict.scam_type, verdict.language) })}
            </>
          )}
        </p>
      </div>

      {response.investigation && (
        <p className="flex items-start gap-2 rounded-lg border-2 border-line bg-mist p-3">
          <Icon name="search" className="mt-0.5 size-5 shrink-0" />
          <span>
            <span className="font-bold">{t("lookedCloser")}</span> {response.investigation.reason}{" "}
            <span className="text-muted">
              ({response.investigation.checks.map((c) => checkName(c, verdict.language)).join(", ")})
            </span>
          </span>
        </p>
      )}

      {explanation}

      <StepsList title={t("whatToDo")} steps={verdict.what_to_do} />

      {verdict.red_flags.length > 0 && (
        <section className="flex flex-col gap-2">
          <h2 className="text-xl font-extrabold">{t("whyTitle")}</h2>
          {verdict.red_flags.map((f, i) => (
            <details key={i} className="group rounded-lg border-2 border-line">
              <summary className="flex min-h-12 items-start gap-2 p-3 font-bold">
                <Icon name="chevron" className="mt-1 size-5 shrink-0 transition-transform group-open:rotate-90" />
                <span>{f.flag}</span>
              </summary>
              <div className="flex flex-col gap-2 border-t border-line p-3 pl-10 text-muted">
                <p>{f.evidence}</p>
                {f.source?.startsWith("http") ? (
                  <a href={f.source} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 font-bold text-ink underline">
                    {t("officialSource")}
                    <Icon name="external" className="size-4" />
                  </a>
                ) : (
                  f.source && <p className="text-sm">{checkName(f.source, verdict.language)}</p>
                )}
              </div>
            </details>
          ))}
        </section>
      )}

      {response.checks.length > 0 && (
        <details className="group">
          <summary className="flex min-h-12 items-center gap-2 font-bold text-ink">
            <Icon name="chevron" className="size-5 transition-transform group-open:rotate-90" />
            {t("checkedTitle", { n: response.checks.length })}
          </summary>
          <ul className="mt-2 flex flex-col gap-3 pl-7">
            {response.checks.map((c, i) => (
              <li key={i}>
                <span className="font-bold">{checkName(c.tool, verdict.language)}</span>
                {c.input !== "message" && <span className="block break-all">{c.input}</span>}
                <span className="block text-muted">{c.ok ? c.summary : t("checkFailed")}</span>
              </li>
            ))}
          </ul>
        </details>
      )}

      <div className="flex flex-col gap-3 border-t-2 border-mist pt-6">
        {warn && (
          <Button variant="danger" onClick={onHelp}>
            {t("alreadyPaid")}
          </Button>
        )}
        <Button variant="secondary" onClick={onHome}>
          {t("checkAnother")}
        </Button>
      </div>
    </div>
  );
}

export function errorText(e: unknown, t: (k: StringKey) => string): string {
  const key = errorKey(e);
  return key ? t(key) : (e as Error).message;
}

function StepsList({ title, steps }: { title: string; steps: string[] }) {
  return (
    <section>
      <h2 className="mb-2 text-xl font-extrabold">{title}</h2>
      <ol className="flex flex-col gap-2">
        {steps.map((s, i) => (
          <li key={i} className="flex gap-3">
            <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-ink font-bold text-white">
              {i + 1}
            </span>
            <span className="pt-0.5">{s}</span>
          </li>
        ))}
      </ol>
    </section>
  );
}

const PROGRESS: { step: Step; key: StringKey; doneAt: Step[] }[] = [
  { step: "reading", key: "stepReading", doneAt: ["checking", "checked", "advisories", "verdict"] },
  { step: "checking", key: "stepChecking", doneAt: ["checked", "advisories", "verdict"] },
  { step: "advisories", key: "stepAdvisories", doneAt: ["advisories", "verdict"] },
  { step: "verdict", key: "stepVerdict", doneAt: ["investigating"] },
  // Only shown when it happens: the first verdict wasn't confident, so Kavach looks closer.
  { step: "investigating", key: "stepInvestigating", doneAt: [] },
];

function Progress({ analysis }: { analysis: Analysis }) {
  const { t } = useSettings();
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setSlow(true), 15000);
    return () => clearTimeout(timer);
  }, []);

  const items = PROGRESS.filter(
    (p) =>
      (p.step !== "reading" || analysis.hasFile) &&
      (p.step !== "investigating" || analysis.steps.includes("investigating")),
  );
  const done = (p: (typeof items)[number]) => p.doneAt.some((s) => analysis.steps.includes(s));
  const active = items.find((p) => !done(p));

  return (
    <div className="flex flex-col gap-6" aria-busy="true">
      <h1 className="text-2xl font-extrabold text-ink">{t("checking")}</h1>
      <ol className="flex flex-col gap-4" aria-live="polite">
        {items.map((p) => {
          const isDone = done(p);
          const isActive = p === active;
          return (
            <li key={p.step} className={`flex items-center gap-3 text-lg ${isDone || isActive ? "" : "text-muted"}`}>
              <span
                className={`flex size-8 shrink-0 items-center justify-center rounded-full border-2 ${
                  isDone ? "border-safe bg-safe text-white" : isActive ? "border-ink" : "border-line"
                }`}
              >
                {isDone ? (
                  <Icon name="check" />
                ) : (
                  isActive && <span className="size-3 animate-pulse rounded-full bg-ink motion-reduce:animate-none" />
                )}
              </span>
              <span className={isActive ? "font-bold" : ""}>{t(p.key)}</span>
            </li>
          );
        })}
      </ol>
      {slow && <p className="text-muted">{t("stillWorking")}</p>}
    </div>
  );
}
