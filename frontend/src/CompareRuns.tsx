import { X } from "lucide-react";
import { publisherOf } from "./graphModel";
import type { Report, Source } from "./types";

function key(url: string) {
  try {
    const parsed = new URL(url);
    return `${parsed.hostname.replace(/^www\./, "")}${parsed.pathname.replace(/\/$/, "")}`;
  } catch {
    return url;
  }
}

function day(value: string | undefined) {
  return value ? new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", year: "numeric" }).format(new Date(value)) : "";
}

function facts(report: Report) {
  const verified = report.edges.filter((edge) => edge.relation !== "unclear").length;
  return [
    ["Sources", report.sources.length],
    ["Evidence trails", report.brief.trail_count],
    ["Classified links", verified],
    ["Figure differences", report.differences?.length ?? 0],
  ] as const;
}

function SourceList({ title, items, empty }: { title: string; items: Source[]; empty: string }) {
  return (
    <section>
      <h4>{title} <em>{items.length}</em></h4>
      {items.length ? (
        <ul>{items.map((source) => (
          <li key={source.id}><b>{publisherOf(source.url)}</b> <span>{source.title}</span></li>
        ))}</ul>
      ) : <p className="quiet">{empty}</p>}
    </section>
  );
}

/** Two runs of the same claim side by side: what each found and how their conclusions differ. */
export function CompareRuns({ current, other, onClose }: { current: Report; other: Report; onClose: () => void }) {
  const otherKeys = new Set(other.sources.map((source) => key(source.url)));
  const currentKeys = new Set(current.sources.map((source) => key(source.url)));
  const shared = current.sources.filter((source) => otherKeys.has(key(source.url)));
  const onlyCurrent = current.sources.filter((source) => !otherKeys.has(key(source.url)));
  const onlyOther = other.sources.filter((source) => !currentKeys.has(key(source.url)));
  const currentDate = day(current.trace[0]?.timestamp);
  const otherDate = day(other.trace[0]?.timestamp);
  return (
    <section className="compare-runs" aria-label="Compare two runs of this claim">
      <header>
        <div>
          <h3>Compared with the run from {otherDate || "earlier"}</h3>
          <p>Search results change over time, so two runs of one claim can find different sources and reach different conclusions.</p>
        </div>
        <button type="button" className="inspector-close" onClick={onClose} aria-label="Close comparison"><X size={16} /></button>
      </header>
      <div className="compare-grid">
        {[["This run", currentDate, current], ["Earlier run", otherDate, other]].map(([label, date, report]) => {
          const value = report as Report;
          return (
            <article key={label as string}>
              <p className="compare-label">{label as string}{date ? ` · ${date as string}` : ""}</p>
              <h4>{value.brief.headline}</h4>
              <dl>{facts(value).map(([name, count]) => <div key={name}><dt>{name}</dt><dd>{count}</dd></div>)}</dl>
            </article>
          );
        })}
      </div>
      <div className="compare-lists">
        <SourceList title="Found by both runs" items={shared} empty="The runs found no source in common." />
        <SourceList title="Only in this run" items={onlyCurrent} empty="Nothing new in this run." />
        <SourceList title="Only in the earlier run" items={onlyOther} empty="Nothing that this run missed." />
      </div>
    </section>
  );
}
