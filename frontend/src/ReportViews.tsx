import { ArrowUpRight, CircleAlert, CircleCheck, CircleDot, Info, Link2, Quote, TriangleAlert } from "lucide-react";
import { useState } from "react";
import type { ReactNode } from "react";
import { GLink, GNode, describeLink, distinctName, figureChange, hostOf, linkMeta, publisherOf, readable, trailColors } from "./graphModel";
import type {
  BriefPoint, ClaimPosition, ClaimReview, ClaimReviewAbout, DiscardedSource, Report, Review, ReviewVerdict,
} from "./types";

const toneIcon: Record<BriefPoint["tone"], ReactNode> = {
  alert: <CircleAlert size={16} />, warn: <TriangleAlert size={16} />, good: <CircleCheck size={16} />,
  info: <Info size={16} />, muted: <CircleDot size={16} />,
};

export function dateNote(basis: string | null | undefined) {
  return ({
    metadata: " (from the page's publish-date tag)", url: " (read from the URL)", text: " (read from the byline)",
    provider: " (from the search index)", supplied: "",
  } as Record<string, string>)[basis || ""] ?? "";
}

const leftOutGroups: Array<[NonNullable<DiscardedSource["category"]> | "other", string]> = [
  ["earlier_occasion", "About an earlier occasion"],
  ["different_story", "Another story on the same topic"],
  ["off_topic", "Not about the claim"],
  ["not_an_article", "Profile, stats or listing pages"],
  ["unreadable", "Could not be read (blocked or needs a browser)"],
  ["other", "Other results"],
];

/** Results that were read but kept off the map, grouped by why, each with its reason. */
export type ClaimReviewHandler = (url: string, about: ClaimReviewAbout, position: ClaimPosition | null) => Promise<void>;

export const positionText: Record<ClaimPosition, string> = {
  supports: "Reports the claim", disputes: "Disputes the claim", neutral: "Mentions the claim without confirming it",
};

const claimChoices: Array<[string, ClaimReviewAbout, ClaimPosition | null]> = [
  ["Reports the claim", "yes", "supports"], ["Disputes it", "yes", "disputes"], ["Only mentions it", "yes", "neutral"],
  ["Not about the claim", "no", null], ["Not sure", "unsure", null],
];

function claimReviewLabel(review: ClaimReview) {
  return claimChoices.find(([, about, position]) => about === review.about && position === (review.position ?? null))?.[0]
    ?? review.about;
}

/** Ask a reader what a page really does with the claim; answers are kept apart from the report. */
export function ClaimReviewBox({ url, reviews, onReview, compact = false }: {
  url: string; reviews: ClaimReview[]; onReview: ClaimReviewHandler; compact?: boolean;
}) {
  const [state, setState] = useState<"closed" | "open" | "saving" | "saved">(compact ? "closed" : "open");
  const mine = reviews.filter((item) => item.url === url);
  const last = mine[mine.length - 1];

  async function send(about: ClaimReviewAbout, position: ClaimPosition | null) {
    setState("saving");
    try {
      await onReview(url, about, position);
      setState(compact ? "closed" : "saved");
    } catch {
      setState("open");
    }
  }

  if (state === "closed") {
    return (
      <button type="button" className="link-button" onClick={() => setState("open")}>
        {last ? `You marked it: ${claimReviewLabel(last).toLowerCase()}. Change` : "Should it have been kept?"}
      </button>
    );
  }
  return (
    <section className={`review-box claim-review${compact ? " compact" : ""}`}>
      {!compact && <h4>Is the claim check right?</h4>}
      {!compact && last && <p className="review-count">You marked it: {claimReviewLabel(last).toLowerCase()}.</p>}
      <div className="review-actions">
        {claimChoices.map(([text, about, position]) => (
          <button key={text} type="button" disabled={state === "saving"}
            className={last && last.about === about && (last.position ?? null) === position ? "chosen" : undefined}
            onClick={() => void send(about, position)}>{text}</button>
        ))}
        {state === "saved" && <span className="saved">Saved, thank you.</span>}
      </div>
      {!compact && <p className="review-help">Corrections never change the report. They are kept to measure how often the claim check is right.</p>}
    </section>
  );
}

export function LeftOutList({ discarded, reviews, onReview }: {
  discarded: DiscardedSource[]; reviews?: ClaimReview[]; onReview?: ClaimReviewHandler;
}) {
  return (
    <div className="left-out">
      {leftOutGroups.map(([key, title]) => {
        const items = discarded.filter((item) => (item.category || "other") === key);
        if (!items.length) return null;
        return (
          <section key={key}>
            <h4>{title} <em>{items.length}</em></h4>
            <ul>
              {items.map((item) => (
                <li key={item.url}>
                  <a href={item.url} target="_blank" rel="noreferrer">{readable(item.title) || hostOf(item.url)}</a>
                  <small>{hostOf(item.url)}</small>
                  <p>{item.reason}</p>
                  {onReview && <ClaimReviewBox url={item.url} reviews={reviews || []} onReview={onReview} compact />}
                </li>
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}

export function formatDay(value: string | null | undefined) {
  if (!value) return "No date stated";
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(new Date(value));
}

/** Articles on the left, the trails they reduce to on the right. */
export function Convergence({ report }: { report: Report }) {
  const sources = report.sources.filter((source) => source.claim_stance !== "related" && source.claim_stance !== "unrelated");
  const onIds = new Set(sources.map((source) => source.id));
  const kept = report.trails.map((trail) => ({ ...trail, source_ids: trail.source_ids.filter((id) => onIds.has(id)) }))
    .filter((trail) => trail.source_ids.length);
  const trails = kept.length ? kept : sources.map((source, index) => ({
    id: `t${index}`, name: publisherOf(source.url), source_ids: [source.id], upstream_ids: [], anchor_id: source.id, connection_count: 0,
  }));
  const row = sources.length > 9 ? 20 : 26;
  const height = Math.max(sources.length * row, trails.length * 44) + 12;
  const trailOf = new Map(trails.flatMap((trail, index) => trail.source_ids.map((id) => [id, index] as const)));
  const ordered = [...sources].sort((a, b) => (trailOf.get(a.id) ?? 0) - (trailOf.get(b.id) ?? 0));
  const leftY = (index: number) => 6 + index * row + row / 2;
  const trailGap = height / trails.length;
  const rightY = (index: number) => trailGap * index + trailGap / 2;
  return (
    <svg className="convergence" viewBox={`0 0 380 ${height}`} role="img"
      aria-label={`${sources.length} articles converge into ${trails.length} evidence trails`}>
      {ordered.map((source, index) => {
        const t = trailOf.get(source.id) ?? 0;
        const y1 = leftY(index), y2 = rightY(t);
        return <path key={source.id} className="conv-path" style={{ animationDelay: `${index * 70}ms` }}
          d={`M 150 ${y1} C 230 ${y1}, 250 ${y2}, 312 ${y2}`} stroke={trailColors[t % trailColors.length]} />;
      })}
      {ordered.map((source, index) => (
        <g key={source.id}>
          <text className="conv-source" x="142" y={leftY(index) + 4} textAnchor="end">{publisherOf(source.url).slice(0, 22)}</text>
          <circle cx="150" cy={leftY(index)} r="3" fill={trailColors[(trailOf.get(source.id) ?? 0) % trailColors.length]} />
        </g>
      ))}
      {trails.map((trail, index) => {
        const r = 7 + Math.min(12, trail.source_ids.length * 2.4);
        return (
          <g key={trail.id}>
            <circle cx="322" cy={rightY(index)} r={r} fill={trailColors[index % trailColors.length]} />
            <text className="conv-count" x="322" y={rightY(index) + 4} textAnchor="middle">{trail.source_ids.length}</text>
          </g>
        );
      })}
    </svg>
  );
}

export function BriefPanel({ report, activePoint, onPoint }: {
  report: Report; activePoint: number | null; onPoint: (index: number | null) => void;
}) {
  const brief = report.brief;
  const notFound = brief.claim_found === false;
  const collapsed = !notFound && brief.article_count > 1 && brief.trail_count < brief.article_count;
  return (
    <section className={`brief ${notFound ? "not-found" : ""}`} aria-labelledby="brief-heading">
      <div className="brief-text">
        <p className="brief-kicker">{notFound ? "Claim not found in the coverage" : "What the evidence shows"}</p>
        <h2 id="brief-heading" className={collapsed ? "collapsed" : ""}>
          {collapsed ? (
            <>
              <span className="big-num">{brief.article_count}</span> articles trace back to{" "}
              <span className="big-num trail">{brief.trail_count}</span> evidence trail{brief.trail_count === 1 ? "" : "s"}
            </>
          ) : brief.headline}
        </h2>
        <p className="brief-lede">{brief.lede}</p>
        {brief.points.length > 0 && (
          <ul className="brief-points">
            {brief.points.map((point, index) => (
              <li key={index} className={`tone-${point.tone} ${activePoint === index ? "active" : ""}`}>
                <button type="button" disabled={!point.source_ids.length}
                  onClick={() => onPoint(activePoint === index ? null : index)}
                  aria-pressed={activePoint === index}
                  title={point.source_ids.length ? "Highlight these sources on the map" : undefined}>
                  <span className="tone-icon" aria-hidden="true">{toneIcon[point.tone]}</span>
                  <span>{point.text}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      {!notFound && brief.article_count > 1 && (
        <figure className="brief-figure">
          <Convergence report={report} />
          <figcaption>Each line is one article, ending at the trail it belongs to.</figcaption>
        </figure>
      )}
    </section>
  );
}

export function Timeline({ report, nodes, links, onSelectNode }: {
  report: Report; nodes: GNode[]; links: GLink[]; onSelectNode: (id: string) => void;
}) {
  const dated = nodes.filter((node) => node.kind === "source" && node.date);
  const undated = nodes.filter((node) => node.kind === "source" && !node.date);
  if (!dated.length) {
    return <div className="timeline-empty"><b>No source states a publication date.</b><span>Order of reporting cannot be shown. Dates are read only from provider metadata, the article URL, or a labelled byline.</span></div>;
  }
  const times = dated.map((node) => new Date(node.date!).getTime());
  const min = Math.min(...times), max = Math.max(...times);
  const span = Math.max(max - min, 86400000);
  const W = 920, left = 90, right = 90, axisY = 210;
  const x = (time: number) => left + ((time - min) / span) * (W - left - right);
  const sorted = [...dated].sort((a, b) => new Date(a.date!).getTime() - new Date(b.date!).getTime());
  const pos = new Map<string, { x: number; lane: number }>();
  const lastInLane: number[] = [];
  sorted.forEach((node) => {
    const px = x(new Date(node.date!).getTime());
    let lane = lastInLane.findIndex((value) => px - value > 150);
    if (lane < 0) { lane = lastInLane.length; }
    lastInLane[lane] = px;
    pos.set(node.id, { x: px, lane });
  });
  const lanes = Math.max(1, lastInLane.length);
  const H = axisY + 30 + lanes * 46;
  const ticks = 5;
  return (
    <div className="timeline">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Publication timeline">
        {links.filter((link) => link.style !== "unclear" && pos.has(link.from) && pos.has(link.to)).map((link) => {
          const a = pos.get(link.from)!, b = pos.get(link.to)!;
          const lift = Math.min(170, 40 + Math.abs(b.x - a.x) / 3);
          const meta = linkMeta[link.style];
          return <path key={link.id} d={`M ${a.x} ${axisY} C ${a.x} ${axisY - lift}, ${b.x} ${axisY - lift}, ${b.x} ${axisY}`}
            fill="none" stroke={meta.color} strokeWidth={Math.min(meta.width, 2.6)} strokeDasharray={meta.dash} opacity="0.9" />;
        })}
        <line className="axis" x1={left - 20} x2={W - right + 20} y1={axisY} y2={axisY} />
        {Array.from({ length: ticks }, (_, i) => min + (span * i) / (ticks - 1)).map((time) => (
          <text key={time} className="tick" x={x(time)} y={H - 6} textAnchor="middle">
            {new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", year: span > 2.6e10 ? "numeric" : undefined }).format(new Date(time))}
          </text>
        ))}
        {sorted.map((node) => {
          const p = pos.get(node.id)!;
          const color = node.trailIndex >= 0 ? trailColors[node.trailIndex % trailColors.length] : "#6E7E99";
          const labelY = axisY + 28 + p.lane * 46;
          return (
            <g key={node.id} className="t-node" role="button" tabIndex={0} onClick={() => onSelectNode(node.id)}
              onKeyDown={(event) => { if (event.key === "Enter") onSelectNode(node.id); }}>
              <line x1={p.x} x2={p.x} y1={axisY} y2={labelY - 12} className="t-stem" />
              <circle cx={p.x} cy={axisY} r="7" fill={color} />
              <text className="t-pub" x={p.x} y={labelY} textAnchor="middle">{node.publisher.slice(0, 22)}</text>
              <text className="t-date" x={p.x} y={labelY + 15} textAnchor="middle">{formatDay(node.date)}</text>
            </g>
          );
        })}
      </svg>
      {undated.length > 0 && (
        <div className="undated">
          <span>No date stated</span>
          {undated.map((node) => (
            <button key={node.id} type="button" onClick={() => onSelectNode(node.id)}
              title={node.archivedBy ? `First archived ${formatDay(node.archivedBy)}; the page may have changed since` : undefined}>
              {node.publisher}{node.archivedBy ? ` · first archived ${formatDay(node.archivedBy)}` : ""}
            </button>
          ))}
        </div>
      )}
      {report.earliest_available && <p className="timeline-note">Earliest dated means earliest within what was retrieved, not the first report anywhere.</p>}
    </div>
  );
}

function Quotes({ report, quotes }: { report: Report; quotes: { source_id: string; quote: string }[] }) {
  if (!quotes.length) return <p className="no-quote">No quotation attached.</p>;
  return (
    <div className="quotes">
      {quotes.map((item, index) => (
        <blockquote key={index}>
          <Quote size={13} aria-hidden="true" />
          <mark>{(() => { const text = readable(item.quote); return text.length > 420 ? `${text.slice(0, 420)}…` : text; })()}</mark>
          <cite>{distinctName(report, item.source_id)}</cite>
        </blockquote>
      ))}
    </div>
  );
}

type ReviewHandler = (link: GLink, verdict: ReviewVerdict, label?: string | null, note?: string) => Promise<void>;

const reviewChoices: [string, string][] = [
  ["dependent", "One reuses the other"], ["independent", "Independent accounts"], ["update", "One updates the other"],
  ["contradiction", "They contradict"], ["unclear", "Cannot tell"], ["no_link", "No link at all"],
];

/** Ask a reader to confirm or correct one link; answers are stored apart from the report. */
function ReviewBox({ link, reviews, onReview }: { link: GLink; reviews: Review[]; onReview: ReviewHandler }) {
  const [mode, setMode] = useState<"idle" | "wrong" | "saving" | "saved">("idle");
  const [label, setLabel] = useState("unclear");
  const [note, setNote] = useState("");
  const mine = reviews.filter((item) => (item.source === link.from && item.target === link.to)
    || (item.source === link.to && item.target === link.from));
  const count = (verdict: ReviewVerdict) => mine.filter((item) => item.verdict === verdict).length;

  async function send(verdict: ReviewVerdict, withLabel: boolean) {
    setMode("saving");
    try {
      await onReview(link, verdict, withLabel ? label : null, note.trim() || undefined);
      setNote("");
      setMode("saved");
    } catch {
      setMode("idle");
    }
  }

  return (
    <section className="review-box">
      <h4>Is this link right?</h4>
      {mine.length > 0 && (
        <p className="review-count">{mine.length} review{mine.length === 1 ? "" : "s"}: {count("correct")} right, {count("incorrect")} wrong, {count("unsure")} unsure</p>
      )}
      {mode === "wrong" ? (
        <div className="review-form">
          <label>What is it instead?
            <select value={label} onChange={(event) => setLabel(event.target.value)}>
              {reviewChoices.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
            </select>
          </label>
          <label>Note <span>optional</span>
            <input value={note} onChange={(event) => setNote(event.target.value)} maxLength={500} placeholder="What the articles really show" />
          </label>
          <div className="review-actions">
            <button type="button" onClick={() => void send("incorrect", true)}>Save review</button>
            <button type="button" className="plain" onClick={() => setMode("idle")}>Cancel</button>
          </div>
        </div>
      ) : (
        <div className="review-actions">
          <button type="button" disabled={mode === "saving"} onClick={() => void send("correct", false)}>Looks right</button>
          <button type="button" disabled={mode === "saving"} onClick={() => setMode("wrong")}>Looks wrong</button>
          <button type="button" disabled={mode === "saving"} onClick={() => void send("unsure", false)}>Not sure</button>
          {mode === "saved" && <span className="saved">Saved, thank you.</span>}
        </div>
      )}
      <p className="review-help">Reviews never change the report. They are kept as labels for measuring accuracy.</p>
    </section>
  );
}

export function LinkDetail({ report, link, reviews, onReview }: {
  report: Report; link: GLink; reviews?: Review[]; onReview?: ReviewHandler;
}) {
  const meta = linkMeta[link.style];
  return (
    <article className="detail">
      <span className="style-pill" style={{ borderColor: meta.color, color: meta.color }}>{meta.label}{link.verified ? " · verified" : ""}</span>
      <h3>{distinctName(report, link.from)} <span className="arrow">{link.directed ? "→" : "↔"}</span> {distinctName(report, link.to)}</h3>
      {link.connections.map((connection, index) => (
        <section key={`c${index}`} className="reason">
          <h4 style={{ color: linkMeta[connection.kind].color }}>{linkMeta[connection.kind].label}</h4>
          <p>{connection.detail}</p>
          <Quotes report={report} quotes={connection.evidence} />
        </section>
      ))}
      {link.differences.map((difference, index) => (
        <section key={`d${index}`} className="reason">
          <h4 style={{ color: linkMeta.differs.color }}>Figures differ: {figureChange(difference)}</h4>
          <p>Both sources state the claim, but with different figures. A changed figure can be an update, a correction or an error; this check does not decide which.</p>
          <Quotes report={report} quotes={difference.evidence} />
        </section>
      ))}
      {link.edges.map((edge, index) => (
        <section key={`e${index}`} className="reason">
          <h4 style={{ color: linkMeta[edge.relation].color }}>{edge.relation === "unclear" ? "Comparison unresolved" : `Classified: ${linkMeta[edge.relation].label.toLowerCase()}`}</h4>
          <p>{edge.rationale}</p>
          {edge.evidence.length > 0 && <Quotes report={report} quotes={edge.evidence} />}
        </section>
      ))}
      {onReview && <ReviewBox key={link.id} link={link} reviews={reviews || []} onReview={onReview} />}
    </article>
  );
}

export function NodeDetail({ report, node, links, onSelectLink, claimReviews, onClaimReview }: {
  report: Report; node: GNode; links: GLink[]; onSelectLink: (id: string) => void;
  claimReviews?: ClaimReview[]; onClaimReview?: ClaimReviewHandler;
}) {
  const source = report.sources.find((item) => item.id === node.id);
  const statement = report.statements?.find((item) => item.source_id === node.id);
  const related = links.filter((link) => (link.from === node.id || link.to === node.id) && link.style !== "unclear");
  return (
    <article className="detail">
      <span className="style-pill neutral">{node.kind === "upstream" ? `${node.title} · not retrieved` : source?.source_kind || "source"}{report.earliest_available === node.id ? " · earliest dated" : ""}</span>
      <h3>{node.kind === "upstream" ? node.publisher : node.title}</h3>
      {source?.claim_stance && (
        <div className={`stance stance-${source.claim_stance}${source.claim_position ? ` position-${source.claim_position}` : ""}`}>
          <b>{source.claim_stance === "addresses" ? (source.claim_position ? positionText[source.claim_position] : "Addresses the claim")
            : source.claim_stance === "related" ? "Same topic, different story" : "Unrelated to the claim"}</b>
          <span>{source.stance_basis === "model" ? "Judged by reading the article" : "Judged by word overlap"}</span>
          {source.claim_quote && <blockquote><mark>{readable(source.claim_quote)}</mark></blockquote>}
        </div>
      )}
      {statement && statement.quote !== source?.claim_quote && (
        <div className="node-statement">
          <h4 className="sub">{statement.states_claim ? "How it states the claim" : "Closest sentence to the claim"}</h4>
          <blockquote><mark>{readable(statement.quote)}</mark></blockquote>
          {statement.differs_from_claim.length > 0 && <p className="changed-note">Gives {statement.differs_from_claim.join("; ")}.</p>}
        </div>
      )}
      {source && (
        <dl className="facts">
          <div><dt>Publisher</dt><dd>{node.publisher}</dd></div>
          <div><dt>Published</dt><dd>{!source.published_at && source.archived_by
            ? `No date stated. First archived ${formatDay(source.archived_by)}; the page may have changed since.`
            : `${formatDay(source.published_at)}${dateNote(source.date_basis)}`}</dd></div>
          <div><dt>Claim match</dt><dd>{Math.round(source.relevance_score * 100)}%</dd></div>
          <div><dt>Author</dt><dd>{source.author || "Not stated"}</dd></div>
        </dl>
      )}
      <h4 className="sub">{related.length ? "Connections" : "No observed connections"}</h4>
      <ul className="conn-list">
        {related.map((link) => {
          const other = link.from === node.id ? link.to : link.from;
          const meta = linkMeta[link.style];
          return (
            <li key={link.id}><button type="button" onClick={() => onSelectLink(link.id)}>
              <i style={{ background: meta.color }} />
              <span>{describeLink(link, node.id, distinctName(report, other))}</span>
              <small>{meta.label}{link.verified ? " ✓" : ""}</small>
            </button></li>
          );
        })}
      </ul>
      {node.url && <a className="out-link" href={node.url} target="_blank" rel="noreferrer">{node.kind === "upstream" ? <Link2 size={15} /> : null}Open {node.kind === "upstream" ? "cited page" : "original article"} <ArrowUpRight size={15} /></a>}
      {source && onClaimReview && <ClaimReviewBox key={source.url} url={source.url} reviews={claimReviews || []} onReview={onClaimReview} />}
    </article>
  );
}

function linksBetweenClaims(report: Report) {
  const verified = report.edges.filter((edge) => edge.relation !== "unclear");
  const differences = report.differences || [];
  if (!verified.length && !differences.length) return [];
  return [
    "**Links between claims**",
    ...verified.map((edge) => `- ${distinctName(report, edge.source)} → ${distinctName(report, edge.target)}: ${linkMeta[edge.relation].label.toLowerCase()} (classified)`),
    ...differences.map((d) => `- ${distinctName(report, d.source)} → ${distinctName(report, d.target)}: figures differ, ${d.source_figures.join(", ")} vs ${d.target_figures.join(", ")}`),
    "",
  ];
}

export function summaryMarkdown(report: Report) {
  const lines = [
    `## ClaimGraph: ${report.claim}`,
    "",
    `**${report.brief.headline}.** ${report.brief.lede}`,
    "",
    ...report.brief.points.map((point) => `- ${point.text}`),
    "",
    ...linksBetweenClaims(report),
    "**Sources**",
    ...report.sources.map((source) => `- ${publisherOf(source.url)} (${formatDay(source.published_at)}): ${source.title} <${source.url}>`),
    "",
    "_Source lineage only; ClaimGraph does not judge whether the claim is true._",
  ];
  return lines.join("\n");
}
