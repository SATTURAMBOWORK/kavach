import { useEffect, useRef, useState } from "react";
import { ApiError, newCaseId, recovery, type RecoveryView } from "./api";
import { errorText } from "./Result";
import { useSettings } from "./settings";
import { Button, CopyButton, ErrorNote, Icon, LinkButton } from "./ui";

export type RecoverySeed = {
  caseId: string | null; // from /analyze, or null for a new case
  description: string;
  message: string; // the scam message, if known
  resume: boolean;
};

type Phase = "intro" | "loading" | "chat" | "review" | "done" | "gone";
type Turn = { from: "kavach" | "me"; text: string };

const GAP = /\[add:[^\]]*\]/g;

export function Recovery({
  seed,
  onCaseChange,
  onHome,
}: {
  seed: RecoverySeed;
  onCaseChange: (caseId: string | null) => void;
  onHome: () => void;
}) {
  const { t, lang } = useSettings();
  const [phase, setPhase] = useState<Phase>(seed.resume ? "loading" : "intro");
  const [view, setView] = useState<RecoveryView | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const caseId = useRef(seed.caseId ?? newCaseId());

  const show = (v: RecoveryView, next?: Phase) => {
    setView(v);
    if (v.question) setTurns((ts) => [...ts, { from: "kavach", text: v.question!.text }]);
    setPhase(next ?? (v.status === "collecting" ? "chat" : v.status === "review" ? "review" : "done"));
  };

  const run = async (action: () => Promise<RecoveryView>, next?: Phase) => {
    setBusy(true);
    setError(null);
    try {
      show(await action(), next);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        onCaseChange(null);
        setPhase("gone");
      } else {
        setError(errorText(e, t));
      }
    } finally {
      setBusy(false);
    }
  };

  const loaded = useRef(false); // StrictMode runs effects twice in development
  useEffect(() => {
    if (seed.resume && !loaded.current) {
      loaded.current = true;
      void run(() => recovery.get(caseId.current));
    }
  }, []);

  const start = (description: string, message: string) =>
    run(async () => {
      try {
        const v = await recovery.start(caseId.current, description, message, lang);
        onCaseChange(caseId.current);
        return v;
      } catch (e) {
        // Already started (e.g. a double tap, or the same case from /analyze): carry on with it.
        if (e instanceof ApiError && e.status === 409) return recovery.get(caseId.current);
        throw e;
      }
    });

  if (phase === "gone") {
    return (
      <div className="flex flex-col gap-4">
        <ErrorNote>{t("caseGone")}</ErrorNote>
        <Button onClick={onHome}>{t("backHome")}</Button>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-[1.75rem] leading-tight font-extrabold text-ink">
        {phase === "review" ? t("reviewTitle") : phase === "done" ? t("doneTitle") : t("recTitle")}
      </h1>

      {(phase === "intro" || phase === "chat" || phase === "loading") && (
        <DoNow steps={view?.immediate_steps ?? []} open={phase !== "chat" || turns.length <= 1} />
      )}

      {phase === "intro" && (
        <Intro seed={seed} busy={busy} onStart={start} />
      )}
      {phase === "chat" && view && (
        <Chat
          turns={turns}
          busy={busy}
          notice={view.notice}
          onAnswer={(text) => {
            setTurns((ts) => [...ts, { from: "me", text }]);
            void run(() => recovery.reply(caseId.current, { text }));
          }}
          onSkip={() => {
            setTurns((ts) => [...ts, { from: "me", text: `(${t("skip")})` }]);
            void run(() => recovery.reply(caseId.current, { skip: true }));
          }}
          onFinish={() => run(() => recovery.reply(caseId.current, { finish: true }))}
        />
      )}
      {phase === "review" && view?.drafts && (
        <Review
          view={view}
          busy={busy}
          onApprove={(complaint, letter) =>
            run(() => recovery.approve(caseId.current, complaint, letter), "done")
          }
        />
      )}
      {phase === "done" && view && (
        <Done
          caseId={caseId.current}
          onEdit={() => setPhase("review")}
          onDelete={async () => {
            if (!window.confirm(t("deleteConfirm"))) return;
            try {
              await recovery.remove(caseId.current);
            } catch (e) {
              if (!(e instanceof ApiError && e.status === 404)) {
                setError(t("offline"));
                return;
              }
            }
            onCaseChange(null);
            window.alert(t("deleted"));
            onHome();
          }}
        />
      )}
      {phase === "loading" && <p className="text-muted">…</p>}
      {error && <ErrorNote>{error}</ErrorNote>}
    </div>
  );
}

function DoNow({ steps, open }: { steps: string[]; open: boolean }) {
  const { t } = useSettings();
  return (
    <details open={open} className="group rounded-lg border-2 border-scam">
      <summary className="flex min-h-12 items-center gap-2 p-3 text-xl font-extrabold text-scam">
        <Icon name="chevron" className="size-5 transition-transform group-open:rotate-90" />
        {t("recDoNow")}
      </summary>
      <div className="flex flex-col gap-4 px-3 pb-4">
        <LinkButton href="tel:1930" variant="urgent">
          <Icon name="phone" />
          {t("call1930")}
        </LinkButton>
        {steps.length > 0 && (
          <ol className="flex flex-col gap-3">
            {steps.map((s, i) => (
              <li key={i} className="flex gap-3">
                <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-scam font-bold text-white">
                  {i + 1}
                </span>
                <span className="pt-0.5">{s}</span>
              </li>
            ))}
          </ol>
        )}
      </div>
    </details>
  );
}

function Intro({
  seed,
  busy,
  onStart,
}: {
  seed: RecoverySeed;
  busy: boolean;
  onStart: (description: string, message: string) => void;
}) {
  const { t } = useSettings();
  const [description, setDescription] = useState(seed.description);
  const [message, setMessage] = useState(seed.message);
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (description.trim()) onStart(description, message);
      }}
    >
      <label className="flex flex-col gap-2">
        <span className="font-bold">{t("recDescribeLabel")}</span>
        <textarea
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          placeholder={t("recDescribePlaceholder")}
          rows={5}
          maxLength={5000}
          required
          className="w-full rounded-lg border-2 border-line p-3 text-lg focus:border-ink focus:outline-none"
        />
      </label>
      <label className="flex flex-col gap-2">
        <span className="font-bold">{t("recMessageLabel")}</span>
        <textarea
          value={message}
          onChange={(e) => setMessage(e.target.value)}
          rows={3}
          maxLength={5000}
          className="w-full rounded-lg border-2 border-line p-3 focus:border-ink focus:outline-none"
        />
      </label>
      <Button type="submit" disabled={busy || !description.trim()}>
        {busy ? t("recThinking") : t("recStart")}
      </Button>
    </form>
  );
}

function Chat({
  turns,
  busy,
  notice,
  onAnswer,
  onSkip,
  onFinish,
}: {
  turns: Turn[];
  busy: boolean;
  notice: string;
  onAnswer: (text: string) => void;
  onSkip: () => void;
  onFinish: () => void;
}) {
  const { t } = useSettings();
  const [answer, setAnswer] = useState("");
  const input = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (!busy) input.current?.focus();
  }, [busy, turns.length]);

  return (
    <div className="flex flex-col gap-4">
      <p className="text-muted">{notice}</p>
      <ol className="flex flex-col gap-3" aria-live="polite">
        {turns.map((turn, i) => (
          <li
            key={i}
            className={
              turn.from === "kavach"
                ? "max-w-[90%] self-start rounded-lg rounded-tl-none bg-mist p-3 font-bold"
                : "max-w-[90%] self-end rounded-lg rounded-tr-none bg-ink p-3 text-white"
            }
          >
            {turn.text}
          </li>
        ))}
        {busy && <li className="self-start text-muted">{t("recThinking")}</li>}
      </ol>
      <form
        className="flex flex-col gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (!answer.trim() || busy) return;
          onAnswer(answer.trim());
          setAnswer("");
        }}
      >
        <label className="flex flex-col gap-2">
          <span className="sr-only">{t("recAnswerLabel")}</span>
          <textarea
            ref={input}
            value={answer}
            onChange={(e) => setAnswer(e.target.value)}
            rows={2}
            maxLength={2000}
            placeholder={t("recAnswerLabel")}
            className="w-full rounded-lg border-2 border-line p-3 text-lg focus:border-ink focus:outline-none"
          />
        </label>
        <Button type="submit" disabled={busy || !answer.trim()}>
          {t("send")}
        </Button>
        <div className="grid grid-cols-2 gap-3">
          <Button variant="secondary" disabled={busy} onClick={onSkip}>
            {t("skip")}
          </Button>
          <Button variant="secondary" disabled={busy} onClick={onFinish}>
            {t("finish")}
          </Button>
        </div>
      </form>
    </div>
  );
}

function Review({
  view,
  busy,
  onApprove,
}: {
  view: RecoveryView;
  busy: boolean;
  onApprove: (complaint: string, letter: string | null) => void;
}) {
  const { t } = useSettings();
  const drafts = view.drafts!;
  const [complaint, setComplaint] = useState(drafts.complaint_text);
  const [letter, setLetter] = useState(drafts.bank_letter);
  const gaps = (complaint.match(GAP)?.length ?? 0) + (letter?.match(GAP)?.length ?? 0);
  const fields = Object.entries(drafts.complaint_fields);

  return (
    <div className="flex flex-col gap-8">
      <div className="flex flex-col gap-2">
        <p>{t("reviewIntro")}</p>
        <p className="text-muted">{t("draftsEnglish")}</p>
        <p className={`font-bold ${gaps ? "text-warn" : "text-safe"}`} aria-live="polite">
          {gaps ? t("gapsLeft", { n: gaps }) : t("noGaps")}
        </p>
      </div>

      <section>
        <h2 className="mb-3 text-xl font-extrabold">{t("timeline")}</h2>
        <ol className="flex flex-col border-l-4 border-ink pl-4" lang="en">
          {drafts.timeline.map((e, i) => (
            <li key={i} className="pb-4">
              <p className="font-bold">{e.when}</p>
              <p>{e.what}</p>
            </li>
          ))}
        </ol>
      </section>

      {fields.length > 0 && (
        <section>
          <h2 className="mb-3 text-xl font-extrabold">{t("keyDetails")}</h2>
          <dl className="flex flex-col divide-y divide-line border-y border-line" lang="en">
            {fields.map(([k, v]) => (
              <div key={k} className="flex items-center gap-3 py-2">
                <div className="min-w-0 flex-1">
                  <dt className="text-sm text-muted">{k}</dt>
                  <dd className="font-bold break-words">{v}</dd>
                </div>
                <CopyButton text={v} label={k} />
              </div>
            ))}
          </dl>
        </section>
      )}

      <Draft title={t("complaint")} value={complaint} onChange={setComplaint} />
      {letter !== null && <Draft title={t("bankLetter")} value={letter} onChange={setLetter} />}

      <div className="flex flex-col gap-3">
        <p className="text-muted">{t("neverSubmits")}</p>
        <Button disabled={busy} onClick={() => onApprove(complaint, letter)}>
          <Icon name="check" />
          {t("approve")}
        </Button>
      </div>
    </div>
  );
}

function Draft({
  title,
  value,
  onChange,
}: {
  title: string;
  value: string;
  onChange: (v: string) => void;
}) {
  return (
    <section className="flex flex-col gap-2">
      <div className="flex items-end justify-between gap-3">
        <h2 className="text-xl font-extrabold">{title}</h2>
        <CopyButton text={value} label={title} />
      </div>
      <textarea
        value={value}
        onChange={(e) => onChange(e.target.value)}
        rows={16}
        maxLength={20000}
        lang="en"
        aria-label={title}
        className="w-full rounded-lg border-2 border-line p-3 font-sans text-base focus:border-ink focus:outline-none"
      />
    </section>
  );
}

function Done({
  caseId,
  onEdit,
  onDelete,
}: {
  caseId: string;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const { t } = useSettings();
  return (
    <div className="flex flex-col gap-4">
      <p>{t("doneIntro")}</p>
      <LinkButton href={recovery.pdfUrl(caseId)} variant="primary" download="kavach-evidence-pack.pdf">
        <Icon name="download" />
        {t("downloadPdf")}
      </LinkButton>
      <LinkButton href="https://cybercrime.gov.in" target="_blank" rel="noopener noreferrer">
        <Icon name="external" />
        {t("openPortal")}
      </LinkButton>
      <LinkButton href="tel:1930" variant="danger">
        <Icon name="phone" />
        {t("call1930")}
      </LinkButton>
      <p className="text-muted">{t("neverSubmits")}</p>
      <div className="flex flex-wrap gap-x-6 border-t-2 border-mist pt-4">
        <Button variant="quiet" onClick={onEdit}>
          {t("editAgain")}
        </Button>
        <Button variant="quiet" onClick={onDelete} className="text-scam">
          {t("deleteCase")}
        </Button>
      </div>
    </div>
  );
}
