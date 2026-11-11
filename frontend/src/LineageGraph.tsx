import { useEffect, useMemo, useState } from "react";
import { ExternalLink } from "lucide-react";
import type { Edge, Lineage, Relation, Source } from "./types";

interface Props {
  sources: Source[];
  edges: Edge[];
  lineages: Lineage[];
  earliestId: string | null;
  selectedEdge: Edge | null;
  selectedSource: Source | null;
  onSelectEdge: (edge: Edge) => void;
  onSelectSource: (source: Source) => void;
}

type DisplayLineage = Lineage & { displayKind: "lineage" | "related" | "unresolved" };

const relationColors: Record<Relation, string> = {
  independent: "#26835d", dependent: "#2e62a7", update: "#b26a20",
  contradiction: "#b83b3b", unclear: "#7c817f",
};

function shorten(value: string, limit: number) {
  return value.length > limit ? `${value.slice(0, limit - 1).trimEnd()}…` : value;
}

function titleLines(title: string, limit = 29) {
  const words = title.split(/\s+/);
  const lines: string[] = [];
  for (const word of words) {
    const current = lines.at(-1) || "";
    if (!current || current.length + word.length + 1 > limit) lines.push(word);
    else lines[lines.length - 1] = `${current} ${word}`;
    if (lines.length === 2) break;
  }
  if (words.join(" ").length > lines.join(" ").length) lines[1] = shorten(lines[1], limit);
  return lines;
}

function dateLabel(value: string | null) {
  if (!value) return "Publication date not supplied";
  return new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", year: "numeric" }).format(new Date(value));
}

function publisher(url: string) {
  try { return new URL(url).hostname.replace(/^www\./, ""); }
  catch { return "source"; }
}

export function LineageGraph({ sources, edges, lineages, earliestId, selectedEdge, selectedSource, onSelectEdge, onSelectSource }: Props) {
  const unresolvedCount = edges.filter((edge) => edge.relation === "unclear").length;
  const verifiedCount = edges.length - unresolvedCount;
  const datedCount = sources.filter((source) => source.published_at).length;
  const [showUnclear, setShowUnclear] = useState(verifiedCount === 0 && unresolvedCount > 0);
  useEffect(() => setShowUnclear(verifiedCount === 0 && unresolvedCount > 0), [edges, unresolvedCount, verifiedCount]);

  const sourceById = useMemo(() => new Map(sources.map((source) => [source.id, source])), [sources]);
  const sourceOrder = useMemo(() => new Map(sources.map((source, index) => [source.id, index])), [sources]);
  const sourceSort = (left: Source, right: Source) => {
    if (left.published_at && right.published_at) return new Date(left.published_at).getTime() - new Date(right.published_at).getTime();
    if (left.published_at) return -1;
    if (right.published_at) return 1;
    return (sourceOrder.get(left.id) || 0) - (sourceOrder.get(right.id) || 0);
  };

  const displayedLineages = useMemo<DisplayLineage[]>(() => {
    const available = lineages.filter((lineage) => lineage.source_ids.some((id) => sourceById.has(id)));
    const families = available.filter((lineage) => lineage.source_ids.length > 1)
      .map((lineage) => ({ ...lineage, displayKind: "lineage" as const }));
    const related = available.filter((lineage) => lineage.source_ids.length === 1 && lineage.verified_relationships > 0)
      .map((lineage) => ({ ...lineage, displayKind: "related" as const }));
    const assigned = new Set([...families, ...related].flatMap((lineage) => lineage.source_ids));
    const unresolvedIds = sources.filter((source) => !assigned.has(source.id)).map((source) => source.id);
    const unresolved: DisplayLineage[] = unresolvedIds.length ? [{
      id: "unresolved-evidence", name: "Unresolved evidence", source_ids: unresolvedIds,
      origin_source_id: null,
      description: "Sources not yet joined by verified attribution evidence.",
      verified_relationships: 0, unresolved_relationships: unresolvedCount, displayKind: "unresolved",
    }] : [];
    return [...families, ...related, ...unresolved];
  }, [lineages, sourceById, sources, unresolvedCount]);

  const visibleEdges = showUnclear ? edges : edges.filter((edge) => edge.relation !== "unclear");
  const cardWidth = 236, cardHeight = 122, leftGutter = 226, columnGap = 274, laneHeight = 196, firstLaneY = 112;
  const longestLineage = Math.max(1, ...displayedLineages.map((lineage) => lineage.source_ids.length));
  const width = Math.max(980, leftGutter + longestLineage * columnGap + 70);
  const height = Math.max(370, firstLaneY + displayedLineages.length * laneHeight + 20);
  const positions = new Map<string, { x: number; y: number; ordinal: number; lineage: DisplayLineage }>();
  displayedLineages.forEach((lineage, laneIndex) => {
    const members = lineage.source_ids.map((id) => sourceById.get(id)).filter((source): source is Source => Boolean(source)).sort(sourceSort);
    members.forEach((source, memberIndex) => positions.set(source.id, {
      x: leftGutter + cardWidth / 2 + memberIndex * columnGap,
      y: firstLaneY + laneIndex * laneHeight,
      ordinal: (sourceOrder.get(source.id) || 0) + 1,
      lineage,
    }));
  });

  return <div className="graph-shell" aria-label="Claim lineage graph">
    <div className="graph-toolbar">
      <div><strong>Source provenance trail</strong><small>Publication order where dates exist; retrieval order otherwise</small></div>
      <div className="graph-stats" aria-label="Graph coverage">
        <span><b>{sources.length}</b> sources</span><span className="verified-stat"><b>{verifiedCount}</b> verified</span>
        <span><b>{unresolvedCount}</b> unresolved</span><span><b>{datedCount}/{sources.length}</b> dated</span>
      </div>
    </div>
    <div className="graph-controlbar">
      <div className="graph-legend" aria-label="Relationship legend">
        {(Object.keys(relationColors) as Relation[]).filter((relation) => relation !== "unclear").map((relation) =>
          <span key={relation}><i style={{ background: relationColors[relation] }} />{relation}</span>)}
      </div>
      {unresolvedCount > 0 && <button type="button" className={showUnclear ? "active" : ""} onClick={() => setShowUnclear((value) => !value)}>
        <i style={{ background: relationColors.unclear }} />{showUnclear ? "Hide" : "Show"} unresolved comparisons
      </button>}
    </div>
    {sources.length === 0 && <div className="graph-no-sources"><QuestionMark /><div><strong>No relevant source nodes retained</strong><span>Try a more specific claim, a date, or an official seed URL.</span></div></div>}
    {sources.length > 0 && verifiedCount === 0 && <div className="graph-status-note" role="note"><QuestionMark /><div>
      <strong>Sources found; lineage is not verified yet</strong><span>Dashed paths are comparisons, not proven dependencies. Select one to see why it remains unresolved.</span>
    </div></div>}
    <svg className="lineage-graph" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${displayedLineages.length} evidence lanes, ${sources.length} sources, and ${visibleEdges.length} visible relationships`}>
      <defs>{(Object.keys(relationColors) as Relation[]).map((relation) =>
        <marker key={relation} id={`arrow-${relation}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path d="M 0 0 L 10 5 L 0 10 z" fill={relationColors[relation]} />
        </marker>)}</defs>
      {displayedLineages.map((lineage, laneIndex) => {
        const laneY = firstLaneY + laneIndex * laneHeight;
        const kicker = lineage.displayKind === "lineage" ? `VERIFIED ATTRIBUTION FAMILY ${laneIndex + 1}` : lineage.displayKind === "related" ? "RELATED EVIDENCE" : "UNRESOLVED EVIDENCE";
        return <g key={lineage.id} className={`lineage-lane ${lineage.displayKind}`}>
          <rect className="lineage-band" x="16" y={laneY - 78} width={width - 32} height="156" rx="14" />
          <line className="lineage-divider" x1={leftGutter - 18} y1={laneY - 55} x2={leftGutter - 18} y2={laneY + 55} />
          <text className="lineage-kicker" x="34" y={laneY - 40}>{kicker}</text>
          <text className="lineage-name" x="34" y={laneY - 13}>{shorten(lineage.name, 25)}</text>
          <text className="lineage-summary" x="34" y={laneY + 13}>{lineage.source_ids.length} source{lineage.source_ids.length === 1 ? "" : "s"} · {lineage.verified_relationships} verified</text>
          <text className="lineage-description" x="34" y={laneY + 39}>{shorten(lineage.description, 31)}</text>
        </g>;
      })}
      {visibleEdges.map((edge, index) => {
        const from = positions.get(edge.source), to = positions.get(edge.target);
        if (!from || !to) return null;
        const direction = to.x >= from.x ? 1 : -1;
        const startX = from.x + direction * (cardWidth / 2), endX = to.x - direction * (cardWidth / 2 + 10);
        const sameLane = from.lineage.id === to.lineage.id, bend = 38 + (index % 3) * 15;
        const path = sameLane
          ? `M ${startX} ${from.y} C ${startX + direction * 40} ${from.y - bend}, ${endX - direction * 40} ${to.y - bend}, ${endX} ${to.y}`
          : `M ${startX} ${from.y} C ${(startX + endX) / 2} ${from.y}, ${(startX + endX) / 2} ${to.y}, ${endX} ${to.y}`;
        const labelX = (startX + endX) / 2, labelY = sameLane ? from.y - bend : (from.y + to.y) / 2;
        const active = selectedEdge === edge, showLabel = edge.relation !== "unclear" || active;
        return <g key={`${edge.source}-${edge.target}-${index}`} className={`graph-edge ${edge.relation} ${active ? "is-selected" : ""}`}>
          <path className="edge-hit" d={path} onClick={() => onSelectEdge(edge)} />
          <path d={path} fill="none" stroke={relationColors[edge.relation]} strokeWidth={active ? 4 : edge.relation === "unclear" ? 1.5 : 2.7}
            strokeDasharray={edge.relation === "unclear" ? "6 7" : undefined} markerEnd={`url(#arrow-${edge.relation})`} />
          {showLabel && <g className="edge-label" role="button" tabIndex={0} onClick={() => onSelectEdge(edge)} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") onSelectEdge(edge); }}>
            <rect x={labelX - 49} y={labelY - 13} width="98" height="26" rx="7" /><text x={labelX} y={labelY + 4} textAnchor="middle">{edge.relation}</text>
          </g>}
        </g>;
      })}
      {sources.map((source) => {
        const point = positions.get(source.id);
        if (!point) return null;
        const active = selectedSource?.id === source.id, lines = titleLines(source.title);
        return <g key={source.id} className={`source-node ${active ? "is-selected" : ""}`} role="button" tabIndex={0} aria-label={`Source ${point.ordinal}: ${source.title}`}
          onClick={() => onSelectSource(source)} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") onSelectSource(source); }}>
          <rect x={point.x - cardWidth / 2} y={point.y - cardHeight / 2} width={cardWidth} height={cardHeight} rx="12" />
          <circle cx={point.x - cardWidth / 2 + 25} cy={point.y - cardHeight / 2 + 24} r="13" />
          <text className="node-sequence" x={point.x - cardWidth / 2 + 25} y={point.y - cardHeight / 2 + 28} textAnchor="middle">{point.ordinal}</text>
          <text className="node-publisher" x={point.x - cardWidth / 2 + 45} y={point.y - cardHeight / 2 + 27}>{shorten(publisher(source.url), 22)}</text>
          <text className="node-kind" x={point.x + cardWidth / 2 - 14} y={point.y - cardHeight / 2 + 27} textAnchor="end">{source.source_kind}</text>
          <text className="node-title" x={point.x - cardWidth / 2 + 18} y={point.y - 7}>{lines.map((line, lineIndex) =>
            <tspan key={lineIndex} x={point.x - cardWidth / 2 + 18} dy={lineIndex === 0 ? 0 : 17}>{line}</tspan>)}</text>
          <text className={`node-date ${source.published_at ? "known" : "missing"}`} x={point.x - cardWidth / 2 + 18} y={point.y + 47}>{dateLabel(source.published_at)}</text>
          {(point.lineage.origin_source_id === source.id || earliestId === source.id) && <text className="origin-mark" x={point.x + cardWidth / 2 - 18} y={point.y + 47} textAnchor="end">{earliestId === source.id ? "EARLIEST DATED" : "ORIGIN"}</text>}
          <ExternalLink aria-hidden="true" size={13} x={point.x + cardWidth / 2 - 29} y={point.y - 10} />
        </g>;
      })}
    </svg>
  </div>;
}

function QuestionMark() { return <span className="empty-edge-mark" aria-hidden="true">?</span>; }
