import { Fragment, useMemo, useState } from "react";
import type { EvidenceLocation, EvidenceSnapshot, Finding, Report, SideSummary } from "../types";

type Props = {
  report: Report;
  pdfName?: string;
  repoUrl?: string;
  warnings?: string[];
  partialReasons?: string[];
};

const STATUS_STYLE: Record<Finding["status"], string> = {
  MATCH: "border-mint/40 bg-mint/10 text-mint",
  PARTIAL_MATCH: "border-electric/40 bg-electric/10 text-electric",
  POTENTIAL_MISMATCH: "border-[#c9bd2e] bg-lemon/40 text-[#6b6000]",
  MISSING_IN_CODE: "border-alarm/40 bg-alarm/10 text-alarm",
  MISSING_IN_PAPER: "border-alarm/40 bg-alarm/10 text-alarm",
  UNVERIFIABLE: "border-lavender/60 bg-sky text-[#4457b8]",
  NOT_APPLICABLE: "border-line bg-fog text-mute",
};

const STATUS_LABEL: Record<Finding["status"], string> = {
  MATCH: "Match",
  PARTIAL_MATCH: "Partial match",
  POTENTIAL_MISMATCH: "Potential mismatch",
  MISSING_IN_CODE: "Missing in code",
  MISSING_IN_PAPER: "Missing in paper",
  UNVERIFIABLE: "Unverifiable",
  NOT_APPLICABLE: "Not applicable",
};

const SEVERITY_STYLE: Record<Finding["severity"], string> = {
  INFO: "text-mute",
  LOW: "text-electric",
  MEDIUM: "text-[#8a7c00]",
  HIGH: "text-alarm",
};

function sideText(side: SideSummary | null): string {
  if (!side) return "Not found";
  if (side.display && side.display.trim()) return side.display;
  if (side.value === null || side.value === undefined) return side.name;
  const value = typeof side.value === "boolean" ? (side.value ? "true" : "false") : String(side.value);
  return side.unit ? `${value} ${side.unit}` : value;
}

function locationText(location: EvidenceLocation): string {
  const bits: string[] = [];
  if (location.file) bits.push(location.file);
  if (location.symbol) bits.push(location.symbol);
  if (location.line_start) {
    bits.push(
      location.line_end && location.line_end !== location.line_start
        ? `lines ${location.line_start}-${location.line_end}`
        : `line ${location.line_start}`,
    );
  }
  if (location.section) bits.push(location.section);
  if (location.table) bits.push(location.table);
  if (location.figure) bits.push(location.figure);
  if (location.page) bits.push(`page ${location.page}`);
  return bits.join(" · ") || "source";
}

function EvidenceList({ evidence }: { evidence: EvidenceSnapshot[] }) {
  if (!evidence.length) {
    return (
      <p className="text-xs leading-relaxed text-mute">
        No evidence snapshots came back with this finding. That usually means the checker could not pin the
        claim to a single place, so treat the row as a hint rather than a conclusion.
      </p>
    );
  }
  return (
    <div className="grid gap-3 md:grid-cols-2">
      {evidence.map((snap) => (
        <div
          key={`${snap.side}-${snap.evidence_id}`}
          className="rounded-lg border border-line bg-fog p-3 transition-colors hover:border-electric/50"
        >
          <div className="flex items-center justify-between gap-2 font-mono text-[10px] tracking-wider uppercase">
            <span className={snap.side === "paper" ? "text-electric" : "text-[#4457b8]"}>{snap.side}</span>
            <span className="normal-case tracking-normal text-mute/80">{locationText(snap.location)}</span>
          </div>
          <p className="mt-2 line-clamp-4 text-xs leading-relaxed text-ink/75">{snap.excerpt}</p>
        </div>
      ))}
    </div>
  );
}

function SummaryItem({
  label,
  value,
  accent,
  active,
  onClick,
}: {
  label: string;
  value: number;
  accent: string;
  active: boolean;
  onClick?: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={!onClick}
      className={`group flex min-w-0 flex-col items-start gap-0.5 rounded-xl px-4 py-3 text-left transition-colors ${
        onClick ? "cursor-pointer hover:bg-sky" : "cursor-default"
      } ${active ? "bg-sky ring-1 ring-electric/50" : ""}`}
    >
      <span className={`font-display text-2xl font-bold transition-transform group-enabled:group-hover:scale-105 ${accent}`}>
        {value}
      </span>
      <span className="font-mono text-[10px] tracking-[0.12em] text-mute uppercase">{label}</span>
    </button>
  );
}

export default function ResultsTable({ report, pdfName, repoUrl, warnings = [], partialReasons = [] }: Props) {
  const [openId, setOpenId] = useState<string | null>(null);
  const [filter, setFilter] = useState<Finding["status"] | "ALL" | "ISSUES">("ALL");

  const findings = useMemo(() => {
    if (filter === "ALL") return report.findings;
    if (filter === "ISSUES") {
      return report.findings.filter((f) => f.status !== "MATCH" && f.status !== "NOT_APPLICABLE");
    }
    return report.findings.filter((f) => f.status === filter);
  }, [report.findings, filter]);

  const s = report.summary;
  const toggle = (next: Finding["status"] | "ISSUES") => setFilter((cur) => (cur === next ? "ALL" : next));

  return (
    <div className="animate-rise">
      <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
        <div>
          <h2 className="font-display text-3xl font-bold tracking-tight text-ink md:text-4xl">
            {s.potential_mismatches > 0 || s.missing_in_code > 0 || s.missing_in_paper > 0
              ? "The checker found things worth a second look."
              : "The paper and the code line up."}
          </h2>
          <p className="mt-3 max-w-2xl text-sm leading-relaxed text-mute">
            {s.total_findings} findings came back, covering hyperparameters, metrics, components, methods,
            datasets, dependencies, and links. Each row below holds the paper value and the code value next
            to each other, with the reasoning, the paper quotes, and the code lines attached.
          </p>
        </div>
        <label className="flex cursor-pointer items-center gap-2 self-start rounded-lg border border-line bg-paper px-4 py-2 text-xs text-ink md:self-auto">
          <input
            type="checkbox"
            checked={filter === "ISSUES"}
            onChange={() => setFilter((cur) => (cur === "ISSUES" ? "ALL" : "ISSUES"))}
            className="h-3.5 w-3.5 accent-[#3b82ff]"
          />
          Hide the clean matches
        </label>
      </div>

      <div className="mt-6 flex flex-wrap items-stretch gap-1 rounded-2xl border border-line bg-paper p-1.5">
        <SummaryItem label="Everything" value={s.total_findings} accent="text-ink" active={filter === "ALL"} onClick={() => setFilter("ALL")} />
        <SummaryItem label="Matches" value={s.matches} accent="text-mint" active={filter === "MATCH"} onClick={() => toggle("MATCH")} />
        <SummaryItem label="Partial" value={s.partial_matches} accent="text-electric" active={filter === "PARTIAL_MATCH"} onClick={() => toggle("PARTIAL_MATCH")} />
        <SummaryItem label="Potential mismatch" value={s.potential_mismatches} accent="text-[#8a7c00]" active={filter === "POTENTIAL_MISMATCH"} onClick={() => toggle("POTENTIAL_MISMATCH")} />
        <SummaryItem label="Missing in code" value={s.missing_in_code} accent="text-alarm" active={filter === "MISSING_IN_CODE"} onClick={() => toggle("MISSING_IN_CODE")} />
        <SummaryItem label="Missing in paper" value={s.missing_in_paper} accent="text-alarm" active={filter === "MISSING_IN_PAPER"} onClick={() => toggle("MISSING_IN_PAPER")} />
        <SummaryItem label="Unverifiable" value={s.unverifiable} accent="text-[#4457b8]" active={filter === "UNVERIFIABLE"} onClick={() => toggle("UNVERIFIABLE")} />
      </div>

      <div className="mt-4 flex flex-wrap gap-x-6 gap-y-1 font-mono text-[11px] text-mute">
        <span>report {report.comparison_id}</span>
        <span>
          paper {report.paper.document_id}
          {report.paper.coverage_complete ? "" : " (partial coverage)"}
        </span>
        <span>
          code {report.code.document_id}
          {report.code.commit_hash ? ` @ ${report.code.commit_hash.slice(0, 10)}` : ""}
          {report.code.coverage_complete ? "" : " (partial coverage)"}
        </span>
        {pdfName ? <span className="truncate">file {pdfName}</span> : null}
        {repoUrl ? <span className="truncate">repo {repoUrl}</span> : null}
      </div>

      {warnings.length > 0 ? (
        <div className="mt-4 rounded-xl border border-[#c9bd2e] bg-lemon/25 p-3 text-xs leading-relaxed text-[#5c5200]">
          {warnings.map((w) => (
            <p key={w} className="break-words">
              {w}
            </p>
          ))}
        </div>
      ) : null}

      {partialReasons.length > 0 && !report.paper.coverage_complete ? (
        <p className="mt-3 text-xs leading-relaxed text-mute">{partialReasons.join(" ")}</p>
      ) : null}

      <div className="mt-8 overflow-hidden rounded-2xl border border-line bg-paper shadow-[0_24px_60px_-45px_rgba(11,18,32,0.25)]">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[960px] border-collapse text-left text-sm">
            <thead>
              <tr className="border-b border-line bg-fog font-mono text-[10px] tracking-[0.14em] text-mute uppercase">
                <th className="px-4 py-3 font-normal">Finding</th>
                <th className="px-4 py-3 font-normal">Category</th>
                <th className="px-4 py-3 font-normal">Status</th>
                <th className="px-4 py-3 font-normal">Severity</th>
                <th className="px-4 py-3 font-normal">Confidence</th>
                <th className="px-4 py-3 font-normal">In the paper</th>
                <th className="px-4 py-3 font-normal">In the code</th>
                <th className="w-10 px-4 py-3 font-normal" />
              </tr>
            </thead>
            <tbody>
              {findings.map((finding, index) => {
                const open = openId === finding.id;
                return (
                  <Fragment key={finding.id}>
                    <tr
                      onClick={() => setOpenId(open ? null : finding.id)}
                      style={{ animationDelay: `${Math.min(index, 14) * 35}ms` }}
                      className={`animate-rise cursor-pointer border-b border-line transition-colors ${
                        open ? "bg-sky/70" : "hover:bg-fog"
                      }`}
                    >
                      <td className="max-w-[300px] px-4 py-3.5 align-top">
                        <div className="font-medium text-ink">{finding.title}</div>
                        <div className="mt-1 font-mono text-[10px] text-mute/80">
                          {finding.key.kind}
                          {finding.key.scope ? ` · ${finding.key.scope}` : ""} · {finding.key.canonical_key}
                        </div>
                      </td>
                      <td className="whitespace-nowrap px-4 py-3.5 align-top font-mono text-[10px] tracking-wider text-[#4457b8]">
                        {finding.category}
                      </td>
                      <td className="px-4 py-3.5 align-top">
                        <span
                          className={`inline-flex whitespace-nowrap rounded-full border px-2.5 py-1 font-mono text-[10px] tracking-wide uppercase ${STATUS_STYLE[finding.status]}`}
                        >
                          {STATUS_LABEL[finding.status]}
                        </span>
                      </td>
                      <td className={`whitespace-nowrap px-4 py-3.5 align-top font-mono text-[11px] ${SEVERITY_STYLE[finding.severity]}`}>
                        {finding.severity}
                      </td>
                      <td className="w-28 px-4 py-3.5 align-top">
                        <div className="font-mono text-[11px] text-mute">{Math.round(finding.confidence * 100)}%</div>
                        <div className="mt-1.5 h-1 w-full overflow-hidden rounded-full bg-line">
                          <div
                            className="h-full rounded-full bg-electric transition-[width] duration-700"
                            style={{ width: `${Math.max(4, Math.round(finding.confidence * 100))}%` }}
                          />
                        </div>
                      </td>
                      <td className="max-w-[200px] px-4 py-3.5 align-top text-xs text-ink/80">
                        {finding.paper ? (
                          <span className="break-words">{sideText(finding.paper)}</span>
                        ) : (
                          <span className="text-mute/60">Not found</span>
                        )}
                      </td>
                      <td className="max-w-[200px] px-4 py-3.5 align-top text-xs text-ink/80">
                        {finding.code ? (
                          <span className="break-words">{sideText(finding.code)}</span>
                        ) : (
                          <span className="text-mute/60">Not found</span>
                        )}
                      </td>
                      <td className="px-4 py-3.5 align-top text-right text-mute">
                        <span className={`inline-block transition-transform ${open ? "rotate-180" : ""}`}>▾</span>
                      </td>
                    </tr>
                    {open ? (
                      <tr className="animate-rise border-b border-line bg-fog">
                        <td colSpan={8} className="px-4 py-5">
                          <div className="grid gap-5 lg:grid-cols-[1.4fr_1fr]">
                            <div>
                              <p className="font-mono text-[10px] tracking-[0.16em] text-electric uppercase">Why</p>
                              <p className="mt-2 text-sm leading-relaxed text-ink/80">{finding.explanation}</p>
                              {finding.coverage_note ? (
                                <p className="mt-3 rounded-lg border border-line bg-sky/60 p-3 text-xs leading-relaxed text-[#4457b8]">
                                  Coverage note: {finding.coverage_note}
                                </p>
                              ) : null}
                              <div className="mt-4 flex flex-wrap gap-4 font-mono text-[10px] text-mute/80">
                                <span>id {finding.id}</span>
                                <span>
                                  key {finding.key.kind}/{finding.key.canonical_key}
                                </span>
                                {finding.key.scope ? <span>scope {finding.key.scope}</span> : null}
                              </div>
                            </div>
                            <div>
                              <p className="mb-2 font-mono text-[10px] tracking-[0.16em] text-electric uppercase">Evidence</p>
                              <EvidenceList evidence={finding.evidence} />
                            </div>
                          </div>
                        </td>
                      </tr>
                    ) : null}
                  </Fragment>
                );
              })}
              {findings.length === 0 ? (
                <tr>
                  <td colSpan={8} className="px-4 py-10 text-center text-sm leading-relaxed text-mute">
                    {filter === "ISSUES"
                      ? "Nothing to flag here. Every finding in this report came back as a clean match."
                      : report.findings.length === 0
                        ? "This report has no findings, which means the checker had nothing to compare for this pair of inputs."
                        : "No rows match the filter you picked. Choose Everything to see the whole report again."}
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
