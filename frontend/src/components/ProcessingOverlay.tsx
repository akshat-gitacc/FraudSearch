import { useEffect, useMemo, useState } from "react";

type Props = {
  stage: string;
  startedAt: number;
  pdfName: string;
  repoUrl: string;
};

const STAGE_LABEL: Record<string, string> = {
  QUEUED: "Queued",
  PARSING: "Parsing inputs",
  EXTRACTING: "Reading claims and code",
  NORMALIZING: "Normalizing facts",
  COMPARING: "Comparing both sides",
  GENERATING_REPORT: "Writing the report",
  COMPLETED: "Wrapping up",
  PARTIAL: "Wrapping up",
  FAILED: "Stopping",
};

const STAGE_LINES: Record<string, string[]> = {
  QUEUED: [
    "Opening the lab notebook...",
    "Warming up the checking engine...",
    "Lining up your two inputs...",
  ],
  PARSING: [
    "Reading the paper page by page...",
    "Pulling tables out of the PDF...",
    "Unrolling the figures...",
    "Cloning the repository at the pinned commit...",
    "Checking out that exact version...",
    "Listing every file in the repo...",
    "Skimming configs and scripts...",
  ],
  EXTRACTING: [
    "Asking the model for the paper's claims...",
    "Hunting for learning rates...",
    "Counting the layers and heads...",
    "Finding every metric in the tables...",
    "Reading config files line by line...",
    "Spotting datasets and dependencies...",
    "Collecting quotes as evidence...",
    "Cross checking names against the code...",
  ],
  NORMALIZING: [
    "Lining up the names on both sides...",
    "Matching hyperparameter keys...",
    "Putting units in one spelling...",
    "Dropping notes that are only plans...",
    "Tidying the evidence list...",
  ],
  COMPARING: [
    "Comparing paper values with code values...",
    "Checking metric by metric...",
    "Testing each number against its tolerance...",
    "Looking for pieces that never made it into code...",
    "Checking methods, datasets, and components...",
    "Weighing bounds against exact values...",
  ],
  GENERATING_REPORT: [
    "Writing the final report...",
    "Sorting findings by severity...",
    "Attaching evidence to every row...",
    "Almost there...",
  ],
  FALLBACK: [
    "Still working through the checks...",
    "This can take a few minutes on a long paper...",
    "Keeping the seat warm...",
    "No need to refresh, the page is alive...",
  ],
};

export default function ProcessingOverlay({ stage, startedAt, pdfName, repoUrl }: Props) {
  const stageKey = stage in STAGE_LINES ? stage : "FALLBACK";
  const lines = useMemo(() => STAGE_LINES[stageKey] ?? STAGE_LINES.FALLBACK, [stageKey]);
  const [lineIndex, setLineIndex] = useState(0);
  const [elapsed, setElapsed] = useState(0);

  useEffect(() => {
    setLineIndex(0);
  }, [stageKey]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      setLineIndex((i) => (i + 1) % lines.length);
    }, 2100);
    return () => window.clearInterval(timer);
  }, [lines]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      setElapsed(Math.floor((Date.now() - startedAt) / 1000));
    }, 500);
    return () => window.clearInterval(timer);
  }, [startedAt]);

  const minutes = String(Math.floor(elapsed / 60)).padStart(2, "0");
  const seconds = String(elapsed % 60).padStart(2, "0");
  const stageSteps = ["PARSING", "EXTRACTING", "NORMALIZING", "COMPARING", "GENERATING_REPORT"];
  const activeIndex = stageSteps.indexOf(stage);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-ink/35 px-4 backdrop-blur-md"
      role="dialog"
      aria-modal="true"
      aria-label="FraudSearch is processing"
    >
      <div className="animate-rise relative w-full max-w-[430px] overflow-hidden rounded-2xl border border-line bg-paper shadow-[0_40px_90px_-40px_rgba(11,18,32,0.45)]">
        <div className="absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-electric to-transparent" />
        <div className="pointer-events-none absolute inset-0 overflow-hidden opacity-60">
          <div className="animate-scan h-16 w-full bg-gradient-to-b from-transparent via-electric/10 to-transparent" />
        </div>

        <div className="relative p-7">
          <div className="flex items-center justify-between font-mono text-[10px] tracking-[0.18em] text-mute uppercase">
            <span>FraudSearch</span>
            <span className="flex items-center gap-2 text-electric">
              <span className="inline-block h-1.5 w-1.5 animate-pulse rounded-full bg-electric" />
              Live
            </span>
          </div>

          <div className="mt-7 flex flex-col items-center">
            <div className="relative flex h-24 w-24 items-center justify-center">
              <div className="absolute inset-0 rounded-full border border-line" />
              <div className="absolute inset-0 rounded-full border-2 border-transparent border-t-electric border-r-electric/40 [animation:spin-slow_1.1s_linear_infinite]" />
              <div className="absolute inset-3 rounded-full border border-transparent border-b-lavender border-l-lavender/40 [animation:spin-slow_1.8s_linear_infinite_reverse]" />
              <div className="flex h-9 w-9 items-center justify-center rounded-full bg-sky font-sans text-[11px] font-medium tabular-nums text-electric">
                {minutes}:{seconds}
              </div>
            </div>

            <div className="mt-6 h-6 overflow-hidden text-center">
              <p key={`${stageKey}-${lineIndex}`} className="animate-rise text-[15px] font-medium text-ink">
                {lines[lineIndex]}
              </p>
            </div>

            <div className="mt-2 font-mono text-[10px] tracking-[0.2em] text-electric uppercase">
              {STAGE_LABEL[stage] ?? stage.replace(/_/g, " ").toLowerCase()}
            </div>
          </div>

          <div className="mt-7 flex items-center gap-1.5">
            {stageSteps.map((step, index) => {
              const done = activeIndex > index || stage === "GENERATING_REPORT" || stage === "COMPLETED" || stage === "PARTIAL";
              const active = activeIndex === index;
              return (
                <div
                  key={step}
                  className={`h-1 flex-1 rounded-full transition-colors duration-500 ${
                    done ? "bg-electric" : active ? "bg-lavender" : "bg-line"
                  }`}
                />
              );
            })}
          </div>

          <div className="mt-6 space-y-1.5 rounded-lg border border-line bg-fog p-3 font-mono text-[10px] text-mute">
            <p className="truncate">
              <span className="text-electric">pdf</span> {pdfName}
            </p>
            <p className="truncate">
              <span className="text-electric">repo</span> {repoUrl}
            </p>
          </div>

          <p className="mt-4 text-center text-[11px] leading-relaxed text-mute">
            Some runs take a few minutes.
          </p>
        </div>
      </div>
    </div>
  );
}
