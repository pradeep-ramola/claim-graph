import {
  Activity, Check, FileSearch2, GitBranch, LoaderCircle, Search, ShieldCheck, Sparkles,
} from "lucide-react";
import type { CSSProperties } from "react";
import type { InvestigationJob, Relation } from "./types";

const stages = [
  { key: "plan", label: "Plan", actions: ["plan", "plan_action"] },
  { key: "retrieve", label: "Retrieve", actions: ["search", "extract"] },
  { key: "inspect", label: "Inspect", actions: ["inspect", "discard_irrelevant", "deduplicate", "check_claim"] },
  { key: "compare", label: "Compare", actions: ["compare", "repair_edge", "validate_edge", "fallback_edge", "fast_track_edge", "recover"] },
  { key: "finalize", label: "Finalize", actions: ["stop"] },
];

const relationLabels: Record<Relation, string> = {
  dependent: "depends on",
  independent: "independent",
  update: "updates",
  contradiction: "contradicts",
  unclear: "unresolved",
};

function currentStageIndex(job: InvestigationJob) {
  const action = job.events.at(-1)?.action;
  if (!action) return 0;
  const index = stages.findIndex((stage) => stage.actions.includes(action));
  return index < 0 ? 0 : index;
}

function stageMessage(job: InvestigationJob) {
  const action = job.events.at(-1)?.action;
  if (!action) return "Preparing the bounded investigation";
  const messages: Record<string, string> = {
    plan: "Preparing the evidence strategy",
    plan_action: "Choosing the next useful tool",
    search: "Searching for full-text sources",
    extract: "Following an observed source link",
    inspect: "Adding a relevant source to the trail",
    discard_irrelevant: "Removing an off-topic result",
    compare: "Comparing two source accounts",
    repair_edge: "Repairing evidence quotations",
    validate_edge: "Verifying a relationship",
    fallback_edge: "Recording an unresolved comparison without another provider call",
    fast_track_edge: "Deciding a pair from the text itself",
    recover: "Preserving uncertainty safely",
    check_claim: "Reading each source to see whether it addresses the claim",
    stop: "Building the final report",
  };
  return messages[action] || "Following the evidence trail";
}

function shortTitle(title: string, limit = 72) {
  return title.length > limit ? `${title.slice(0, limit - 1)}…` : title;
}

export function InvestigationProgress({ job, elapsed, sourceLimit, onCancel, cancelling }: {
  job: InvestigationJob | null;
  elapsed: number;
  sourceLimit: number;
  onCancel?: () => void;
  cancelling?: boolean;
}) {
  const stageIndex = job ? currentStageIndex(job) : 0;
  const sources = job?.sources || [];
  const edges = job?.edges || [];
  const recentEvents = (job?.events || []).slice(-4).reverse();

  return (
    <section className="investigation-progress" role="status" aria-live="polite">
      <header className="progress-header">
        <div>
          <div className="eyebrow"><LoaderCircle className="spin" size={14} /> Live investigation · {elapsed}s</div>
          <h2>{job ? stageMessage(job) : "Starting the evidence trail"}</h2>
          <p>The graph grows as relevant full-text sources and verified relationships arrive.</p>
          {(job?.resumed ?? 0) > 0 && <p className="progress-note">The server restarted, so this run started again from the beginning.</p>}
        </div>
        <div className="progress-side">
          <div className="progress-count"><b>{sources.filter((source) => source.claim_stance !== "related" && source.claim_stance !== "unrelated").length}</b><span>of {sourceLimit}<br />source slots</span></div>
          {onCancel && (
            <button type="button" className="btn secondary stop-btn" onClick={onCancel} disabled={cancelling}>
              {cancelling ? "Stopping after this step…" : "Stop and keep what's found"}
            </button>
          )}
        </div>
      </header>

      <ol className="stage-rail" aria-label="Investigation stages">
        {stages.map((stage, index) => (
          <li key={stage.key} className={index < stageIndex ? "complete" : index === stageIndex ? "active" : "pending"}>
            <span>{index < stageIndex ? <Check size={13} /> : index + 1}</span>
            <b>{stage.label}</b>
          </li>
        ))}
      </ol>

      <div className="progress-workbench">
        <div className="live-trail">
          <div className="live-trail-heading">
            <span><GitBranch size={16} /> Evidence trail</span>
            <small>{edges.length} relationship{edges.length === 1 ? "" : "s"} observed</small>
          </div>

          {sources.length === 0 ? (
            <div className="source-awaiting">
              <div className="source-skeleton"><i /><i /><i /></div>
              <div><b>Waiting for the first relevant source</b><span>Snippet-only and off-topic results are excluded before they become nodes.</span></div>
            </div>
          ) : (
            <div className="live-source-list">
              {sources.map((source, index) => (
                <article key={source.id} className={`live-source-card ${source.claim_stance === "related" || source.claim_stance === "unrelated" ? "off" : ""}`}
                  style={{ "--arrival": `${Math.min(index, 6) * 45}ms` } as CSSProperties}>
                  <div><span>{source.id}</span><small>{source.claim_stance === "related" || source.claim_stance === "unrelated" ? "not about the claim" : source.source_kind}</small></div>
                  <b>{shortTitle(source.title)}</b>
                  <p>{source.published_at ? new Date(source.published_at).toLocaleDateString() : "Date not established"}</p>
                </article>
              ))}
            </div>
          )}

          {edges.length > 0 && (
            <div className="live-edge-ledger">
              {edges.slice(-4).map((edge, index) => (
                <span key={`${edge.source}-${edge.target}-${index}`} className={`relation ${edge.relation}`}>
                  {edge.source} {relationLabels[edge.relation]} {edge.target}
                </span>
              ))}
            </div>
          )}
        </div>

        <aside className="live-activity">
          <div className="live-trail-heading"><span><Activity size={16} /> Current activity</span></div>
          {recentEvents.length === 0 ? (
            <div className="activity-empty"><Sparkles size={18} /><span>The first planner decision will appear here.</span></div>
          ) : (
            <ol>{recentEvents.map((event) => (
              <li key={event.sequence}>
                <span>{event.action === "search" ? <Search size={13} />
                  : event.action === "inspect" ? <FileSearch2 size={13} />
                    : event.action === "validate_edge" ? <ShieldCheck size={13} />
                      : <Sparkles size={13} />}</span>
                <div><b>{event.action.replaceAll("_", " ")}</b><p>{event.detail}</p></div>
              </li>
            ))}</ol>
          )}
        </aside>
      </div>
    </section>
  );
}
