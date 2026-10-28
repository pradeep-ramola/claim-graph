import { ExternalLink } from "lucide-react";
import type { Edge, Relation, Source } from "./types";

interface Props {
  sources: Source[];
  edges: Edge[];
  earliestId: string | null;
  selectedEdge: Edge | null;
  selectedSource: Source | null;
  onSelectEdge: (edge: Edge) => void;
  onSelectSource: (source: Source) => void;
}
const relationColors: Record<Relation, string> = {
  independent: "#26835d",
  dependent: "#2e62a7",
  update: "#b26a20",
  contradiction: "#b83b3b",
  unclear: "#7c817f",
};

function shortTitle(title: string, limit = 30) {
  return title.length > limit ? `${title.slice(0, limit - 1)}…` : title;
}

function dateLabel(value: string | null) {
  if (!value) return "Date unavailable";
  return new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", year: "numeric" }).format(new Date(value));
}

export function LineageGraph({
  sources, edges, earliestId, selectedEdge, selectedSource, onSelectEdge, onSelectSource,
}: Props) {
  const columns = Math.min(3, Math.max(1, sources.length));
  const rows = Math.ceil(sources.length / columns);
  const width = 1020;
  const height = Math.max(300, rows * 190 + 80);
  const cardWidth = 242;
  const cardHeight = 106;
  const xGap = width / columns;

  const positions = new Map(sources.map((source, index) => {
    const row = Math.floor(index / columns);
    const column = index % columns;
    return [source.id, {
      x: column * xGap + xGap / 2,
      y: row * 190 + 94,
    }];
  }));

  return (
    <div className="graph-shell" aria-label="Claim lineage graph">
      <div className="graph-legend" aria-label="Relationship legend">
        {(Object.keys(relationColors) as Relation[]).map((relation) => (
          <span key={relation}><i style={{ background: relationColors[relation] }} />{relation}</span>
        ))}
      </div>
      <svg className="lineage-graph" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${sources.length} sources and ${edges.length} relationships`}>
        <defs>
          {(Object.keys(relationColors) as Relation[]).map((relation) => (
            <marker key={relation} id={`arrow-${relation}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
              <path d="M 0 0 L 10 5 L 0 10 z" fill={relationColors[relation]} />
            </marker>
          ))}
        </defs>

        {edges.map((edge, index) => {
          const from = positions.get(edge.source);
          const to = positions.get(edge.target);
          if (!from || !to) return null;
          const sameRow = Math.abs(from.y - to.y) < 10;
          const startX = from.x + cardWidth / 2;
          const endX = to.x - cardWidth / 2 - 10;
          const startY = from.y;
          const endY = to.y;
          const path = sameRow
            ? `M ${startX} ${startY} C ${startX + 46} ${startY - 34}, ${endX - 46} ${endY - 34}, ${endX} ${endY}`
            : `M ${from.x} ${from.y + cardHeight / 2} C ${from.x + 100} ${from.y + 112}, ${to.x - 100} ${to.y - 112}, ${to.x} ${to.y - cardHeight / 2 - 10}`;
          const labelX = (from.x + to.x) / 2;
          const labelY = (from.y + to.y) / 2 - (sameRow ? 30 : 2);
          const active = selectedEdge === edge;
          return (
            <g key={`${edge.source}-${edge.target}-${index}`} className={`graph-edge ${active ? "is-selected" : ""}`}>
              <path className="edge-hit" d={path} onClick={() => onSelectEdge(edge)} />
              <path d={path} fill="none" stroke={relationColors[edge.relation]} strokeWidth={active ? 4 : 2.5}
                strokeDasharray={edge.relation === "unclear" ? "7 6" : undefined}
                markerEnd={`url(#arrow-${edge.relation})`} />
              <g className="edge-label" role="button" tabIndex={0} onClick={() => onSelectEdge(edge)}
                onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") onSelectEdge(edge); }}>
                <rect x={labelX - 49} y={labelY - 13} width="98" height="26" rx="7" />
                <text x={labelX} y={labelY + 4} textAnchor="middle">{edge.relation}</text>
              </g>
            </g>
          );
        })}

        {sources.map((source) => {
          const point = positions.get(source.id)!;
          const active = selectedSource?.id === source.id;
          return (
            <g key={source.id} className={`source-node ${active ? "is-selected" : ""}`} role="button" tabIndex={0}
              onClick={() => onSelectSource(source)}
              onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") onSelectSource(source); }}>
              <rect x={point.x - cardWidth / 2} y={point.y - cardHeight / 2} width={cardWidth} height={cardHeight} rx="12" />
              <circle cx={point.x - cardWidth / 2 + 26} cy={point.y - cardHeight / 2 + 25} r="13" />
              <text className="node-id" x={point.x - cardWidth / 2 + 26} y={point.y - cardHeight / 2 + 29} textAnchor="middle">{source.id}</text>
              {earliestId === source.id && <text className="earliest-mark" x={point.x + cardWidth / 2 - 14} y={point.y - cardHeight / 2 + 19} textAnchor="end">EARLIEST</text>}
              <text className="node-title" x={point.x - cardWidth / 2 + 18} y={point.y + 8}>{shortTitle(source.title)}</text>
              <text className="node-date" x={point.x - cardWidth / 2 + 18} y={point.y + 34}>{dateLabel(source.published_at)}</text>
              <ExternalLink aria-hidden="true" size={13} x={point.x + cardWidth / 2 - 28} y={point.y + 21} />
            </g>
          );
        })}
      </svg>
    </div>
  );
}
