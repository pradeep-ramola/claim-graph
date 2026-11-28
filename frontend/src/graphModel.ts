import type { ClaimDifference, Connection, Edge, EvidenceTrail, Report, Source, Upstream } from "./types";

export type LinkStyle =
  | "contradiction" | "dependent" | "update" | "independent" | "differs"
  | "shared_passage" | "cites_link" | "credits_outlet" | "unclear";

export interface GNode {
  id: string;
  kind: "source" | "upstream";
  publisher: string;
  title: string;
  url: string | null;
  date: string | null;
  dateBasis: Source["date_basis"];
  sourceKind?: Source["source_kind"];
  upstreamKind?: Upstream["kind"];
  trailId: string | null;
  trailIndex: number;
  offClaim: boolean;
  /** Whether the source reports the claim, disputes it, or only mentions it (sources only). */
  position?: Source["claim_position"];
  archivedBy?: string | null;
}

/** Every reason two nodes are linked, merged into one pair. */
export interface GLink {
  id: string;
  from: string;
  to: string;
  directed: boolean;
  style: LinkStyle;
  verified: boolean;
  edges: Edge[];
  connections: Connection[];
  differences: ClaimDifference[];
}

export const linkMeta: Record<LinkStyle, { label: string; verb: string; color: string; dash?: string; width: number }> = {
  contradiction: { label: "Contradicts", verb: "contradicts", color: "#FF6B6B", width: 3.2 },
  dependent: { label: "Verified reuse", verb: "is reused by", color: "#FFC24B", width: 3.2 },
  update: { label: "Updates", verb: "is updated by", color: "#A99BFF", width: 3.2 },
  independent: { label: "Independent", verb: "is independent of", color: "#43D3A9", width: 3.2 },
  differs: { label: "Figures differ", verb: "gives different figures than", color: "#D2B8FF", width: 2.4, dash: "7 5" },
  shared_passage: { label: "Copies text", verb: "shares text with", color: "#FF7AC0", width: 2.4 },
  cites_link: { label: "Links to", verb: "is linked by", color: "#62BFFF", width: 2.2 },
  credits_outlet: { label: "Credits", verb: "is credited by", color: "#F2A65A", width: 2.2, dash: "2 5" },
  unclear: { label: "Unresolved", verb: "was compared with", color: "#6E7E99", width: 1.3, dash: "5 7" },
};

const priority: LinkStyle[] = [
  "contradiction", "dependent", "update", "independent", "differs",
  "shared_passage", "cites_link", "credits_outlet", "unclear",
];

export const trailColors = ["#8DB8FF", "#FFB86B", "#7FE0C0", "#D4A8FF", "#FF9F9F", "#E6E27A"];

const outletNames: Record<string, string> = {
  "apnews.com": "AP", "reuters.com": "Reuters", "afp.com": "AFP", "bloomberg.com": "Bloomberg",
  "nytimes.com": "New York Times", "washingtonpost.com": "Washington Post", "wsj.com": "WSJ",
  "ft.com": "Financial Times", "bbc.com": "BBC", "bbc.co.uk": "BBC", "cnn.com": "CNN", "cnbc.com": "CNBC",
  "npr.org": "NPR", "theguardian.com": "The Guardian", "politico.com": "Politico", "axios.com": "Axios",
  "thehill.com": "The Hill", "foxnews.com": "Fox News", "nbcnews.com": "NBC News", "cbsnews.com": "CBS News",
  "aljazeera.com": "Al Jazeera", "theverge.com": "The Verge", "techcrunch.com": "TechCrunch",
  "en.wikipedia.org": "Wikipedia", "finance.yahoo.com": "Yahoo Finance",
};

/** Display-only cleanup: show link text instead of raw markdown. Stored quotes stay exact. */
export function readable(quote: string) {
  return quote.replace(/!?\[([^\]]*)\]\([^)\s]*(?:\s+"[^"]*")?\)/g, "$1").replace(/^#+\s*/gm, "").replace(/\*\*/g, "");
}

export function hostOf(url: string | null | undefined) {
  if (!url) return "";
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return ""; }
}

export function publisherOf(url: string | null | undefined) {
  const host = hostOf(url);
  const known = Object.keys(outletNames).find((domain) => host === domain || host.endsWith(`.${domain}`));
  return known ? outletNames[known] : host || "source";
}

export function nodeName(report: Report, id: string) {
  const source = report.sources.find((item) => item.id === id);
  if (source) return publisherOf(source.url);
  return report.upstreams.find((item) => item.id === id)?.name || id;
}

function day(value: string) {
  return new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", year: "numeric" }).format(new Date(value));
}

/** A publisher name that stays unambiguous when the same outlet appears more than once. */
export function distinctName(report: Report, id: string) {
  const source = report.sources.find((item) => item.id === id);
  if (!source) return nodeName(report, id);
  const publisher = publisherOf(source.url);
  const twins = report.sources.filter((item) => item.id !== id && publisherOf(item.url) === publisher);
  if (!twins.length) return publisher;
  const own = source.published_at ? day(source.published_at) : "";
  if (own && !twins.some((item) => item.published_at && day(item.published_at) === own)) return `${publisher} (${own})`;
  const words = source.title.split(/\s+/);
  return `${publisher} (“${words.slice(0, 4).join(" ")}${words.length > 4 ? "…" : ""}”)`;
}

export function buildNodes(report: Report): GNode[] {
  const trailOf = new Map<string, number>();
  report.trails.forEach((trail, index) => {
    trail.source_ids.forEach((id) => trailOf.set(id, index));
    trail.upstream_ids.forEach((id) => trailOf.set(id, index));
  });
  const sourceNodes: GNode[] = report.sources.map((source) => ({
    id: source.id, kind: "source", publisher: publisherOf(source.url), title: source.title, url: source.url,
    date: source.published_at, dateBasis: source.date_basis, sourceKind: source.source_kind,
    trailId: report.trails[trailOf.get(source.id) ?? -1]?.id ?? null, trailIndex: trailOf.get(source.id) ?? -1,
    offClaim: source.claim_stance === "related" || source.claim_stance === "unrelated",
    position: source.claim_position ?? null,
    archivedBy: source.archived_by ?? null,
  }));
  const upstreamNodes: GNode[] = report.upstreams.map((upstream) => ({
    id: upstream.id, kind: "upstream", publisher: upstream.name, title: upstream.kind === "document" ? "Cited document" : upstream.kind === "outlet" ? "Credited outlet" : "Cited page",
    url: upstream.url, date: null, dateBasis: null, upstreamKind: upstream.kind,
    trailId: report.trails[trailOf.get(upstream.id) ?? -1]?.id ?? null, trailIndex: trailOf.get(upstream.id) ?? -1,
    offClaim: false,
  }));
  return [...upstreamNodes, ...sourceNodes];
}

export function buildLinks(report: Report): GLink[] {
  const merged = new Map<string, GLink>();
  const get = (a: string, b: string) => {
    const key = [a, b].sort().join("|");
    let link = merged.get(key);
    if (!link) {
      link = { id: key, from: a, to: b, directed: false, style: "unclear", verified: false, edges: [], connections: [], differences: [] };
      merged.set(key, link);
    }
    return link;
  };
  for (const edge of report.edges) {
    const link = get(edge.source, edge.target);
    link.edges.push(edge);
    if (edge.relation === "dependent" || edge.relation === "update") {
      link.from = edge.source; link.to = edge.target; link.directed = true;
    }
  }
  for (const connection of report.connections || []) {
    const link = get(connection.source, connection.target);
    link.connections.push(connection);
    if (connection.directed && !link.directed) {
      link.from = connection.source; link.to = connection.target; link.directed = true;
    }
  }
  for (const difference of report.differences || []) {
    const link = get(difference.source, difference.target);
    link.differences.push(difference);
    if (difference.directed && !link.directed) {
      link.from = difference.source; link.to = difference.target; link.directed = true;
    }
  }
  for (const link of merged.values()) {
    const styles = linkStyles(link);
    link.style = priority.find((style) => styles.has(style)) || "unclear";
    link.verified = link.edges.some((edge) => edge.relation !== "unclear");
  }
  return [...merged.values()];
}

/** Every link type present on a pair, strongest first. */
export function linkStyles(link: GLink): Set<LinkStyle> {
  return new Set<LinkStyle>([
    ...link.edges.map((edge) => edge.relation as LinkStyle),
    ...link.connections.map((connection) => connection.kind as LinkStyle),
    ...(link.differences.length ? ["differs" as LinkStyle] : []),
  ]);
}

/** "six months → eight months" becomes "six → eight months". */
export function figureChange(difference: ClaimDifference) {
  return difference.source_figures.map((before, index) => {
    const after = difference.target_figures[index] || "";
    const a = before.split(" "), b = after.split(" ");
    const sameUnit = a.length > 1 && b.length > 1 && a[a.length - 1] === b[b.length - 1];
    return sameUnit ? `${a.slice(0, -1).join(" ")} → ${after}` : `${before} → ${after}`;
  }).join("; ");
}

/** One sentence describing a link from one end, e.g. "Repeats 31 words from Northline". */
export function describeLink(link: GLink, self: string, other: string) {
  const later = link.directed && link.to === self;
  const earlier = link.directed && link.from === self;
  const words = Math.max(0, ...link.connections.map((connection) => connection.shared_words || 0));
  const difference = link.differences[0];
  const text: Record<LinkStyle, string> = {
    dependent: later ? `Draws on ${other}` : earlier ? `Reused by ${other}` : `Reuse shared with ${other}`,
    update: later ? `Updates ${other}` : `Updated by ${other}`,
    independent: `Independent of ${other}`,
    contradiction: `Contradicts ${other}`,
    differs: difference
      ? (difference.target === self ? `Differs from ${other}: ${figureChange(difference)}` : `${other} differs: ${figureChange(difference)}`)
      : `Figures differ from ${other}`,
    shared_passage: later ? `Repeats ${words} words from ${other}` : earlier ? `${words} words reused by ${other}` : `Shares ${words} words with ${other}`,
    cites_link: later ? `Links to ${other}` : `Linked by ${other}`,
    credits_outlet: later ? `Credits ${other}` : `Credited by ${other}`,
    unclear: `Compared with ${other}, unresolved`,
  };
  return text[link.style];
}

/** Short words drawn on a line in the map. */
export function linkLabel(link: GLink) {
  const solid = [...linkStyles(link)].filter((style) => style !== "unclear" || link.style === "unclear");
  const extra = Math.max(0, solid.length - 1);
  const words = Math.max(0, ...link.connections.map((connection) => connection.shared_words || 0));
  const main: Record<LinkStyle, string> = {
    contradiction: "contradicts ✓", dependent: "reuses ✓", update: "updates ✓", independent: "independent ✓",
    differs: link.differences[0] ? figureChange(link.differences[0]) : "figures differ",
    shared_passage: words ? `copies ${words} words` : "copies text", cites_link: "links", credits_outlet: "credits",
    unclear: "unresolved",
  };
  const text = main[link.style];
  return `${text.length > 26 ? `${text.slice(0, 25)}…` : text}${extra ? ` +${extra}` : ""}`;
}

/* ------------------------------------------------------------------ */
/* Layout: one lane per evidence trail, columns by reuse depth.        */
/* Routing: lines travel only through the free channels between        */
/* columns and the free corridors between rows, so they never cross a  */
/* card.                                                               */
/* ------------------------------------------------------------------ */

export interface Pt { x: number; y: number }
export interface Placed { node: GNode; x: number; y: number; h: number; lane: number; col: number; row: number }
export interface Lane {
  key: string;
  trail: EvidenceTrail | null;
  label: string;
  color: string;
  y: number;
  height: number;
  count: number;
  standalone: boolean;
}
interface Strip { y1: number; y2: number }
export interface Layout { placed: Map<string, Placed>; lanes: Lane[]; corridors: Strip[]; width: number; height: number }
export interface Routed {
  link: GLink;
  d: string;
  points: Pt[];
  candidates: Pt[];
}
export interface PlacedLabel { id: string; x: number; y: number; w: number; text: string }

export const NODE_W = 196, NODE_H = 82, UP_H = 54;
const CHANNEL = 116, COL_W = NODE_W + CHANNEL, PAD_X = 22, PAD_TOP = 12;
const HEAD = 40, CORRIDOR = 26, ROW_GAP = 30, LANE_GAP = 16;
const TRACK = 8, CORRIDOR_TRACK = 7, LABEL_H = 18;

function dateValue(node: GNode) {
  return node.date ? new Date(node.date).getTime() : Number.MAX_SAFE_INTEGER;
}

function compare(a: number, b: number) {
  return a === b ? 0 : a < b ? -1 : 1;
}

function columnsFor(ids: string[], links: GLink[]) {
  const set = new Set(ids);
  const inside = links.filter((link) => link.directed && link.from !== link.to && set.has(link.from) && set.has(link.to));
  const col = new Map(ids.map((id) => [id, 0]));
  for (let pass = 0; pass < ids.length; pass += 1) {
    let changed = false;
    for (const link of inside) {
      const next = col.get(link.from)! + 1;
      if (next > col.get(link.to)! && next < ids.length) { col.set(link.to, next); changed = true; }
    }
    if (!changed) break;
  }
  // A root (nothing in the trail points into it) sits just before the first node it feeds.
  const incoming = new Set(inside.map((link) => link.to));
  for (const id of ids) {
    if (incoming.has(id)) continue;
    const targets = inside.filter((link) => link.from === id).map((link) => col.get(link.to)!);
    if (targets.length) col.set(id, Math.max(col.get(id)!, Math.min(...targets) - 1));
  }
  return col;
}

function rowsFor(ids: string[], col: Map<string, number>, links: GLink[], byId: Map<string, GNode>) {
  const columns = new Map<number, string[]>();
  ids.forEach((id) => columns.set(col.get(id)!, [...(columns.get(col.get(id)!) || []), id]));
  const row = new Map<string, number>();
  for (const c of [...columns.keys()].sort((a, b) => a - b)) {
    const list = columns.get(c)!;
    const centre = (id: string) => {
      const placedNeighbours = links
        .filter((link) => (link.to === id && row.has(link.from)) || (link.from === id && row.has(link.to)))
        .map((link) => row.get(link.to === id ? link.from : link.to)!);
      return placedNeighbours.length ? placedNeighbours.reduce((sum, value) => sum + value, 0) / placedNeighbours.length : 1e6;
    };
    list.sort((a, b) => {
      const na = byId.get(a)!, nb = byId.get(b)!;
      return compare(na.kind === "upstream" ? 0 : 1, nb.kind === "upstream" ? 0 : 1)
        || compare(centre(a), centre(b)) || compare(dateValue(na), dateValue(nb)) || compare(ids.indexOf(a), ids.indexOf(b));
    });
    list.forEach((id, index) => row.set(id, index));
  }
  return row;
}

export function layoutGraph(nodes: GNode[], links: GLink[], trails: EvidenceTrail[]): Layout {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const solid = links.filter((link) => link.style !== "unclear");
  const connected = trails.filter((trail) => trail.source_ids.length > 1 || trail.upstream_ids.length > 0);
  const placed = new Map<string, Placed>();
  const lanes: Lane[] = [];
  const corridors: Strip[] = [];
  let cursor = PAD_TOP;
  let maxCol = 0;

  const addLane = (key: string, trail: EvidenceTrail | null, label: string, color: string, standalone: boolean,
    ids: string[], col: Map<string, number>, row: Map<string, number>) => {
    const rows = Math.max(1, ...ids.map((id) => row.get(id)! + 1));
    const rowsTop = cursor + HEAD + CORRIDOR;
    ids.forEach((id) => {
      const node = byId.get(id)!;
      const h = node.kind === "upstream" ? UP_H : NODE_H;
      const c = col.get(id)!, r = row.get(id)!;
      maxCol = Math.max(maxCol, c);
      placed.set(id, { node, x: PAD_X + c * COL_W, y: rowsTop + r * (NODE_H + ROW_GAP) + (NODE_H - h) / 2, h, lane: lanes.length, col: c, row: r });
    });
    const height = HEAD + CORRIDOR * 2 + rows * NODE_H + (rows - 1) * ROW_GAP;
    corridors.push({ y1: cursor + HEAD, y2: rowsTop });
    for (let r = 0; r < rows - 1; r += 1) {
      corridors.push({ y1: rowsTop + r * (NODE_H + ROW_GAP) + NODE_H, y2: rowsTop + (r + 1) * (NODE_H + ROW_GAP) });
    }
    corridors.push({ y1: rowsTop + rows * NODE_H + (rows - 1) * ROW_GAP, y2: cursor + height + LANE_GAP / 2 });
    lanes.push({ key, trail, label, color, y: cursor, height, standalone,
      count: ids.filter((id) => byId.get(id)!.kind === "source").length });
    cursor += height + LANE_GAP;
  };

  connected.forEach((trail) => {
    const ids = [...trail.upstream_ids, ...trail.source_ids].filter((id) => byId.has(id));
    if (!ids.length) return;
    const col = columnsFor(ids, solid);
    const index = trails.indexOf(trail);
    addLane(trail.id, trail, trail.name, trailColors[index % trailColors.length], false, ids, col, rowsFor(ids, col, solid, byId));
  });

  // Single-source trails (and anything older reports left out) share one lane, in date order.
  const used = new Set(placed.keys());
  const rest = nodes.filter((node) => !used.has(node.id))
    .sort((a, b) => compare(a.offClaim ? 1 : 0, b.offClaim ? 1 : 0) || compare(dateValue(a), dateValue(b)));
  if (rest.length) {
    const perRow = Math.max(3, maxCol + 1);
    const col = new Map(rest.map((node, index) => [node.id, index % perRow]));
    const row = new Map(rest.map((node, index) => [node.id, Math.floor(index / perRow)]));
    const linked = rest.some((node) => solid.some((link) => link.from === node.id || link.to === node.id));
    addLane("standalone", null, linked ? "Separate accounts, no shared origin observed" : "Not connected to anything observed",
      "#6E7E99", true, rest.map((node) => node.id), col, row);
  }

  return { placed, lanes, corridors, width: PAD_X * 2 + (maxCol + 1) * COL_W, height: cursor };
}

function channelCentre(column: number) {
  return PAD_X + column * COL_W + NODE_W + CHANNEL / 2;
}

const TRACK_ORDER = [0, 1, -1, 2, -2, 3, -3, 4, -4, 5, -5];

function roundedPath(points: Pt[], radius = 9) {
  const pts = points.filter((point, index) => index === 0
    || Math.abs(point.x - points[index - 1].x) > 0.1 || Math.abs(point.y - points[index - 1].y) > 0.1);
  if (pts.length < 2) return "";
  let d = `M ${pts[0].x} ${pts[0].y}`;
  for (let i = 1; i < pts.length - 1; i += 1) {
    const p = pts[i - 1], c = pts[i], n = pts[i + 1];
    const d1 = Math.hypot(c.x - p.x, c.y - p.y), d2 = Math.hypot(n.x - c.x, n.y - c.y);
    const r = Math.min(radius, d1 / 2, d2 / 2);
    if (r < 0.5) { d += ` L ${c.x} ${c.y}`; continue; }
    const a = { x: c.x - ((c.x - p.x) / d1) * r, y: c.y - ((c.y - p.y) / d1) * r };
    const b = { x: c.x + ((n.x - c.x) / d2) * r, y: c.y + ((n.y - c.y) / d2) * r };
    d += ` L ${a.x} ${a.y} Q ${c.x} ${c.y} ${b.x} ${b.y}`;
  }
  const last = pts[pts.length - 1];
  return `${d} L ${last.x} ${last.y}`;
}

/** Route every link through free channels and corridors; ports spread along each card edge. */
export function routeLinks(layout: Layout, links: GLink[]): Routed[] {
  const { placed, corridors } = layout;
  const channelUse = new Map<number, { t: number; a: number; b: number }[]>();
  const corridorUse = new Map<number, { t: number; a: number; b: number }[]>();

  const takeChannel = (column: number, y1: number, y2: number) => {
    const lo = Math.min(y1, y2) - 7, hi = Math.max(y1, y2) + 7;
    const used = channelUse.get(column) || [];
    channelUse.set(column, used);
    const t = TRACK_ORDER.find((track) => !used.some((u) => u.t === track && u.a < hi && lo < u.b)) ?? 0;
    used.push({ t, a: lo, b: hi });
    return channelCentre(column) + t * TRACK;
  };
  const takeCorridor = (index: number, x1: number, x2: number) => {
    const strip = corridors[index];
    const room = Math.max(0, Math.floor(((strip.y2 - strip.y1) / 2 - 4) / CORRIDOR_TRACK));
    const lo = Math.min(x1, x2) - 7, hi = Math.max(x1, x2) + 7;
    const used = corridorUse.get(index) || [];
    corridorUse.set(index, used);
    const t = TRACK_ORDER.filter((track) => Math.abs(track) <= room)
      .find((track) => !used.some((u) => u.t === track && u.a < hi && lo < u.b)) ?? 0;
    used.push({ t, a: lo, b: hi });
    return (strip.y1 + strip.y2) / 2 + t * CORRIDOR_TRACK;
  };

  type Plan = { link: GLink; left: Placed; right: Placed; same: boolean; reversed: boolean };
  const plans: Plan[] = [];
  for (const link of links) {
    const a = placed.get(link.from), b = placed.get(link.to);
    if (!a || !b || a === b) continue;
    if (a.col === b.col) plans.push({ link, left: a, right: b, same: true, reversed: false });
    else if (a.col < b.col) plans.push({ link, left: a, right: b, same: false, reversed: false });
    else plans.push({ link, left: b, right: a, same: false, reversed: true });
  }

  // Ports: each card edge spreads its attachments in the order of the far ends' heights.
  const sides = new Map<string, { plan: Plan; end: "left" | "right"; other: number }[]>();
  const centre = (p: Placed) => p.y + p.h / 2;
  const attach = (p: Placed, side: "L" | "R", plan: Plan, end: "left" | "right", other: number) => {
    const key = `${p.node.id}:${side}`;
    sides.set(key, [...(sides.get(key) || []), { plan, end, other }]);
  };
  for (const plan of plans) {
    attach(plan.left, "R", plan, "left", centre(plan.right) + (plan.same ? 0 : (plan.right.col - plan.left.col) * 0.01));
    attach(plan.right, plan.same ? "R" : "L", plan, "right", centre(plan.left));
  }
  const port = new Map<Plan, { left: number; right: number }>();
  for (const [key, list] of sides) {
    const p = placed.get(key.slice(0, key.lastIndexOf(":")))!;
    list.sort((x, y) => compare(x.other, y.other));
    list.forEach((item, index) => {
      const inset = Math.min(12, p.h / 4);
      const y = list.length === 1 ? centre(p) : p.y + inset + ((p.h - inset * 2) * index) / (list.length - 1);
      const entry = port.get(item.plan) || { left: centre(item.plan.left), right: centre(item.plan.right) };
      entry[item.end] = y;
      port.set(item.plan, entry);
    });
  }

  // Short links take the central tracks first.
  plans.sort((x, y) => compare(Math.abs(x.right.col - x.left.col), Math.abs(y.right.col - y.left.col))
    || compare(x.link.verified ? 0 : 1, y.link.verified ? 0 : 1) || x.link.id.localeCompare(y.link.id));

  return plans.map((plan) => {
    const { left, right } = plan;
    const ports = port.get(plan)!;
    const start = { x: left.x + NODE_W, y: ports.left };
    let points: Pt[];
    let candidates: Pt[];
    if (plan.same) {
      const end = { x: right.x + NODE_W, y: ports.right };
      const x = takeChannel(left.col, start.y, end.y);
      points = [start, { x, y: start.y }, { x, y: end.y }, end];
      const mid = (start.y + end.y) / 2;
      candidates = [{ x: channelCentre(left.col), y: mid }, { x: channelCentre(left.col), y: mid - LABEL_H - 4 },
        { x: channelCentre(left.col), y: mid + LABEL_H + 4 }];
    } else {
      const end = { x: right.x, y: ports.right };
      if (right.col === left.col + 1) {
        if (Math.abs(start.y - end.y) < 1.5) {
          points = [start, end];
        } else {
          const x = takeChannel(left.col, start.y, end.y);
          points = [start, { x, y: start.y }, { x, y: end.y }, end];
        }
        const mid = (start.y + end.y) / 2;
        const span = Math.abs(start.y - end.y);
        candidates = [{ x: channelCentre(left.col), y: mid }];
        if (span > LABEL_H * 2.4) {
          candidates.push({ x: channelCentre(left.col), y: mid - span / 4 }, { x: channelCentre(left.col), y: mid + span / 4 });
        }
        candidates.push({ x: channelCentre(left.col), y: start.y - 12 }, { x: channelCentre(left.col), y: end.y + 12 });
      } else {
        // Travel along the free corridor closest to both ends.
        let best = 0, bestCost = Number.POSITIVE_INFINITY;
        corridors.forEach((strip, index) => {
          const y = (strip.y1 + strip.y2) / 2;
          const cost = Math.abs(start.y - y) + Math.abs(y - end.y) + (corridorUse.get(index)?.length || 0) * 6;
          if (cost < bestCost) { bestCost = cost; best = index; }
        });
        const x1Guess = channelCentre(left.col), x2Guess = channelCentre(right.col - 1);
        const y = takeCorridor(best, x1Guess, x2Guess);
        const x1 = takeChannel(left.col, start.y, y);
        const x2 = takeChannel(right.col - 1, y, end.y);
        points = [start, { x: x1, y: start.y }, { x: x1, y }, { x: x2, y }, { x: x2, y: end.y }, end];
        candidates = [0.5, 0.3, 0.7, 0.15, 0.85].map((t) => ({ x: x1 + (x2 - x1) * t, y }));
      }
    }
    if (plan.reversed) points = [...points].reverse();
    return { link: plan.link, d: roundedPath(points), points, candidates };
  });
}

/** Place link labels where they overlap neither cards nor each other; the rest stay hidden. */
export function placeLabels(layout: Layout, routes: Routed[], first: Set<string> | null): PlacedLabel[] {
  const boxes: { x1: number; y1: number; x2: number; y2: number }[] = [];
  for (const p of layout.placed.values()) boxes.push({ x1: p.x - 2, y1: p.y - 2, x2: p.x + NODE_W + 2, y2: p.y + p.h + 2 });
  for (const lane of layout.lanes) boxes.push({ x1: 14, y1: lane.y + 8, x2: 14 + lane.label.length * 7.4 + 120, y2: lane.y + 34 });
  const order = [...routes].sort((a, b) => compare(
    first && (first.has(a.link.from) && first.has(a.link.to)) ? 0 : 1,
    first && (first.has(b.link.from) && first.has(b.link.to)) ? 0 : 1,
  ) || compare(a.link.verified ? 0 : 1, b.link.verified ? 0 : 1));
  const labels: PlacedLabel[] = [];
  for (const route of order) {
    const text = linkLabel(route.link);
    const w = Math.round(text.length * 6.3 + 16);
    const spot = route.candidates.find((c) => {
      const box = { x1: c.x - w / 2 - 3, y1: c.y - LABEL_H / 2 - 3, x2: c.x + w / 2 + 3, y2: c.y + LABEL_H / 2 + 3 };
      return box.x1 > 0 && box.x2 < layout.width
        && !boxes.some((b) => b.x1 < box.x2 && box.x1 < b.x2 && b.y1 < box.y2 && box.y1 < b.y2);
    });
    if (!spot) continue;
    boxes.push({ x1: spot.x - w / 2, y1: spot.y - LABEL_H / 2, x2: spot.x + w / 2, y2: spot.y + LABEL_H / 2 });
    labels.push({ id: route.link.id, x: spot.x, y: spot.y, w, text });
  }
  return labels;
}

export const LABEL_HEIGHT = LABEL_H;

export function neighbours(links: GLink[], id: string) {
  const set = new Set([id]);
  links.forEach((link) => {
    if (link.from === id) set.add(link.to);
    if (link.to === id) set.add(link.from);
  });
  return set;
}
