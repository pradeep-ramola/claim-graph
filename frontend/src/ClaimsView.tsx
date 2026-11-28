import { useLayoutEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import type { Selection } from "./EvidenceMap";
import { GLink, GNode, describeLink, distinctName, linkMeta, linkStyles, readable, trailColors } from "./graphModel";
import type { ClaimStatement, Report } from "./types";

interface Row { node: GNode; statement?: ClaimStatement }
interface Group { key: string; title: string; note: string; color: string; rows: Row[] }

const GUTTER = 118;       // width of the arc area left of the rows
const AXIS = GUTTER - 16; // x of the row dots
const DOT_OFFSET = 23;    // dot height inside a row

function dateValue(node: GNode) {
  return node.date ? new Date(node.date).getTime() : Number.MAX_SAFE_INTEGER;
}

function shortDay(value: string | null) {
  return value ? new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", year: "numeric" }).format(new Date(value)) : "";
}

function escapeRegExp(value: string) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** Bold every figure inside the quote; figures that changed get their own colour. */
function highlight(text: string, plain: string[], changed: string[]): ReactNode {
  const all = [...new Set([...changed, ...plain])].filter(Boolean).sort((a, b) => b.length - a.length);
  if (!all.length) return text;
  const parts = text.split(new RegExp(`(${all.map(escapeRegExp).join("|")})`, "g"));
  return parts.map((part, index) => (all.includes(part)
    ? <b key={index} className={`fig ${changed.includes(part) ? "changed" : ""}`}>{part}</b>
    : part));
}

export function ClaimsView({ report, nodes, links, selection, onSelect }: {
  report: Report; nodes: GNode[]; links: GLink[]; selection: Selection; onSelect: (selection: Selection) => void;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const rowRefs = useRef(new Map<string, HTMLElement>());
  const [positions, setPositions] = useState<Record<string, number>>({});
  const [height, setHeight] = useState(0);
  const [hovered, setHovered] = useState<string | null>(null);

  const byId = useMemo(() => new Map(nodes.map((node) => [node.id, node])), [nodes]);
  const statements = useMemo(() => new Map((report.statements || []).map((item) => [item.source_id, item])), [report]);
  const solid = useMemo(() => links.filter((link) => link.style !== "unclear"), [links]);

  const name = (id: string) => distinctName(report, id);

  const groups = useMemo(() => {
    const result: Group[] = [];
    const used = new Set<string>();
    const order = (ids: string[]) => ids.map((id) => byId.get(id)).filter((node): node is GNode => Boolean(node))
      .sort((a, b) => (a.kind === b.kind ? dateValue(a) - dateValue(b) : a.kind === "upstream" ? -1 : 1));
    report.trails.forEach((trail, index) => {
      if (trail.source_ids.length < 2 && !trail.upstream_ids.length) return;
      const members = order([...trail.upstream_ids, ...trail.source_ids]).filter((node) => !node.offClaim);
      if (!members.some((node) => node.kind === "source")) return;
      members.forEach((node) => used.add(node.id));
      const sources = members.filter((node) => node.kind === "source").length;
      result.push({
        key: trail.id, title: `Trail anchored by ${trail.name}`, color: trailColors[index % trailColors.length],
        note: `${sources} source${sources === 1 ? "" : "s"} that cite, credit or copy one another: one account, told ${sources === 1 ? "once" : `${sources} times`}.`,
        rows: members.map((node) => ({ node, statement: statements.get(node.id) })),
      });
    });
    const separate = order(nodes.filter((node) => node.kind === "source" && !node.offClaim && !used.has(node.id)).map((node) => node.id));
    if (separate.length) {
      result.push({
        key: "separate", title: "Separate accounts", color: "#6E7E99",
        note: "No shared origin was observed for these sources. Arcs show any classified relationship or figure difference.",
        rows: separate.map((node) => ({ node, statement: statements.get(node.id) })),
      });
    }
    const unplacedUpstreams = order(nodes.filter((node) => node.kind === "upstream" && !used.has(node.id)).map((node) => node.id));
    if (unplacedUpstreams.length) {
      result.push({ key: "upstream", title: "Credited or linked, not retrieved", color: "#6E7E99",
        note: "Outlets and documents the articles point to.", rows: unplacedUpstreams.map((node) => ({ node })) });
    }
    const off = order(nodes.filter((node) => node.offClaim).map((node) => node.id));
    if (off.length) {
      result.push({ key: "off", title: "Mention the topic, not the claim", color: "#6E7E99",
        note: "Shown for context. These are left out of the counts and figure comparisons.",
        rows: off.map((node) => ({ node, statement: statements.get(node.id) })) });
    }
    return result;
  }, [report, nodes, byId, statements]);

  const rowIds = useMemo(() => new Set(groups.flatMap((group) => group.rows.map((row) => row.node.id))), [groups]);
  const arcs = solid.filter((link) => rowIds.has(link.from) && rowIds.has(link.to));

  useLayoutEffect(() => {
    const container = containerRef.current;
    if (!container) return undefined;
    const measure = () => {
      const next: Record<string, number> = {};
      rowRefs.current.forEach((element, id) => {
        if (element.isConnected) next[id] = element.offsetTop + (element.classList.contains("upstream") ? 17 : DOT_OFFSET);
      });
      setPositions(next);
      setHeight(container.scrollHeight);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(container);
    return () => observer.disconnect();
  }, [groups]);

  const selectedLink = selection?.type === "link" ? arcs.find((link) => link.id === selection.id) : undefined;
  const focus = hovered ?? (selection?.type === "node" ? selection.id : null);
  const active = (link: GLink) => (selectedLink ? selectedLink.id === link.id : focus ? link.from === focus || link.to === focus : true);
  const litRows = new Set<string>();
  if (selectedLink) { litRows.add(selectedLink.from); litRows.add(selectedLink.to); }
  else if (focus) arcs.filter((link) => link.from === focus || link.to === focus).forEach((link) => { litRows.add(link.from); litRows.add(link.to); });

  function chip(link: GLink, self: string) {
    const other = name(link.from === self ? link.to : link.from);
    const extra = [...linkStyles(link)].filter((style) => style !== "unclear").length - 1;
    return `${describeLink(link, self, other)}${link.verified ? " ✓" : ""}${extra > 0 ? ` · +${extra}` : ""}`;
  }

  const total = report.statements?.length ?? 0;
  return (
    <section className="claims-view" aria-label="How each source states the claim">
      <header className="claims-intro">
        <div>
          <h3>How each article states the claim</h3>
          <p>Each card quotes the sentence where a source states the claim, copied exactly from its text. Arcs on the left join linked statements; colours match the map. Select an arc or a link to read the evidence.</p>
        </div>
        <div className="claims-reference">
          <span>Claim under investigation</span>
          <q>{report.claim}</q>
          <small>{total} of {report.sources.length} source{report.sources.length === 1 ? "" : "s"} state it in a sentence{report.differences?.length ? ` · ${report.differences.length} figure difference${report.differences.length === 1 ? "" : "s"}` : ""}</small>
        </div>
      </header>

      {report.statements === undefined && (
        <div className="notice" role="status">
          <p><b>This API version does not return claim statements yet.</b> Restart the ClaimGraph API so it runs the current code; saved reports are then re-analysed when opened. Links between sources are still shown below.</p>
        </div>
      )}
      <div className="claims-board" ref={containerRef}>
        <svg className="claims-arcs" width={GUTTER} height={height} aria-hidden="true">
          <defs>
            {Object.entries(linkMeta).map(([style, meta]) => (
              <marker key={style} id={`arc-tip-${style}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8"
                markerUnits="userSpaceOnUse" orient="auto"><path d="M0 0 L10 5 L0 10 z" fill={meta.color} /></marker>
            ))}
          </defs>
          {arcs.map((link) => {
            const y1 = positions[link.from], y2 = positions[link.to];
            if (y1 === undefined || y2 === undefined) return null;
            const reach = Math.min(GUTTER - 24, 14 + Math.abs(y2 - y1) * 0.22);
            const end = link.directed ? AXIS - 7 : AXIS;
            const d = `M ${AXIS} ${y1} C ${AXIS - reach} ${y1}, ${AXIS - reach} ${y2}, ${end} ${y2}`;
            const meta = linkMeta[link.style];
            const on = active(link);
            return (
              <g key={link.id} className={`arc ${on ? "" : "dim"} ${selectedLink?.id === link.id ? "selected" : ""}`}
                onClick={() => onSelect({ type: "link", id: link.id })}>
                <path d={d} className="arc-hit" />
                <path d={d} fill="none" stroke={meta.color} strokeWidth={Math.min(meta.width, 2.6)} strokeDasharray={meta.dash}
                  strokeLinecap="round" markerEnd={link.directed ? `url(#arc-tip-${link.style})` : undefined} />
                <title>{chip(link, link.to)}</title>
              </g>
            );
          })}
          {Object.entries(positions).map(([id, y]) => {
            const node = byId.get(id);
            if (!node) return null;
            return <circle key={id} cx={AXIS} cy={y} r={node.kind === "upstream" ? 4 : 5}
              className={`arc-dot ${node.kind} ${litRows.has(id) ? "lit" : ""}`}
              fill={node.kind === "upstream" ? "none" : node.trailIndex >= 0 ? trailColors[node.trailIndex % trailColors.length] : "#6E7E99"} />;
          })}
        </svg>

        {groups.map((group) => (
          <div key={group.key} className={`claims-group ${group.key === "off" ? "off" : ""}`}>
            <div className="claims-group-head">
              <i style={{ background: group.color }} />
              <b>{group.title}</b>
              <span>{group.note}</span>
            </div>
            {group.rows.map(({ node, statement }) => {
              const rowLinks = arcs.filter((link) => link.from === node.id || link.to === node.id);
              const changed = (report.differences || []).filter((d) => d.target === node.id).flatMap((d) => d.target_figures);
              const baseline = (report.differences || []).filter((d) => d.source === node.id).flatMap((d) => d.source_figures);
              const selected = selection?.type === "node" && selection.id === node.id;
              const dim = (focus || selectedLink) && !litRows.has(node.id) && node.id !== focus;
              return (
                <article key={node.id} ref={(element) => { if (element) rowRefs.current.set(node.id, element); else rowRefs.current.delete(node.id); }}
                  className={`claim-row ${node.kind} ${selected ? "selected" : ""} ${dim ? "dim" : ""}`}
                  onMouseEnter={() => setHovered(node.id)} onMouseLeave={() => setHovered(null)}>
                  <button type="button" className="claim-row-head" onClick={() => onSelect({ type: "node", id: node.id })}>
                    <b>{node.publisher}</b>
                    {node.kind === "upstream" ? <span title="Not retrieved, so its own wording is unknown">{node.title.toLowerCase()} · not retrieved</span>
                      : <span>{node.date ? shortDay(node.date) : "No date stated"}</span>}
                    {node.sourceKind === "primary" && <em className="tag primary">primary</em>}
                    {report.earliest_available === node.id && <em className="tag earliest">earliest dated</em>}
                  </button>
                  {node.kind === "upstream" ? null : statement ? (
                    <>
                      <blockquote className="claim-quote">
                        <mark>{highlight(readable(statement.quote), [...statement.figures.map((f) => f.text), ...baseline], changed)}</mark>
                      </blockquote>
                      <div className="claim-badges">
                        <span className={`badge ${statement.states_claim ? "ok" : "partial"}`}>
                          {statement.states_claim ? "States the claim" : "Closest sentence, partial match"}
                        </span>
                        <span className="badge plain">{statement.basis === "model" ? "Checked by reading the article" : `${Math.round(statement.coverage * 100)}% of claim words`}</span>
                        {statement.differs_from_claim.map((note) => <span key={note} className="badge changed">Gives {note}</span>)}
                        {statement.certainty === "hedged" && statement.hedge && <span className="badge partial">Hedged: “{statement.hedge}”</span>}
                        {statement.attributed_to && (
                          <span className={`badge ${statement.anonymous ? "partial" : "plain"}`}>
                            {statement.anonymous ? "Unnamed source: " : "Credits "}{statement.attributed_to}
                          </span>
                        )}
                      </div>
                    </>
                  ) : report.statements === undefined ? (
                    <p className="claim-missing">Headline: “{node.title}”</p>
                  ) : (
                    <p className="claim-missing">No sentence in this article states the claim. Headline: “{node.title}”</p>
                  )}
                  {rowLinks.length > 0 && (
                    <ul className="claim-chips">
                      {rowLinks.map((link) => (
                        <li key={link.id}>
                          <button type="button" style={{ borderColor: linkMeta[link.style].color }}
                            className={selectedLink?.id === link.id ? "on" : ""}
                            onClick={() => onSelect({ type: "link", id: link.id })}>
                            <i style={{ background: linkMeta[link.style].color }} />{chip(link, node.id)}
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </article>
              );
            })}
          </div>
        ))}
      </div>
    </section>
  );
}
