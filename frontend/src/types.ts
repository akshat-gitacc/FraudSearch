export type SideSummary = {
  entity_ids: string[];
  name: string;
  display: string | null;
  value: string | number | boolean | null;
  unit: string | null;
  source_refs: string[];
};

export type EvidenceLocation = {
  file?: string | null;
  symbol?: string | null;
  section?: string | null;
  page?: number | null;
  line_start?: number | null;
  line_end?: number | null;
  table?: string | null;
  figure?: string | null;
};

export type EvidenceSnapshot = {
  side: "paper" | "code";
  evidence_id: string;
  kind: string;
  location: EvidenceLocation;
  excerpt: string;
};

export type Finding = {
  id: string;
  category:
    | "NUMERICAL"
    | "CONFIGURATION"
    | "STRUCTURAL"
    | "METHOD"
    | "DATASET"
    | "METRIC"
    | "DEPENDENCY"
    | "LINK";
  status:
    | "MATCH"
    | "PARTIAL_MATCH"
    | "POTENTIAL_MISMATCH"
    | "MISSING_IN_CODE"
    | "MISSING_IN_PAPER"
    | "UNVERIFIABLE"
    | "NOT_APPLICABLE";
  severity: "INFO" | "LOW" | "MEDIUM" | "HIGH";
  confidence: number;
  key: {
    kind: string;
    canonical_key: string;
    scope: string | null;
  };
  title: string;
  explanation: string;
  paper: SideSummary | null;
  code: SideSummary | null;
  evidence: EvidenceSnapshot[];
  coverage_note: string | null;
};

export type ReportSummary = {
  total_findings: number;
  matches: number;
  partial_matches: number;
  potential_mismatches: number;
  missing_in_code: number;
  missing_in_paper: number;
  unverifiable: number;
  not_applicable: number;
};

export type ReportInput = {
  document_id: string;
  source_files: string[];
  commit_hash: string | null;
  coverage_complete: boolean;
};

export type Report = {
  schema_version: string;
  comparison_id: string;
  generated_at?: string | null;
  engine_version?: string | null;
  paper: ReportInput;
  code: ReportInput;
  findings: Finding[];
  summary: ReportSummary;
  notes?: string | null;
};

export type RunState = "running" | "completed" | "partial" | "failed";

export type RunResponse = {
  run_id: string;
  state: RunState;
  stage: string;
  created_at?: string;
  finished_at?: string;
  pdf_name?: string;
  repo_url?: string;
  report?: Report | null;
  warnings?: string[];
  partial_reasons?: string[];
  error?: {
    message?: string;
    code?: string;
    stage?: string;
    details?: Record<string, unknown>;
  } | null;
  paper?: { document_id: string; coverage_complete: boolean; entity_count: number } | null;
  code?: { document_id: string; coverage_complete: boolean; entity_count: number } | null;
};

export type PipelineStage =
  | "QUEUED"
  | "PARSING"
  | "EXTRACTING"
  | "NORMALIZING"
  | "COMPARING"
  | "GENERATING_REPORT"
  | "COMPLETED"
  | "PARTIAL"
  | "FAILED";
