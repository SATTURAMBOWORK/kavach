import { useSettings } from "./settings";
import { Button, Icon } from "./ui";

/** The start screen: check something, or get help after losing money. Each opens its own screen. */
export function Home({
  onCheck,
  onRecover,
  resumeCaseId,
  onResume,
}: {
  onCheck: () => void;
  onRecover: () => void;
  resumeCaseId: string | null;
  onResume: () => void;
}) {
  const { t } = useSettings();
  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-[2rem] leading-tight font-extrabold text-ink">{t("homeTitle")}</h1>

      <section className="flex flex-col gap-3 rounded-lg border-2 border-ink p-4">
        <h2 className="flex items-center gap-2 text-xl font-extrabold text-ink">
          <Icon name="search" className="size-6 shrink-0" />
          {t("homeCheckTitle")}
        </h2>
        <p>{t("homeCheckText")}</p>
        <Button onClick={onCheck} className="text-xl">
          {t("homeCheckButton")}
        </Button>
      </section>

      <section className="flex flex-col gap-3 rounded-lg border-2 border-scam p-4">
        <h2 className="flex items-center gap-2 text-xl font-extrabold text-scam">
          <Icon name="shield" className="size-6 shrink-0" />
          {t("homeRecoverTitle")}
        </h2>
        <p>{t("homeRecoverText")}</p>
        <Button variant="urgent" onClick={onRecover} className="text-xl">
          {t("homeRecoverButton")}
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
