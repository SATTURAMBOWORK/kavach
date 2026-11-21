import { useRef, useState, type ChangeEvent } from "react";
import type { AnalyzeInput } from "./api";
import { useSettings } from "./settings";
import { Button, ErrorNote, Icon } from "./ui";

// Same limits as the API (MAX_IMAGE_BYTES / MAX_AUDIO_BYTES), checked here to fail fast.
const LIMIT_MB = { image: 10, audio: 15 };

type Attached = { kind: "image" | "audio"; file: File };

export function Home({
  initialText,
  onCheck,
  onHelp,
  resumeCaseId,
  onResume,
}: {
  initialText: string;
  onCheck: (input: AnalyzeInput) => void;
  onHelp: (text: string) => void;
  resumeCaseId: string | null;
  onResume: () => void;
}) {
  const { t, lang } = useSettings();
  const [text, setText] = useState(initialText);
  const [attached, setAttached] = useState<Attached | null>(null);
  const [error, setError] = useState<string | null>(null);
  const imageInput = useRef<HTMLInputElement>(null);
  const audioInput = useRef<HTMLInputElement>(null);

  const pick = (kind: Attached["kind"]) => (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = ""; // allow picking the same file again
    if (!file) return;
    if (file.size > LIMIT_MB[kind] * 1024 * 1024) {
      setError(t("fileTooBig", { mb: LIMIT_MB[kind] }));
      return;
    }
    setError(null);
    setAttached({ kind, file });
  };

  const canCheck = Boolean(attached || text.trim());

  return (
    <div className="flex flex-col gap-8">
      <form
        className="flex flex-col gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (!canCheck) return;
          onCheck({
            text,
            lang,
            image: attached?.kind === "image" ? attached.file : undefined,
            audio: attached?.kind === "audio" ? attached.file : undefined,
          });
        }}
      >
        <div>
          <h1 className="text-[2rem] leading-tight font-extrabold text-ink">{t("homeTitle")}</h1>
          <p className="mt-2 text-muted">{t("homeIntro")}</p>
        </div>

        {attached && (
          <div className="flex items-center gap-3 rounded-lg bg-mist p-3">
            <Icon name={attached.kind === "image" ? "camera" : "mic"} className="size-6 shrink-0 text-ink" />
            <span className="min-w-0 flex-1 truncate font-bold">{attached.file.name}</span>
            <button
              type="button"
              onClick={() => setAttached(null)}
              className="inline-flex min-h-11 items-center gap-1 rounded-md px-2 font-bold text-ink hover:bg-white"
            >
              <Icon name="x" />
              {t("removeFile")}
            </button>
          </div>
        )}

        <label className="flex flex-col gap-2">
          <span className="font-bold">{attached ? t("noteLabel") : t("inputLabel")}</span>
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder={t("inputPlaceholder")}
            rows={attached ? 2 : 5}
            maxLength={5000}
            className="w-full resize-y rounded-lg border-2 border-line bg-white p-3 text-lg focus:border-ink focus:outline-none"
          />
        </label>

        <div className="grid grid-cols-2 gap-3">
          <Button variant="secondary" className="flex-col gap-1 py-3" onClick={() => imageInput.current?.click()}>
            <Icon name="camera" />
            {t("addScreenshot")}
          </Button>
          <Button variant="secondary" className="flex-col gap-1 py-3" onClick={() => audioInput.current?.click()}>
            <Icon name="mic" />
            {t("addRecording")}
          </Button>
        </div>
        <input ref={imageInput} type="file" accept="image/*" hidden onChange={pick("image")} />
        <input ref={audioInput} type="file" accept="audio/*,.ogg,.opus,.m4a" hidden onChange={pick("audio")} />

        {error && <ErrorNote>{error}</ErrorNote>}

        <Button type="submit" disabled={!canCheck} className="text-xl">
          <Icon name="shield" />
          {t("check")}
        </Button>
      </form>

      <section className="flex flex-col gap-3 border-t-2 border-mist pt-6">
        <h2 className="text-xl font-extrabold text-scam">{t("needHelpTitle")}</h2>
        <Button variant="danger" onClick={() => onHelp(text)}>
          {t("needHelpButton")}
        </Button>
        {resumeCaseId && (
          <Button variant="quiet" onClick={onResume} className="self-start">
            {t("continueRecovery")}
          </Button>
        )}
      </section>

      <p className="text-sm text-muted">{t("disclaimer")}</p>
    </div>
  );
}
