import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity, AlertTriangle, ArrowUpRight, CheckCircle2, Clock3, Download, FileSearch2,
  Gauge, GitBranch, History, LoaderCircle, Network, Play, RefreshCw, Settings2,
  ShieldCheck, Sparkles, Unplug,
} from "lucide-react";
import { ApiError, claimGraphApi, initialSettings, saveSettings } from "./api";
import { InvestigationProgress } from "./InvestigationProgress";
import { LineageGraph } from "./LineageGraph";
import type { ApiSettings, ClaimAnswer, Edge, Finding, InvestigationInput, InvestigationJob, Lineage, Relation, Report, ReportListItem, Source } from "./types";

type Tab = "graph" | "evidence" | "trace";
type Connection = "checking" | "online" | "offline" | "unconfigured";

const relationLabels: Record<Relation, string> = {
  dependent: "Dependent",
  independent: "Independent",
  update: "Update",
  contradiction: "Contradiction",
  unclear: "Unclear",
};

function formatDate(value: string | null | undefined) {
  if (!value) return "Not established";
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(new Date(value));
}
function formatPublicationDate(value: string | null | undefined) {
  if (!value) return "Not supplied by retrieved source";
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(new Date(value));
}
function compactId(value: string) {
  return `${value.slice(0, 8)}…${value.slice(-4)}`;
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
  const [liveConfigured, setLiveConfigured] = useState(false);
  const [history, setHistory] = useState<ReportListItem[]>([]);
  const [report, setReport] = useState<Report | null>(null);
  const [selectedEdge, setSelectedEdge] = useState<Edge | null>(null);
  const [selectedSource, setSelectedSource] = useState<Source | null>(null);
  const [activeTab, setActiveTab] = useState<Tab>("graph");
  const [loading, setLoading] = useState(false);
  const [job, setJob] = useState<InvestigationJob | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [error, setError] = useState("");

  const [claim, setClaim] = useState("");
  const [context, setContext] = useState("");
  const [seedUrls, setSeedUrls] = useState("");
  const [approximateDate, setApproximateDate] = useState("");
  const [maxSources, setMaxSources] = useState(5);
  const [maxSearches, setMaxSearches] = useState(2);
  const [maxExtractions, setMaxExtractions] = useState(2);
  const [maxSteps, setMaxSteps] = useState(6);

  const refreshConnection = useCallback(async (activeSettings = settings) => {
    setConnection("checking");
    try {
      const health = await claimGraphApi.health(activeSettings);
      setLiveConfigured(health.live_configured);
      setConnection(health.live_configured ? "online" : "unconfigured");
      try {
        const recent = await claimGraphApi.reports(activeSettings);
        setHistory(recent.items);
      } catch {
        setHistory([]);
      }
    } catch {
      setConnection("offline");
      setLiveConfigured(false);
      setHistory([]);
    }
  }, [settings]);

  useEffect(() => { void refreshConnection(); }, [refreshConnection]);

  useEffect(() => {
    if (!loading) return;
    setElapsed(0);
    const timer = window.setInterval(() => setElapsed((value) => value + 1), 1000);
    return () => window.clearInterval(timer);
  }, [loading]);

  const relationCounts = useMemo(() => {
    const counts = { dependent: 0, independent: 0, update: 0, contradiction: 0, unclear: 0 };
    report?.edges.forEach((edge) => { counts[edge.relation] += 1; });
    return counts;
  }, [report]);

  function applySettings(event: FormEvent) {
    event.preventDefault();
    const next = { ...draftSettings, baseUrl: draftSettings.baseUrl.replace(/\/$/, "") };
    saveSettings(next);
    setSettings(next);
    setError("");
    void refreshConnection(next);
  }

  async function runInvestigation(event: FormEvent) {
    event.preventDefault();
    setError("");
    if (claim.trim().length < 10) {
      setError("Enter a specific claim with at least 10 characters.");
      return;
    }

    const urls = seedUrls.split(/\r?\n|,/).map((value) => value.trim()).filter(Boolean);
    try {
      urls.forEach((url) => {
        const parsed = new URL(url);
        if (!['http:', 'https:'].includes(parsed.protocol)) throw new Error();
      });
    } catch {
      setError("Seed URLs must be complete http:// or https:// addresses, one per line.");
      return;
    }

    const payload: InvestigationInput = {
      claim: claim.trim(),
      context: context.trim() || undefined,
      approximate_date: approximateDate || undefined,
      seed_urls: urls,
      mode: "live",
      max_sources: maxSources,
      max_searches: maxSearches,
      max_extractions: maxExtractions,
      max_steps: maxSteps,
      max_seconds: 120,
    };

    setLoading(true);
    setJob(null);
    setReport(null);
    setSelectedEdge(null);
    setSelectedSource(null);
    try {
      let currentJob = await claimGraphApi.startInvestigation(settings, payload);
      setJob(currentJob);
      while (currentJob.status === "queued" || currentJob.status === "running") {
        await new Promise((resolve) => window.setTimeout(resolve, 700));
        currentJob = await claimGraphApi.investigationJob(settings, currentJob.id);
        setJob(currentJob);
      }
      if (currentJob.status === "failed" || !currentJob.report) {
        throw new ApiError(currentJob.error || "The investigation ended without a report.");
      }
      const nextReport = currentJob.report;
      setReport(nextReport);
      setSelectedEdge(nextReport.edges[0] || null);
      setSelectedSource(nextReport.sources[0] || null);
      setActiveTab("graph");
      const recent = await claimGraphApi.reports(settings).catch(() => ({ items: [] }));
      setHistory(recent.items);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "The investigation could not be completed.");
    } finally {
      setLoading(false);
      setJob(null);
    }
  }

  async function openReport(id: string) {
    setLoading(true);
    setJob(null);
    setError("");
    try {
      const nextReport = await claimGraphApi.report(settings, id);
      setReport(nextReport);
      setSelectedEdge(nextReport.edges[0] || null);
      setSelectedSource(nextReport.sources[0] || null);
      setActiveTab("graph");
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "That report could not be loaded.");
    } finally {
      setLoading(false);
    }
  }

  const statusText = connection === "online" ? "API online · credentials present"
    : connection === "unconfigured" ? "API online · providers missing"
      : connection === "checking" ? "Checking API" : "API unreachable";
  const earliestSource = report?.sources.find((source) => source.id === report.earliest_available);

  return (
    <div className="app-frame">
      <header className="topbar">
        <div className="brand-lockup">
          <div className="brand-mark" aria-hidden="true"><span /><span /><span /></div>
          <div><strong>ClaimGraph</strong><small>Provenance workbench</small></div>
        </div>
        <div className="topbar-actions">
          <button className={`connection-pill ${connection}`} onClick={() => void refreshConnection()} type="button">
            {connection === "checking" ? <LoaderCircle className="spin" size={15} />
              : connection === "online" ? <CheckCircle2 size={15} /> : <Unplug size={15} />}
            {statusText}
          </button>
          <details className="settings-menu">
            <summary aria-label="API settings"><Settings2 size={18} /> API settings</summary>
            <form className="settings-card" onSubmit={applySettings}>
              <div className="eyebrow">Connection</div>
              <label>ClaimGraph API URL
                <input value={draftSettings.baseUrl} onChange={(event) => setDraftSettings({ ...draftSettings, baseUrl: event.target.value })}
                  placeholder="http://127.0.0.1:8000" inputMode="url" />
              </label>
              <label>Bearer token <span>optional</span>
                <input type="password" value={draftSettings.token} onChange={(event) => setDraftSettings({ ...draftSettings, token: event.target.value })}
                  placeholder="Stored for this browser session" autoComplete="off" />
              </label>
              <div className="settings-actions">
                <a href={`${settings.baseUrl}/docs`} target="_blank" rel="noreferrer">API docs <ArrowUpRight size={14} /></a>
                <button className="button secondary" type="submit">Apply & test</button>
              </div>
            </form>
          </details>
        </div>
      </header>

      <main className="workspace">
        <aside className="control-rail">
          <section className="composer-panel">
            <div className="eyebrow"><Sparkles size={14} /> New investigation</div>
            <h1>Trace a claim to its evidence.</h1>
            <p>Enter one precise, checkable news claim. ClaimGraph will choose searches, inspect sources, follow observed links, and preserve uncertainty.</p>

            <form onSubmit={runInvestigation} className="investigation-form">
              <label className="claim-field">Claim
                <textarea value={claim} onChange={(event) => setClaim(event.target.value)} rows={5}
                  placeholder="e.g. Democrats are favored to win control of the U.S. House in the 2026 midterm elections."
                  maxLength={1500} required />
                <span className="field-meta"><span>Be specific about actor, event, and time.</span><b>{claim.length}/1500</b></span>
                {claim.trim().endsWith("?") && <span className="claim-guidance"><AlertTriangle size={13} /> Questions work better as specific claims—for example, “Outlet X reported that…”</span>}
              </label>

              <label>Context <span>optional</span>
                <textarea value={context} onChange={(event) => setContext(event.target.value)} rows={2}
                  placeholder="Names, location, or wording that disambiguates the claim" maxLength={2000} />
              </label>

              <div className="form-pair">
                <label>Approximate date <span>optional</span>
                  <input type="date" value={approximateDate} onChange={(event) => setApproximateDate(event.target.value)} />
                </label>
                <div className="mode-field"><span>Mode</span><b><Activity size={14} /> Live web</b></div>
              </div>

              <label>Seed URLs <span>optional · one per line</span>
                <textarea value={seedUrls} onChange={(event) => setSeedUrls(event.target.value)} rows={2}
                  placeholder="https://example.com/source" />
              </label>

              <details className="advanced-controls">
                <summary>Investigation limits</summary>
                <div className="limit-grid">
                  <label>Sources <input type="number" min="2" max="20" value={maxSources} onChange={(e) => setMaxSources(Number(e.target.value))} /></label>
                  <label>Searches <input type="number" min="1" max="5" value={maxSearches} onChange={(e) => setMaxSearches(Number(e.target.value))} /></label>
                  <label>Extractions <input type="number" min="0" max="10" value={maxExtractions} onChange={(e) => setMaxExtractions(Number(e.target.value))} /></label>
                  <label>Agent steps <input type="number" min="1" max="20" value={maxSteps} onChange={(e) => setMaxSteps(Number(e.target.value))} /></label>
                </div>
              </details>

              {error && <div className="form-error" role="alert"><AlertTriangle size={17} />{error}</div>}
              <button className="button primary run-button" type="submit" disabled={loading || connection !== "online" || !liveConfigured}>
                {loading ? <><LoaderCircle className="spin" size={18} /> Investigating · {elapsed}s</>
                  : <><Play size={17} fill="currentColor" /> Start investigation</>}
              </button>
              {connection !== "online" && <p className="connection-help">Start the API and configure live providers before investigating.</p>}
            </form>
          </section>

          <section className="history-panel">
            <div className="section-heading"><span><History size={16} /> Recent reports</span><button type="button" onClick={() => void refreshConnection()} aria-label="Refresh reports"><RefreshCw size={15} /></button></div>
            {history.length === 0 ? <p className="quiet-empty">Completed investigations will appear here.</p> : (
              <ol className="history-list">
                {history.map((item) => (
                  <li key={item.id}><button type="button" onClick={() => void openReport(item.id)} title={item.claim}>
                    <GitBranch size={15} /><span><b>{item.claim}</b><small>{formatDate(item.created_at)} · {compactId(item.id)}</small></span>
                  </button></li>
                ))}
              </ol>
            )}
          </section>
        </aside>

        <section className="report-stage">
          {loading && (
            <InvestigationProgress job={job} elapsed={elapsed} sourceLimit={maxSources} />
          )}

          {!loading && !report && (
            <div className="empty-stage">
              <div className="empty-graph" aria-hidden="true"><i /><i /><i /><span /><span /></div>
              <div className="eyebrow">No investigation selected</div>
              <h2>Every repeated claim has a trail.</h2>
              <p>Start with a claim or open a recent report. The workbench will show observed sources, directional relationships, verified evidence, warnings, and the agent’s complete decision trace.</p>
              <div className="principle-row">
                <span><ShieldCheck size={16} /> Evidence before certainty</span>
                <span><Network size={16} /> Lineage before article count</span>
                <span><Gauge size={16} /> Bounded by design</span>
              </div>
            </div>
          )}

          {!loading && report && (
            <div className="report-view">
              <header className="report-header">
                <div><div className="eyebrow">Investigation {compactId(report.id)}</div><h2>{report.claim}</h2></div>
                <button type="button" className="button secondary" onClick={() => downloadReport(report)}><Download size={16} /> Export JSON</button>
              </header>

              <AnswerPanel answer={report.answer} sources={report.sources} />

              <FindingPanel finding={report.finding} discardedCount={report.discarded_sources.length} />

              <ProviderNotice warnings={report.warnings} />

              <div className="metric-strip">
                <div><FileSearch2 size={17} /><span><b>{report.sources.length}</b><small>sources inspected</small></span></div>
                <div><GitBranch size={17} /><span><b>{report.edges.length}</b><small>relationships</small></span></div>
                <div><AlertTriangle size={17} /><span><b>{report.unresolved_sources.length}</b><small>unresolved sources</small></span></div>
                <div><Clock3 size={17} /><span><b>{earliestSource ? formatPublicationDate(earliestSource.published_at) : "Not available"}</b><small>earliest publication date</small></span></div>
                <div><Gauge size={17} /><span><b>{report.stop_reason.replaceAll("_", " ")}</b><small>stop reason</small></span></div>
              </div>

              {report.warnings.length > 0 && (
                <details className="warning-stack">
                  <summary><AlertTriangle size={16} /> {report.warnings.length} investigation note{report.warnings.length === 1 ? "" : "s"}</summary>
                  <ul>{report.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>
                </details>
              )}

              <div className="report-tabs" role="tablist" aria-label="Report sections">
                <button role="tab" aria-selected={activeTab === "graph"} onClick={() => setActiveTab("graph")}><Network size={16} /> Lineage</button>
                <button role="tab" aria-selected={activeTab === "evidence"} onClick={() => setActiveTab("evidence")}><ShieldCheck size={16} /> Evidence <em>{report.edges.length}</em></button>
                <button role="tab" aria-selected={activeTab === "trace"} onClick={() => setActiveTab("trace")}><Activity size={16} /> Agent trace <em>{report.trace.length}</em></button>
              </div>

              {activeTab === "graph" && (
                <div className="graph-view">
                  <LineageGraph sources={report.sources} edges={report.edges} lineages={report.lineages} earliestId={report.earliest_available}
                    selectedEdge={selectedEdge} selectedSource={selectedSource}
                    onSelectEdge={(edge) => { setSelectedEdge(edge); setSelectedSource(null); }}
                    onSelectSource={(source) => { setSelectedSource(source); setSelectedEdge(null); }} />
                  <aside className="inspector-panel">
                    {selectedEdge ? <EdgeInspector edge={selectedEdge} sources={report.sources} lineages={report.lineages} />
                      : selectedSource ? <SourceInspector source={selectedSource} lineages={report.lineages} earliest={selectedSource.id === report.earliest_available} />
                        : <p>Select a source or relationship to inspect it.</p>}
                  </aside>
                </div>
              )}

              {activeTab === "evidence" && (
                <div className="evidence-list">
                  <div className="relation-summary">
                    {(Object.keys(relationCounts) as Relation[]).map((relation) => (
                      <span key={relation} className={`relation ${relation}`}><b>{relationCounts[relation]}</b>{relationLabels[relation]}</span>
                    ))}
                  </div>
                  {report.edges.map((edge, index) => <EdgeInspector key={`${edge.source}-${edge.target}-${index}`} edge={edge} sources={report.sources} lineages={report.lineages} expanded />)}
                </div>
              )}

              {activeTab === "trace" && (
                <ol className="trace-list">
                  {report.trace.map((event, index) => (
                    <li key={`${event.action}-${index}`}><span>{event.sequence || index + 1}</span><div>
                      <b>{event.action.replaceAll("_", " ")}</b>
                      {event.state && <small>{event.state} → {event.next_state} · {new Date(event.timestamp).toLocaleTimeString()}</small>}
                      <p>{event.detail}</p>
                    </div></li>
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

function sourceContext(sourceId: string, sources: Source[], lineages: Lineage[]) {
  const source = sources.find((item) => item.id === sourceId);
  const lineage = lineages.find((item) => item.source_ids.includes(sourceId));
  const ordinal = lineage ? lineage.source_ids.indexOf(sourceId) + 1 : sources.findIndex((item) => item.id === sourceId) + 1;
  return { source, lineage, label: `Source ${Math.max(ordinal, 1)}` };
}

function EdgeInspector({ edge, sources, lineages, expanded = false }: { edge: Edge; sources: Source[]; lineages: Lineage[]; expanded?: boolean }) {
  const source = sources.find((item) => item.id === edge.source);
  const target = sources.find((item) => item.id === edge.target);
  const sourceLabel = sourceContext(edge.source, sources, lineages).label;
  const targetLabel = sourceContext(edge.target, sources, lineages).label;
  return (
    <article className={`edge-inspector ${expanded ? "expanded" : ""}`}>
      <div className="inspector-heading"><span className={`relation ${edge.relation}`}>{relationLabels[edge.relation]}</span><small>{sourceLabel} → {targetLabel}</small></div>
      <h3>{source?.title || edge.source} <span>to</span> {target?.title || edge.target}</h3>
      <p>{edge.rationale}</p>
      {edge.evidence.length > 0 ? <div className="quote-stack">{edge.evidence.map((item, index) => (
        <blockquote key={`${item.source_id}-${index}`}><b>{sourceContext(item.source_id, sources, lineages).label}</b>“{item.quote}”</blockquote>
      ))}</div> : <div className="no-evidence"><ShieldCheck size={15} /> No verified quotation attached to this relationship.</div>}
    </article>
  );
}
function AnswerPanel({ answer, sources }: { answer: ClaimAnswer; sources: Source[] }) {
  return (
    <section className={`answer-panel ${answer.status}`} aria-labelledby="answer-heading">
      <div className="eyebrow"><FileSearch2 size={14} /> Evidence answer</div>
      <h3 id="answer-heading">{answer.headline}</h3>
      <p>{answer.explanation}</p>
      {answer.evidence.map((item, index) => {
        const source = sources.find((candidate) => candidate.id === item.source_id);
        return <blockquote key={`${item.source_id}-${index}`}><span>“{item.quote}”</span><cite>{source?.title || item.source_id}</cite></blockquote>;
      })}
    </section>
  );
}
function FindingPanel({ finding, discardedCount }: { finding: Finding; discardedCount: number }) {
  const icon = finding.status === "lineage_identified" ? <GitBranch size={20} />
    : finding.status === "conflicting_reporting" ? <AlertTriangle size={20} />
      : <ShieldCheck size={20} />;
  return (
    <section className={`finding-panel ${finding.status}`} aria-labelledby="finding-heading">
      <div className="finding-icon" aria-hidden="true">{icon}</div>
      <div>
        <div className="eyebrow">Investigation finding</div>
        <h3 id="finding-heading">{finding.headline}</h3>
        <p>{finding.explanation}</p>
        <div className="finding-facts">
          <span><b>{finding.verified_relationships}</b> verified relationships</span>
          <span><b>{finding.unresolved_relationships}</b> unresolved comparisons</span>
          <span><b>{finding.primary_sources}</b> primary-source candidates</span>
          {discardedCount > 0 && <span><b>{discardedCount}</b> off-topic results excluded</span>}
          {finding.sensitive_claim && <span className="sensitive-flag">Human review required</span>}
        </div>
      </div>
    </section>
  );
}
function ProviderNotice({ warnings }: { warnings: string[] }) {
  const bullsWarning = warnings.find((warning) => warning.startsWith("BullsAI "));
  if (!bullsWarning) return null;
  return (
    <section className="provider-notice" role="status">
      <Unplug size={18} aria-hidden="true" />
      <div><b>Relationship analysis ran in degraded mode</b><p>Tavily retrieval completed, but BullsAI could not classify source relationships. Nodes are still useful evidence; unresolved edges are not verified lineage.</p><small>{bullsWarning}</small></div>
    </section>
  );
}
function SourceInspector({ source, lineages, earliest }: { source: Source; lineages: Lineage[]; earliest: boolean }) {
  const context = sourceContext(source.id, [source], lineages);
  return (
    <article className="source-inspector">
      <div className="inspector-heading"><span className="source-token">{context.label.replace("Source ", "")}</span><div className="source-lineage"><b>{context.lineage?.name || "Unassigned lineage"}</b>{earliest && <small>Earliest dated source</small>}</div></div>
      <h3>{source.title}</h3>
      <dl><div><dt>Source type</dt><dd className="capitalize">{source.source_kind}</dd></div><div><dt>Published</dt><dd>{formatPublicationDate(source.published_at)}</dd></div><div><dt>Author</dt><dd>{source.author || "Not available"}</dd></div><div><dt>Claim match</dt><dd>{Math.round(source.relevance_score * 100)}%</dd></div><div><dt>Observed links</dt><dd>{source.links.length}</dd></div></dl>
      {source.matched_claim_terms.length > 0 && <p className="matched-terms">Matched terms: {source.matched_claim_terms.join(", ")}</p>}
      <a className="source-link" href={source.url} target="_blank" rel="noreferrer">Open original source <ArrowUpRight size={15} /></a>
    </article>
  );
}
