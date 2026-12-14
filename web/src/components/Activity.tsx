import { useI18n } from "../i18n";

interface Props {
  days: Record<string, number>;
  selected: string;
  onSelect: (day: string) => void;
}

const isoDay = (d: Date) =>
  [d.getFullYear(), String(d.getMonth() + 1).padStart(2, "0"), String(d.getDate()).padStart(2, "0")].join("-");

export function Activity({ days, selected, onSelect }: Props) {
  const { t, lang } = useI18n();
  const today = new Date();
  const length = 32 * 7 + (today.getDay() + 6) % 7 + 1;
  const month = new Intl.DateTimeFormat(lang === "zh" ? "zh-CN" : "en", { month: "short" });
  return (
    <div className="activity" role="group" aria-label={t("activity")}>
      {Array.from({ length }, (_, i) => {
        const d = new Date(today);
        d.setDate(d.getDate() - length + i + 1);
        const key = isoDay(d);
        const n = days[key] ?? 0;
        const label = key + " · " + t("status.memories", { n });
        return (
          <button key={key} title={label} aria-label={label} aria-pressed={selected === key}
            disabled={!n} data-level={n >= 10 ? 4 : n >= 5 ? 3 : n >= 2 ? 2 : n}
            onClick={() => onSelect(key === selected ? "" : key)}>
            {i % 7 === 0 && d.getDate() <= 7 && i < 31 * 7 && <span>{month.format(d)}</span>}
          </button>
        );
      })}
    </div>
  );
}
