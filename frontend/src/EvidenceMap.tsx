import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Minus, Plus, Scan } from "lucide-react";
import {
  GLink, GNode, LABEL_HEIGHT, LinkStyle, NODE_W, layoutGraph, linkLabel, linkMeta, neighbours, placeLabels,
  routeLinks, trailColors,
} from "./graphModel";
import type { EvidenceTrail } from "./types";

export type Selection = { type: "node"; id: string } | { type: "link"; id: string } | null;

interface Props {
  nodes: GNode[];
  links: GLink[];
  trails: EvidenceTrail[];
  earliestId: string | null;
  selection: Selection;
  focusIds: Set<string> | null;
  onSelect: (selection: Selection) => void;
}

const legendOrder: LinkStyle[] = [
  "shared_passage", "cites_link", "credits_outlet", "dependent", "update", "independent", "contradiction", "differs",
];

function lines(text: string, limit: number, max = 2) {
  const words = text.split(/\s+/);
  const out: string[] = [];
  for (const word of words) {
    const last = out.at(-1);
    if (last !== undefined && (last + " " + word).length <= limit) out[out.length - 1] = `${last} ${word}`;
    else if (out.length < max) out.push(word);
    else { out[max - 1] = `${out[max - 1].slice(0, limit - 1).trimEnd()}…`; break; }
  }
  return out.map((line) => (line.length > limit ? `${line.slice(0, limit - 1)}…` : line));
}

function shortDate(value: string | null) {
  if (!value) return "No date";
  return new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", year: "numeric" }).format(new Date(value));
}

function laneTitle(label: string, standalone: boolean) {
  if (standalone) return label;
  const name = label.length > 46 ? `${label.slice(0, 45)}…` : label;
  return `Trail anchored by ${name}`;
}

export function EvidenceMap({ nodes, links, trails, earliestId, selection, focusIds, onSelect }: Props) {
  const [showUnclear, setShowUnclear] = useState(false);
  const [hovered, setHovered] = useState<string | null>(null);
  const [zoom, setZoom] = useState<number | null>(null);
  const [boardWidth, setBoardWidth] = useState(0);
  const boardRef = useRef<HTMLDivElement>(null);

  const layout = useMemo(() => layoutGraph(nodes, links, trails), [nodes, links, trails]);
  const unclearCount = links.filter((link) => link.style === "unclear").length;
  const visible = useMemo(() => links.filter((link) => showUnclear || link.style !== "unclear"), [links, showUnclear]);
  const routes = useMemo(() => routeLinks(layout, visible), [layout, visible]);
  const present = new Set(visible.map((link) => link.style));
  visible.forEach((link) => { if (link.differences.length) present.add("differs"); });

  const lit = useMemo(() => {
    if (hovered) return neighbours(visible, hovered);
    if (selection?.type === "node") return neighbours(visible, selection.id);
    if (selection?.type === "link") {
      const link = visible.find((item) => item.id === selection.id);
      return link ? new Set([link.from, link.to]) : null;
    }
    return focusIds;
  }, [hovered, selection, visible, focusIds]);
  const labels = useMemo(() => placeLabels(layout, routes, lit), [layout, routes, lit]);

  useLayoutEffect(() => {
    const element = boardRef.current;
    if (!element) return undefined;
    const observer = new ResizeObserver(([entry]) => setBoardWidth(entry.contentRect.width));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  useEffect(() => { setZoom(null); }, [nodes]);

  const names = useMemo(() => new Map(nodes.map((node) => [node.id, node.publisher])), [nodes]);
  const width = Math.max(layout.width, 640);
  const height = Math.max(layout.height, 240);
  const fit = boardWidth ? Math.max(0.55, Math.min(1, (boardWidth - 14) / width)) : 1;
  const scale = zoom ?? fit;
  const dimmed = (link: GLink) => Boolean(lit && !(lit.has(link.from) && lit.has(link.to)));

  return (
    <div className="map-shell">
      <div className="map-toolbar">
        <div className="map-legend" aria-label="Connection types">
          {legendOrder.map((style) => (
            <span key={style} className={present.has(style) ? "" : "absent"}>
              <svg width="26" height="10" aria-hidden="true"><line x1="1" y1="5" x2="25" y2="5" stroke={linkMeta[style].color}
                strokeWidth={Math.min(linkMeta[style].width, 3)} strokeDasharray={linkMeta[style].dash} strokeLinecap="round" /></svg>
              {linkMeta[style].label}
            </span>
          ))}
        </div>
        <div className="map-controls">
          {unclearCount > 0 && (
            <button type="button" className={`chip-toggle ${showUnclear ? "on" : ""}`} aria-pressed={showUnclear}
              onClick={() => setShowUnclear((value) => !value)}>
              {showUnclear ? "Hide" : "Show"} {unclearCount} unresolved comparison{unclearCount === 1 ? "" : "s"}
            </button>
          )}
          <div className="zoom-group" role="group" aria-label="Zoom">
            <button type="button" onClick={() => setZoom(Math.max(0.4, scale - 0.15))} aria-label="Zoom out"><Minus size={15} /></button>
            <button type="button" onClick={() => setZoom(null)} aria-label="Fit to width" title="Fit to width"><Scan size={15} /></button>
            <button type="button" onClick={() => setZoom(Math.min(1.8, scale + 0.15))} aria-label="Zoom in"><Plus size={15} /></button>
          </div>
        </div>
      </div>

      <p className="map-hint">Each line names how two sources are linked and points from the source that was reused to the one that reused it. Hover a card to light up its links; select a line or card to read the quoted evidence.{nodes.some((node) => node.offClaim) ? " Faded cards mention the topic but not the claim." : ""}{nodes.some((node) => node.position === "disputes") ? " Cards tagged “disputes claim” give a different account of it." : ""}</p>
      <div className="map-board" ref={boardRef} onClick={(event) => { if (event.target === event.currentTarget) onSelect(null); }}>
        <svg width={width * scale} height={height * scale} viewBox={`0 0 ${width} ${height}`} role="img"
          aria-label={`${nodes.length} nodes in ${layout.lanes.length} groups with ${visible.length} links`}
          onClick={(event) => { if ((event.target as Element).tagName === "svg") onSelect(null); }}>
          <defs>
            {(Object.keys(linkMeta) as LinkStyle[]).map((style) => (
              <marker key={style} id={`tip-${style}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="9" markerHeight="9"
                markerUnits="userSpaceOnUse" orient="auto">
                <path d="M0 0 L10 5 L0 10 z" fill={linkMeta[style].color} />
              </marker>
            ))}
          </defs>

          {layout.lanes.map((lane) => (
            <rect key={`box-${lane.key}`} className={`band ${lane.standalone ? "standalone" : ""}`} x="8" y={lane.y}
              width={width - 16} height={lane.height} rx="16" />
          ))}

          {routes.map(({ link, d }) => {
            const meta = linkMeta[link.style];
            const selected = selection?.type === "link" && selection.id === link.id;
            return (
              <g key={link.id} className={`link ${dimmed(link) ? "dim" : ""} ${selected ? "selected" : ""}`}
                role="button" tabIndex={0}
                aria-label={`${linkLabel(link)}: ${names.get(link.from) || link.from} and ${names.get(link.to) || link.to}`}
                onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onSelect({ type: "link", id: link.id }); } }}
                onClick={(event) => { event.stopPropagation(); onSelect({ type: "link", id: link.id }); }}>
                <path className="link-hit" d={d} />
                {selected && <path d={d} fill="none" stroke={meta.color} strokeOpacity="0.28" strokeWidth={meta.width + 9} strokeLinecap="round" strokeLinejoin="round" />}
                <path d={d} fill="none" stroke={meta.color} strokeWidth={meta.width} strokeDasharray={meta.dash}
                  strokeLinecap="round" strokeLinejoin="round" markerEnd={link.directed ? `url(#tip-${link.style})` : undefined} />
                <title>{`${linkLabel(link)}${link.verified ? " · classified" : ""}`}</title>
              </g>
            );
          })}

          {layout.lanes.map((lane) => (
            <g key={`label-${lane.key}`} className="band-head">
              <circle cx="30" cy={lane.y + 22} r="5" fill={lane.color} />
              <text className="band-label" x="44" y={lane.y + 27}>
                {laneTitle(lane.label, lane.standalone)}
                <tspan className="band-count" dx="10">{lane.count} source{lane.count === 1 ? "" : "s"}</tspan>
              </text>
            </g>
          ))}

          {[...layout.placed.values()].map(({ node, x, y, h }) => {
            const selected = selection?.type === "node" && selection.id === node.id;
            const dim = lit && !lit.has(node.id);
            const color = node.trailIndex >= 0 ? trailColors[node.trailIndex % trailColors.length] : "#6E7E99";
            const activate = () => onSelect({ type: "node", id: node.id });
            return (
              <g key={node.id} className={`node ${node.kind} ${node.offClaim ? "off-claim" : ""} ${dim ? "dim" : ""} ${selected ? "selected" : ""}`}
                transform={`translate(${x} ${y})`} role="button" tabIndex={0}
                aria-label={`${node.publisher}: ${node.title}`}
                onMouseEnter={() => setHovered(node.id)} onMouseLeave={() => setHovered(null)}
                onFocus={() => setHovered(node.id)} onBlur={() => setHovered(null)}
                onClick={(event) => { event.stopPropagation(); activate(); }}
                onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); activate(); } }}>
                {node.kind === "upstream" ? (
                  <>
                    <rect className="node-body" width={NODE_W} height={h} rx={h / 2} />
                    <text className="up-name" x="22" y="23">{node.publisher.length > 26 ? `${node.publisher.slice(0, 25)}…` : node.publisher}</text>
                    <text className="up-kind" x="22" y="40">{node.title} · not retrieved</text>
                  </>
                ) : (
                  <>
                    <rect className="node-body" width={NODE_W} height={h} rx="10" />
                    <rect x="0" y="10" width="4" height={h - 20} rx="2" fill={color} />
                    <text className="n-pub" x="16" y="22">{lines(node.publisher, node.offClaim ? 10 : node.sourceKind === "primary" ? 15 : node.sourceKind === "reference" ? 14 : 21, 1)[0]}</text>
                    {node.offClaim ? <text className="n-tag off" x={NODE_W - 12} y="22" textAnchor="end">not about claim</text>
                      : node.position === "disputes" ? <text className="n-tag disputes" x={NODE_W - 12} y="22" textAnchor="end">disputes claim</text>
                      : node.sourceKind === "primary" ? <text className="n-tag primary" x={NODE_W - 12} y="22" textAnchor="end">primary</text>
                        : node.sourceKind === "reference" ? <text className="n-tag" x={NODE_W - 12} y="22" textAnchor="end">reference</text> : null}
                    <text className="n-title" x="16" y="41">
                      {lines(node.title, 30).map((line, index) => <tspan key={index} x="16" dy={index ? 15 : 0}>{line}</tspan>)}
                    </text>
                    <text className={`n-date ${node.date ? "" : "missing"}`} x="16" y={h - 10}>
                      {!node.date && node.archivedBy ? `No date · first archived ${shortDate(node.archivedBy)}` : shortDate(node.date)}{!node.date || earliestId === node.id ? "" : node.dateBasis === "url" ? " · from URL" : node.dateBasis === "text" ? " · from byline" : node.dateBasis === "metadata" ? " · page date" : ""}
                    </text>
                    {earliestId === node.id && <text className="n-tag earliest" x={NODE_W - 12} y={h - 10} textAnchor="end">earliest</text>}
                  </>
                )}
              </g>
            );
          })}

          {labels.map((label) => {
            const route = routes.find((item) => item.link.id === label.id)!;
            const meta = linkMeta[route.link.style];
            const selected = selection?.type === "link" && selection.id === label.id;
            return (
              <g key={`tag-${label.id}`} className={`link-tag ${dimmed(route.link) ? "dim" : ""} ${selected ? "selected" : ""}`}
                transform={`translate(${label.x - label.w / 2} ${label.y - LABEL_HEIGHT / 2})`}
                onClick={(event) => { event.stopPropagation(); onSelect({ type: "link", id: label.id }); }}>
                <rect width={label.w} height={LABEL_HEIGHT} rx={LABEL_HEIGHT / 2} stroke={meta.color} />
                <text x={label.w / 2} y={LABEL_HEIGHT / 2 + 4} textAnchor="middle" fill={meta.color}>{label.text}</text>
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );
}
