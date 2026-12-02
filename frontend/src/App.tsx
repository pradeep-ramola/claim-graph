import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity, AlertTriangle, ArrowUpRight, CheckCircle2, ClipboardCopy, Download, FlaskConical, GitCompare, History,
  LoaderCircle, Play, X, RefreshCw, Rows3, Settings2, ShieldCheck, TextQuote, Trash2, Unplug, Waypoints,
} from "lucide-react";
import { ApiError, claimGraphApi, initialSettings, saveSettings } from "./api";
import { ClaimsView } from "./ClaimsView";
import { CompareRuns } from "./CompareRuns";
import { EvidenceMap, Selection } from "./EvidenceMap";
import { GLink, buildLinks, buildNodes, linkMeta, publisherOf, readable } from "./graphModel";
import { InvestigationProgress } from "./InvestigationProgress";
import { BriefPanel, LeftOutList, LinkDetail, NodeDetail, Timeline, formatDay, summaryMarkdown } from "./ReportViews";
import sample from "../../examples/demo-wire-story.json";
import type {
  ApiSettings, ClaimPosition, ClaimPreview, ClaimReview, ClaimReviewAbout, InvestigationInput, InvestigationJob, Report,
  ReportListItem, Review, ReviewVerdict,
} from "./types";

const positionLabel: Record<ClaimPosition, string> = { supports: "Reports it", disputes: "Disputes it", neutral: "Only mentions it" };

type Tab = "map" | "claims" | "timeline" | "evidence" | "trace";
type Connection = "checking" | "online" | "offline" | "unconfigured";

const usageLabels: Record<string, string> = {
  model_calls: "model calls", prompt_tokens: "prompt tokens", completion_tokens: "answer tokens",
  search_calls: "searches", extract_calls: "link reads", cache_hits: "cache hits",
  page_date_lookups: "page-date lookups", archive_lookups: "archive lookups",
};

function compactId(value: string) {
  return `${value.slice(0, 6)}…${value.slice(-4)}`;
}
function formatStamp(value: string) {
  return new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }).format(new Date(value));
}

function downloadReport(report: Report) {
  const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `claimgraph-${report.id}.json`;
  anchor.click();
  URL.revokeObjectURL(url);
}

export function App() {
  const [settings, setSettings] = useState<ApiSettings>(() => initialSettings());
  const [draftSettings, setDraftSettings] = useState<ApiSettings>(() => initialSettings());
  const [connection, setConnection] = useState<Connection>("checking");
  const [history, setHistory] = useState<ReportListItem[]>([]);
  const [report, setReport] = useState<Report | null>(null);
  const [selection, setSelection] = useState<Selection>(null);
  const [activePoint, setActivePoint] = useState<number | null>(null);
  const [activeTab, setActiveTab] = useState<Tab>("map");
  const [loading, setLoading] = useState(false);
  const [job, setJob] = useState<InvestigationJob | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  const [preview, setPreview] = useState<ClaimPreview | null>(null);
  const [reviews, setReviews] = useState<Review[]>([]);
  const [claimReviews, setClaimReviews] = useState<ClaimReview[]>([]);
  const [previousRuns, setPreviousRuns] = useState<Array<{ id: string; created_at: string }>>([]);
  const [compareWith, setCompareWith] = useState<Report | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [leftOutOpen, setLeftOutOpen] = useState(false);

  const [claim, setClaim] = useState("");
  const [context, setContext] = useState("");
  const [seedUrls, setSeedUrls] = useState("");
  const [approximateDate, setApproximateDate] = useState("");
  // Balanced defaults: 3 searches x up to 3 results fill 8 source slots, 3 link
  // follows chase originals, and 8 steps cover both with room for a recovery.
  const [maxSources, setMaxSources] = useState(8);
  const [maxSearches, setMaxSearches] = useState(4);
  const [maxExtractions, setMaxExtractions] = useState(3);
  const [maxSteps, setMaxSteps] = useState(8);
  const [maxSeconds, setMaxSeconds] = useState(120);

  const refreshConnection = useCallback(async (activeSettings = settings) => {
    setConnection("checking");
    try {
      const health = await claimGraphApi.health(activeSettings);
      setConnection(health.live_configured ? "online" : "unconfigured");
      try {
        setHistory((await claimGraphApi.reports(activeSettings)).items);
      } catch {
        setHistory([]);
      }
    } catch {
      setConnection("offline");
      setHistory([]);
    }
  }, [settings]);

  useEffect(() => { void refreshConnection(); }, [refreshConnection]);

  const connectionRef = useRef(connection);
  useEffect(() => { connectionRef.current = connection; }, [connection]);

  // Keep the status honest after the first check: if the API stops or comes back, say so.
  // Quiet checks every 10 seconds and on window focus; the full refresh runs only when it comes back.
  useEffect(() => {
    let cancelled = false;
    const check = async () => {
      try {
        const health = await claimGraphApi.health(settings);
        if (cancelled) return;
        if (connectionRef.current === "offline") {
          void refreshConnection();
        } else {
          setConnection(health.live_configured ? "online" : "unconfigured");
        }
      } catch {
        if (cancelled) return;
        setConnection("offline");
      }
    };
    const timer = window.setInterval(() => void check(), 10000);
    const onFocus = () => void check();
    window.addEventListener("focus", onFocus);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
      window.removeEventListener("focus", onFocus);
    };
  }, [settings, refreshConnection]);

  useEffect(() => {
    if (!loading) return;
    setElapsed(0);
    const timer = window.setInterval(() => setElapsed((value) => value + 1), 1000);
    return () => window.clearInterval(timer);
  }, [loading]);

  // Preview what the claim will search for, warnings about its wording, and earlier runs.
  useEffect(() => {
    const text = claim.trim();
    if (text.length < 10 || (connection !== "online" && connection !== "unconfigured")) {
      setPreview(null);
      return undefined;
    }
    const timer = window.setTimeout(() => {
      claimGraphApi.claimPreview(settings, text, context.trim(), approximateDate)
        .then(setPreview).catch(() => setPreview(null));
    }, 450);
    return () => window.clearTimeout(timer);
  }, [claim, context, approximateDate, settings, connection]);

  const nodes = useMemo(() => (report ? buildNodes(report) : []), [report]);
  const links = useMemo(() => (report ? buildLinks(report) : []), [report]);
  const focusIds = useMemo(() => {
    const point = activePoint !== null ? report?.brief.points[activePoint] : null;
    return point?.source_ids.length ? new Set(point.source_ids) : null;
  }, [activePoint, report]);

  function showReport(next: Report) {
    setReport(next);
    setSelection(null);
    setActivePoint(null);
    setActiveTab("map");
    setCompareWith(null);
    setLeftOutOpen(false);
    setReviews([]);
    setClaimReviews([]);
    setPreviousRuns([]);
    claimGraphApi.reviews(settings, next.id).then((result) => setReviews(result.items)).catch(() => setReviews([]));
    claimGraphApi.claimReviews(settings, next.id).then((result) => setClaimReviews(result.items)).catch(() => setClaimReviews([]));
    claimGraphApi.claimPreview(settings, next.claim)
      .then((result) => setPreviousRuns(result.previous.filter((item) => item.id !== next.id)))
      .catch(() => setPreviousRuns([]));
  }

  async function compareRun(id: string) {
    try {
      setCompareWith(await claimGraphApi.report(settings, id));
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "That earlier run could not be loaded.");
    }
  }

  async function review(link: GLink, verdict: ReviewVerdict, label?: string | null, note?: string) {
    if (!report) return;
    const saved = await claimGraphApi.addReview(settings, report.id, { source: link.from, target: link.to, verdict, label, note });
    setReviews((items) => [...items, saved]);
  }

  async function reviewClaim(url: string, about: ClaimReviewAbout, position: ClaimPosition | null) {
    if (!report) return;
    const saved = await claimGraphApi.addClaimReview(settings, report.id, { url, about, position });
    setClaimReviews((items) => [...items, saved]);
  }

  async function deleteCurrent() {
    if (!report || !window.confirm("Delete this report and any reviews of it? This cannot be undone.")) return;
    try {
      await claimGraphApi.deleteReport(settings, report.id);
      setHistory((items) => items.filter((item) => item.id !== report.id));
      setReport(null);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "The report could not be deleted.");
    }
  }

  async function cancelRun() {
    if (!job) return;
    setCancelling(true);
    try {
      setJob(await claimGraphApi.cancelJob(settings, job.id));
    } catch {
      setError("The investigation could not be stopped.");
      setCancelling(false);
    }
  }

  function applySettings(event: FormEvent) {
    event.preventDefault();
    const next = { ...draftSettings, baseUrl: draftSettings.baseUrl.replace(/\/$/, "") };
    saveSettings(next);
    setSettings(next);
    setError("");
    void refreshConnection(next);
  }

  async function run(payload: InvestigationInput) {
    setLoading(true);
    setJob(null);
    setReport(null);
    setError("");
    try {
      let currentJob = await claimGraphApi.startInvestigation(settings, payload);
      setJob(currentJob);
      currentJob = await claimGraphApi.followJob(settings, currentJob.id, setJob);
      if (currentJob.status === "cancelled") {
        setError(currentJob.error || "The investigation was stopped before it found anything.");
        return;
      }
      if (currentJob.status === "failed" || !currentJob.report) {
        throw new ApiError(currentJob.error || "The investigation ended without a report.");
      }
      showReport(currentJob.report);
      const recent = await claimGraphApi.reports(settings).catch(() => ({ items: [] }));
      setHistory(recent.items);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "The investigation could not be completed.");
    } finally {
      setLoading(false);
      setJob(null);
      setCancelling(false);
    }
  }

  function runInvestigation(event: FormEvent) {
    event.preventDefault();
    if (claim.trim().length < 10) {
      setError("Write the claim as one sentence of at least 10 characters.");
      return;
    }
    const urls = seedUrls.split(/\r?\n|,/).map((value) => value.trim()).filter(Boolean);
    try {
      urls.forEach((url) => {
        if (!["http:", "https:"].includes(new URL(url).protocol)) throw new Error();
      });
    } catch {
      setError("Seed URLs must start with http:// or https://, one per line.");
      return;
    }
    const limits: [number, number, number, string][] = [
      [maxSources, 2, 20, "Sources"], [maxSearches, 1, 5, "Searches"], [maxExtractions, 0, 10, "Link follows"],
      [maxSteps, 1, 20, "Agent steps"], [maxSeconds, 30, 180, "Time limit"],
    ];
    const bad = limits.find(([value, low, high]) => !Number.isFinite(value) || value < low || value > high);
    if (bad) {
      setError(`${bad[3]} must be between ${bad[1]} and ${bad[2]}.`);
      return;
    }
    void run({
      claim: claim.trim(), context: context.trim() || undefined, approximate_date: approximateDate || undefined,
      seed_urls: urls, mode: "live", max_sources: maxSources, max_searches: maxSearches,
      max_extractions: maxExtractions, max_steps: maxSteps, max_seconds: maxSeconds,
    });
  }

  function runSample() {
    void run({
      ...(sample as Pick<InvestigationInput, "claim" | "articles">),
      mode: "offline", max_sources: 8, max_searches: 1, max_extractions: 0, max_steps: 1, max_seconds: 30,
    });
  }

  async function openReport(id: string) {
    setLoading(true);
    setJob(null);
    setError("");
    try {
      showReport(await claimGraphApi.report(settings, id));
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "That report could not be loaded.");
    } finally {
      setLoading(false);
    }
  }

  async function copySummary() {
    if (!report) return;
    try {
      await navigator.clipboard.writeText(summaryMarkdown(report));
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setError("Clipboard access was blocked by the browser.");
    }
  }

  const apiReachable = connection === "online" || connection === "unconfigured";
  const statusText = connection === "online" ? "Live search ready"
    : connection === "unconfigured" ? "API online, provider keys missing"
      : connection === "checking" ? "Checking API" : "API not reachable";

  const selectedLink = selection?.type === "link" ? links.find((link) => link.id === selection.id) : undefined;
  const selectedNode = selection?.type === "node" ? nodes.find((node) => node.id === selection.id) : undefined;
  const bullsWarning = report?.warnings.find((warning) => warning.startsWith("BullsAI "));
  const searchWarning = report?.warnings.find((warning) => warning.startsWith("Tavily"));
  const verifiedLinks = links.filter((link) => link.verified);
  const signalLinks = links.filter((link) => !link.verified && (link.connections.length || link.differences.length));
  const unresolvedLinks = links.filter((link) => !link.verified && !link.connections.length && !link.differences.length);
  const visualTab = activeTab === "map" || activeTab === "timeline" || activeTab === "claims";
  const inspecting = Boolean(selectedLink || selectedNode);

  return (
    <div className="app-frame">
      <header className="topbar">
        <div className="brand">
          <svg width="30" height="30" viewBox="0 0 30 30" aria-hidden="true">
            <path d="M5 8 C 14 8, 14 15, 24 15 M5 22 C 14 22, 14 15, 24 15 M5 15 L24 15" fill="none" stroke="currentColor" strokeWidth="2" />
            <circle cx="5" cy="8" r="3" fill="#FF7AC0" /><circle cx="5" cy="15" r="3" fill="#62BFFF" /><circle cx="5" cy="22" r="3" fill="#FFC24B" />
            <circle cx="24.5" cy="15" r="4.5" fill="currentColor" />
          </svg>
          <span><strong>ClaimGraph</strong><small>Where a news claim really comes from</small></span>
        </div>
        <div className="topbar-actions">
          <button className={`status ${connection}`} onClick={() => void refreshConnection()} type="button" title="Check the connection again">
            {connection === "checking" ? <LoaderCircle className="spin" size={15} /> : connection === "online" ? <CheckCircle2 size={15} /> : <Unplug size={15} />}
            {statusText}
          </button>
          <details className="settings">
            <summary><Settings2 size={17} /> Connection</summary>
            <form className="settings-card" onSubmit={applySettings}>
              <label>API URL
                <input value={draftSettings.baseUrl} onChange={(event) => setDraftSettings({ ...draftSettings, baseUrl: event.target.value })}
                  placeholder="http://127.0.0.1:8000" inputMode="url" />
              </label>
              <label>Bearer token <span>optional</span>
                <input type="password" value={draftSettings.token} onChange={(event) => setDraftSettings({ ...draftSettings, token: event.target.value })}
                  placeholder="Kept for this browser session" autoComplete="off" />
              </label>
              <div className="settings-actions">
                <a href={`${settings.baseUrl}/docs`} target="_blank" rel="noreferrer">API docs <ArrowUpRight size={14} /></a>
                <button className="btn secondary" type="submit">Save and test</button>
              </div>
            </form>
          </details>
        </div>
      </header>

      <main className="workspace">
        <aside className="rail">
          <form onSubmit={runInvestigation} className="composer">
            <h1>Trace a claim</h1>
            <p className="composer-intro">Paste one specific claim. ClaimGraph finds who reported it, who copied whom, and how many separate accounts there really are.</p>
            <label className="field">Claim
              <textarea value={claim} onChange={(event) => setClaim(event.target.value)} rows={4}
                placeholder="Nvidia announced the Blackwell B200 GPU on March 18, 2024." maxLength={1500} required />
              <span className="field-meta"><span>Name who, what and when.</span><b>{claim.length}/1500</b></span>
              {!preview && claim.trim().endsWith("?") && <span className="hint"><AlertTriangle size={13} /> Rephrase the question as a statement, for example “Outlet X reported that…”.</span>}
            </label>
            {preview && (
              <div className="claim-preview" aria-live="polite">
                <p><b>Will look for</b> {preview.terms.slice(0, 8).map((term) => <span key={term} className="term">{term}</span>)}</p>
                {(preview.date || preview.period || preview.figures.length > 0) && (
                  <p>{preview.date && <><b>Date</b> {formatDay(preview.date)}{preview.past_event ? ", past event" : ""} </>}
                    {!preview.date && preview.period && <><b>Period</b> {preview.period} </>}
                    {preview.figures.length > 0 && <><b>Figures</b> {preview.figures.join(", ")}</>}</p>
                )}
                {preview.period && <p className="quiet">Results about an occasion before {preview.period} will be left out.</p>}
                {preview.warnings.map((warning) => <span key={warning} className="hint"><AlertTriangle size={13} /> {warning}</span>)}
                {preview.parts.length > 0 && (
                  <div className="parts"><span>Trace one part:</span>
                    {preview.parts.map((part) => <button key={part} type="button" onClick={() => setClaim(part)}>{part}</button>)}
                  </div>
                )}
                {preview.previous.length > 0 && (
                  <div className="parts"><span>Traced before:</span>
                    {preview.previous.slice(0, 3).map((item) => (
                      <button key={item.id} type="button" onClick={() => void openReport(item.id)}>{formatStamp(item.created_at)}</button>
                    ))}
                  </div>
                )}
              </div>
            )}
            <details className="more">
              <summary>Context, date and seed links</summary>
              <label className="field">Context
                <textarea value={context} onChange={(event) => setContext(event.target.value)} rows={2}
                  placeholder="Names or places that tell this story apart from others" maxLength={2000} />
              </label>
              <label className="field">Approximate date
                <input type="date" value={approximateDate} onChange={(event) => setApproximateDate(event.target.value)} />
              </label>
              <label className="field">Seed URLs <span>one per line</span>
                <textarea value={seedUrls} onChange={(event) => setSeedUrls(event.target.value)} rows={2} placeholder="https://example.com/original-statement" />
              </label>
              <div className="limits">
                <label>Sources <input type="number" min="2" max="20" value={maxSources} onChange={(e) => setMaxSources(Number(e.target.value))} /></label>
                <label>Searches <input type="number" min="1" max="5" value={maxSearches} onChange={(e) => setMaxSearches(Number(e.target.value))} /></label>
                <label>Link follows <input type="number" min="0" max="10" value={maxExtractions} onChange={(e) => setMaxExtractions(Number(e.target.value))} /></label>
                <label>Agent steps <input type="number" min="1" max="20" value={maxSteps} onChange={(e) => setMaxSteps(Number(e.target.value))} /></label>
                <label>Time limit (s) <input type="number" min="30" max="180" step="10" value={maxSeconds} onChange={(e) => setMaxSeconds(Number(e.target.value))} /></label>
              </div>
              {maxSteps < maxSearches + maxExtractions && <span className="hint"><AlertTriangle size={13} /> Agent steps are fewer than searches + link follows, so some of that budget can't be used.</span>}
              {maxSources > 3 * maxSearches + 2 && <span className="hint"><AlertTriangle size={13} /> Each search adds at most 3 sources; add searches or link follows to fill {maxSources} slots.</span>}
            </details>
            {error && <div className="form-error" role="alert"><AlertTriangle size={16} />{error}</div>}
            <button className="btn primary" type="submit" disabled={loading || connection !== "online"}>
              {loading ? <><LoaderCircle className="spin" size={17} /> Tracing · {elapsed}s</> : <><Play size={16} fill="currentColor" /> Trace this claim</>}
            </button>
            <button className="btn ghost" type="button" onClick={runSample} disabled={loading || !apiReachable}>
              <FlaskConical size={16} /> Run the sample story
            </button>
            {connection === "offline" && <p className="rail-help">Start the API with <code>uvicorn claimgraph.api:app</code>, then select the status button to check again.</p>}
            {connection === "unconfigured" && <p className="rail-help">Live search needs Tavily and BullsAI keys in <code>.env</code>. The sample story works without them.</p>}
          </form>

          <section className="history">
            <div className="history-head"><span><History size={15} /> Recent investigations</span>
              <button type="button" onClick={() => void refreshConnection()} aria-label="Refresh list"><RefreshCw size={14} /></button></div>
            {history.length === 0 ? <p className="quiet">Finished investigations are saved here.</p> : (
              <ol>{history.map((item) => (
                <li key={item.id}><button type="button" className={report?.id === item.id ? "current" : ""} onClick={() => void openReport(item.id)} title={item.claim}>
                  <b>{item.claim}</b><small>{formatStamp(item.created_at)}</small>
                </button></li>
              ))}</ol>
            )}
          </section>
        </aside>

        <section className="stage">
          {loading && <InvestigationProgress job={job} elapsed={elapsed} sourceLimit={job?.claim === sample.claim ? sample.articles.length : maxSources}
            onCancel={job && (job.status === "queued" || job.status === "running") ? () => void cancelRun() : undefined}
            cancelling={cancelling || Boolean(job?.cancel_requested)} />}

          {!loading && !report && (
            <div className="welcome">
              <svg className="welcome-art" viewBox="0 0 420 180" aria-hidden="true">
                {[30, 62, 94, 126, 158].map((y, i) => (
                  <path key={y} d={`M 40 ${y} C 190 ${y}, 220 ${i < 4 ? 70 : 140}, 330 ${i < 4 ? 70 : 140}`} stroke={i < 4 ? "#FF7AC0" : "#62BFFF"} />
                ))}
                {[30, 62, 94, 126, 158].map((y) => <circle key={y} cx="40" cy={y} r="6" />)}
                <circle cx="340" cy="70" r="16" className="knot" /><circle cx="340" cy="140" r="10" className="knot alt" />
              </svg>
              <h2>Five headlines can be one story.</h2>
              <p>When a claim shows up everywhere, the count tells you little. ClaimGraph reads each article, follows its links and credits, spots copied passages, and shows how many separate accounts are behind the coverage.</p>
              <div className="welcome-actions">
                <button className="btn primary" type="button" onClick={runSample} disabled={!apiReachable}><FlaskConical size={16} /> See it on a sample story</button>
                <span>or write a claim on the left</span>
              </div>
              <ul className="welcome-keys">
                <li><i style={{ background: linkMeta.shared_passage.color }} />Copied passages, quoted word for word</li>
                <li><i style={{ background: linkMeta.cites_link.color }} />Links in the article body</li>
                <li><i style={{ background: linkMeta.credits_outlet.color }} />Credits like “according to Reuters”</li>
              </ul>
            </div>
          )}

          {!loading && report && (
            <div className="report">
              <header className="report-head">
                <div>
                  <p className="report-meta">{report.mode === "offline" ? "Sample run, supplied articles" : "Live web investigation"} · {compactId(report.id)}</p>
                  <h1 className="claim">{report.claim}</h1>
                  {report.checked_claim && <p className="checked-as">Checked as: “{report.checked_claim}”</p>}
                </div>
                <div className="report-actions">
                  <button type="button" className="btn secondary" onClick={() => void copySummary()}><ClipboardCopy size={15} /> {copied ? "Copied" : "Copy summary"}</button>
                  <button type="button" className="btn secondary" onClick={() => downloadReport(report)}><Download size={15} /> Export JSON</button>
                  <button type="button" className="btn secondary icon-only" onClick={() => void deleteCurrent()} aria-label="Delete this report" title="Delete this report"><Trash2 size={15} /></button>
                </div>
              </header>
              {previousRuns.length > 0 && (
                <div className="earlier-runs">
                  <GitCompare size={15} aria-hidden="true" />
                  <span>This claim was traced {previousRuns.length === 1 ? "once" : `${previousRuns.length} times`} before.</span>
                  {previousRuns.slice(0, 3).map((item) => (
                    <button key={item.id} type="button" onClick={() => void compareRun(item.id)}>Compare with {formatStamp(item.created_at)}</button>
                  ))}
                </div>
              )}
              {compareWith && <CompareRuns current={report} other={compareWith} onClose={() => setCompareWith(null)} />}

              <BriefPanel report={report} activePoint={activePoint} onPoint={(index) => { setActivePoint(index); setSelection(null); setActiveTab((tab) => (tab === "map" || tab === "timeline" ? tab : "map")); }} />

              {report.stop_reason === "cancelled" && (
                <div className="notice" role="status"><AlertTriangle size={17} aria-hidden="true" />
                  <p><b>This investigation was stopped early.</b> It shows the evidence gathered up to that point.</p>
                </div>
              )}
              {report.stop_reason === "time_budget" && (
                <div className="notice" role="status"><AlertTriangle size={17} aria-hidden="true" />
                  <p><b>This investigation reached its time limit.</b> It shows the evidence gathered by then. Searches it
                    did not run and comparisons it did not reach are not in the report, so rerun with a longer limit
                    for a fuller answer.</p>
                </div>
              )}
              {searchWarning && (
                <div className="notice" role="status"><Unplug size={17} aria-hidden="true" />
                  <p><b>Web search failed during this investigation.</b> The report may be missing coverage that exists,
                    so an empty result is not evidence that nothing reports the claim. <small>{searchWarning}</small></p>
                </div>
              )}
              {bullsWarning && (
                <div className="notice" role="status"><Unplug size={17} aria-hidden="true" />
                  <p><b>The relationship classifier did not run.</b> Links, credits and copied text were still checked, but updates, contradictions and independence need BullsAI. <small>{bullsWarning}</small></p>
                </div>
              )}

              <div className="claim-answer">
                <div>
                  <h3>{report.answer.headline}</h3>
                  {report.answer.evidence.length ? report.answer.evidence.slice(0, 2).map((item) => {
                    const source = report.sources.find((candidate) => candidate.id === item.source_id);
                    const title = source && readable(source.title) !== readable(item.quote) ? readable(source.title) : "";
                    return (
                      <blockquote key={item.source_id}>
                        {source?.claim_position && <span className={`position-tag position-${source.claim_position}`}>{positionLabel[source.claim_position]}</span>}
                        <mark>“{readable(item.quote)}”</mark>
                        <cite>{publisherOf(source?.url)}{title ? ` · ${title}` : ""}</cite>
                      </blockquote>
                    );
                  }) : <p>{report.answer.explanation}</p>}
                  {report.answer.status === "disputed" && report.answer.evidence.length > 0 && <p className="answer-note">{report.answer.explanation}</p>}
                </div>
                <dl>
                  <div><dt>Sources read</dt><dd>{report.sources.length}</dd></div>
                  {(report.brief.off_claim_count ?? 0) > 0 && <div><dt>About the claim</dt><dd>{report.sources.length - (report.brief.off_claim_count ?? 0)}</dd></div>}
                  <div><dt>Connections</dt><dd>{links.filter((link) => link.style !== "unclear").length}</dd></div>
                  {report.brief.claim_found !== false && <div><dt>Earliest dated</dt><dd>{formatDay(report.sources.find((source) => source.id === report.earliest_available)?.published_at)}</dd></div>}
                  <div><dt>Left out</dt><dd>{report.discarded_sources.length > 0 ? (
                    <button type="button" className="stat-button" title="Show what was left out and why"
                      onClick={() => { setActiveTab("evidence"); setSelection(null); setLeftOutOpen(true); }}>{report.discarded_sources.length}</button>
                  ) : 0}</dd></div>
                </dl>
              </div>

              <div className="tabs" role="tablist" aria-label="Report views">
                <button role="tab" aria-selected={activeTab === "map"} onClick={() => { setActiveTab("map"); setSelection(null); }}><Waypoints size={16} /> Map</button>
                <button role="tab" aria-selected={activeTab === "claims"} onClick={() => { setActiveTab("claims"); setSelection(null); }}><TextQuote size={16} /> Claims <em>{report.statements?.length ?? 0}</em></button>
                <button role="tab" aria-selected={activeTab === "timeline"} onClick={() => { setActiveTab("timeline"); setSelection(null); }}><Rows3 size={16} /> Timeline</button>
                <button role="tab" aria-selected={activeTab === "evidence"} onClick={() => setActiveTab("evidence")}><ShieldCheck size={16} /> Evidence <em>{verifiedLinks.length + signalLinks.length}</em></button>
                <button role="tab" aria-selected={activeTab === "trace"} onClick={() => setActiveTab("trace")}><Activity size={16} /> Agent steps <em>{report.trace.length}</em></button>
              </div>

              {visualTab && nodes.length === 0 && (
                <div className="nothing-found">
                  <p><b>No result about this claim was kept.</b> {report.discarded_sources.length
                    ? "These are the results ClaimGraph read and why each was left out."
                    : searchWarning ? "Web search failed, so nothing was read." : "The searches returned nothing that could be read."}</p>
                  {report.discarded_sources.length > 0 && <LeftOutList discarded={report.discarded_sources} reviews={claimReviews} onReview={reviewClaim} />}
                </div>
              )}

              {visualTab && nodes.length > 0 && (
                <div className={`map-view ${activeTab === "claims" ? "claims-mode" : ""} ${inspecting ? "inspecting" : ""}`}>
                  {activeTab === "map" ? (
                    <EvidenceMap nodes={nodes} links={links} trails={report.trails} earliestId={report.earliest_available}
                      selection={selection} focusIds={focusIds} onSelect={setSelection} />
                  ) : activeTab === "claims" ? (
                    <ClaimsView report={report} nodes={nodes} links={links} selection={selection} onSelect={setSelection} />
                  ) : (
                    <Timeline report={report} nodes={nodes} links={links} onSelectNode={(id) => setSelection({ type: "node", id })} />
                  )}
                  {inspecting && (
                    <aside className="inspector" aria-live="polite">
                      <button type="button" className="inspector-close" onClick={() => setSelection(null)} aria-label="Close details"><X size={16} /></button>
                      {selectedLink ? <LinkDetail report={report} link={selectedLink} reviews={reviews} onReview={review} />
                        : selectedNode && <NodeDetail report={report} node={selectedNode} links={links} onSelectLink={(id) => setSelection({ type: "link", id })}
                          claimReviews={claimReviews} onClaimReview={reviewClaim} />}
                    </aside>
                  )}
                </div>
              )}

              {activeTab === "evidence" && (
                <div className="evidence">
                  {verifiedLinks.length > 0 && <h3 className="group-title">Classified relationships</h3>}
                  {verifiedLinks.map((link) => <LinkDetail key={link.id} report={report} link={link} reviews={reviews} onReview={review} />)}
                  {signalLinks.length > 0 && <h3 className="group-title">Text signals</h3>}
                  {signalLinks.map((link) => <LinkDetail key={link.id} report={report} link={link} reviews={reviews} onReview={review} />)}
                  {verifiedLinks.length + signalLinks.length === 0 && <p className="quiet">No relationship between these sources could be backed by quoted text.</p>}
                  {unresolvedLinks.length > 0 && (
                    <details className="unresolved">
                      <summary>{unresolvedLinks.length} comparison{unresolvedLinks.length === 1 ? "" : "s"} left unresolved</summary>
                      {unresolvedLinks.map((link) => <LinkDetail key={link.id} report={report} link={link} />)}
                    </details>
                  )}
                  {report.discarded_sources.length > 0 && (
                    <details className="unresolved" open={leftOutOpen} onToggle={(event) => setLeftOutOpen(event.currentTarget.open)}>
                      <summary>{report.discarded_sources.length} result{report.discarded_sources.length === 1 ? "" : "s"} left out</summary>
                      <LeftOutList discarded={report.discarded_sources} reviews={claimReviews} onReview={reviewClaim} />
                    </details>
                  )}
                  {report.warnings.length > 0 && (
                    <details className="unresolved">
                      <summary>{report.warnings.length} investigation note{report.warnings.length === 1 ? "" : "s"}</summary>
                      <ul className="notes">{report.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>
                    </details>
                  )}
                </div>
              )}

              {activeTab === "trace" && report.usage && Object.values(report.usage).some(Boolean) && (
                <p className="usage-strip">
                  {report.trace.length > 1 && <span><b>{Math.round((new Date(report.trace[report.trace.length - 1].timestamp).getTime() - new Date(report.trace[0].timestamp).getTime()) / 1000)}</b> seconds</span>}
                  {Object.entries(report.usage).filter(([, value]) => value > 0).map(([key, value]) => (
                    <span key={key}><b>{value.toLocaleString()}</b> {usageLabels[key] || key.replaceAll("_", " ")}</span>
                  ))}
                </p>
              )}
              {activeTab === "trace" && (
                <ol className="trace">
                  {report.trace.map((event, index) => (
                    <li key={`${event.action}-${index}`} className={`act-${event.action}`}>
                      <span className="seq">{event.sequence || index + 1}</span>
                      <div>
                        <b>{event.action.replaceAll("_", " ")}</b>
                        {event.state && <small>{event.state} to {event.next_state}</small>}
                        <p>{event.detail}</p>
                      </div>
                    </li>
                  ))}
                </ol>
              )}
            </div>
          )}
        </section>
      </main>
    </div>
  );
}
