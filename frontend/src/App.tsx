import { useCallback, useEffect, useRef, useState } from "react";
import { fetchRun, isRepoUrlComplete, startAnalysis, validateRepoUrl } from "./api";
import HeroBackdrop from "./components/HeroBackdrop";
import NeuralBackdrop from "./components/NeuralBackdrop";
import ProcessingOverlay from "./components/ProcessingOverlay";
import ResultsTable from "./components/ResultsTable";
import type { RunResponse } from "./types";

const CHECKS = [
  {
    title: "Hyperparameters",
    intro: "The numbers that shape training, from the learning rate down to the smallest setting.",
    body: "We look at learning rates, batch sizes, layer counts, attention heads, dropout, warmup steps, and anything else that sits in a config. Bounds get the same care as exact numbers, so a paper that says at most 0.1 is held to that limit, and a paper that gives a range is checked against both ends.",
  },
  {
    title: "Metric results",
    intro: "The headline scores a reader will quote later.",
    body: "Accuracy, F1, BLEU, perplexity, or whatever the paper puts in its tables. We check each reported value against the numbers the code produces or plainly states, and we note when the evaluation split, the seed, or the averaging method changed between the two.",
  },
  {
    title: "Model components",
    intro: "The named blocks a paper says it built.",
    body: "Layers, modules, classes, and architectural pieces all get matched by name and by role. If the paper describes a custom attention block and the repository only has a stock layer in its place, that difference shows up as its own row instead of hiding in the prose.",
  },
  {
    title: "Methods",
    intro: "The training tricks and algorithms behind the results.",
    body: "A method can live in a paper section, a README, or a single helper function. We look for them in all three places, because a technique that only appears in documentation still shapes what the code does, and a technique that appears nowhere at all is worth knowing about.",
  },
  {
    title: "Datasets",
    intro: "Which data the model saw, and how much of it.",
    body: "We match dataset names, sizes, feature counts, split ratios, and the preprocessing steps attached to them. A paper that reports results on one benchmark while the config points at another gets a note, even when the two are close cousins.",
  },
  {
    title: "Dependencies and links",
    intro: "The outside pieces the work stands on.",
    body: "Library versions, pinned requirements, and repository or dataset links all get compared. If the paper points to a dataset page and the code pulls from a different source, you will see both references side by side with the quote that places each one.",
  },
];

const STEPS = [
  {
    n: "01",
    title: "Drop in the paper",
    body: "Start with the PDF you want to check. We read it section by section, including the tables and figures, and pull out every value the paper presents as its own. The text stays as it was written, so the quotes in the report read exactly like the page they came from.",
  },
  {
    n: "02",
    title: "Pin the repository",
    body: "Next, give us a GitHub link that points at one exact commit. We clone that version and nothing else, which means the code will not move under the check while it runs, and you can repeat the same comparison next month and get the same table back.",
  },
  {
    n: "03",
    title: "Read the report",
    body: "When the check finishes, the paper values and the code values sit next to each other in one table. Every row tells you what happened, how sure we are, and where the evidence came from. Each row also carries the exact sentences and the lines of code behind the result.",
  },
];

const STATS = [
  {
    value: 7,
    label: "finding statuses",
    body: "From a clean match to a piece we could not verify, each row says exactly what the checker was able to prove and what it could not.",
  },
  {
    value: 17,
    label: "evidence kinds",
    body: "Paper sections and tables, code files and symbols, every one kept with a short quote so you can check the claim yourself.",
  },
  {
    value: 1,
    label: "pinned commit",
    body: "The repository is cloned at the exact hash you give us, so the comparison never drifts halfway through.",
  },
];

const DETAILS = [
  {
    q: "What happens to the files I upload?",
    a: "Your PDF and repository URL are kept on the server only for the length of the run. The pipeline clones the pinned version into its own folder, reads what it needs, and writes a report beside it. Nothing is shared, and nothing is used to train anything.",
  },
  {
    q: "Why does the link need a commit hash?",
    a: "A branch name points at a moving target. Main today is not main next week. When we pin a commit, the code we read is the exact code you meant to check, and anyone who opens your report later can go look at the same snapshot and see the same lines.",
  },
  {
    q: "How long does a check take?",
    a: "Most papers finish in a few minutes. Long papers with many tables take a little longer, because more claims means more things to line up. The window on screen shows the live stage and how much time has passed, so you always know it is still moving.",
  },
  {
    q: "Does a mismatch mean someone cheated?",
    a: "No. A mismatch means the paper and the code tell different stories in one place. There are plenty of innocent reasons for that, like a typo in a table, a setting that changed after the paper was written, or a metric logged from an earlier run. FraudSearch is a reading aid, not a verdict.",
  },
];

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatRunError(error: RunResponse["error"]): string {
  if (!error) return "The pipeline stopped before it could finish.";
  const base = error.message || "The pipeline stopped before it could finish.";
  const details = error.details;
  if (!details) return base;
  const errors = details.errors;
  if (Array.isArray(errors) && errors.length) {
    return `${base}\n${errors.slice(0, 5).map((item) => `- ${String(item)}`).join("\n")}`;
  }
  const warnings = details.warnings;
  if (Array.isArray(warnings) && warnings.length) {
    return `${base}\n${warnings.slice(0, 5).map((item) => `- ${String(item)}`).join("\n")}`;
  }
  return base;
}

/** Adds the .in class when an element scrolls into view, once. */
function useReveal<T extends HTMLElement>() {
  const ref = useRef<T | null>(null);
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const targets = [node, ...Array.from(node.querySelectorAll<HTMLElement>(".reveal, .reveal-x"))];
    if (!("IntersectionObserver" in window)) {
      targets.forEach((el) => el.classList.add("in"));
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add("in");
            observer.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.12, rootMargin: "0px 0px -8% 0px" },
    );
    targets.forEach((el) => observer.observe(el));
    return () => observer.disconnect();
  }, []);
  return ref;
}

/** Counts a number up from zero the first time it scrolls into view. */
function CountUp({ to, duration = 1100 }: { to: number; duration?: number }) {
  const [value, setValue] = useState(0);
  const ref = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    if (!("IntersectionObserver" in window)) {
      setValue(to);
      return;
    }
    let frame = 0;
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (!entry.isIntersecting) return;
        observer.disconnect();
        const start = performance.now();
        const tick = (now: number) => {
          const t = Math.min(1, (now - start) / duration);
          const eased = 1 - Math.pow(1 - t, 3);
          setValue(Math.round(to * eased));
          if (t < 1) frame = requestAnimationFrame(tick);
        };
        frame = requestAnimationFrame(tick);
      },
      { threshold: 0.4 },
    );
    observer.observe(node);
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
    };
  }, [to, duration]);
  return <span ref={ref}>{value}</span>;
}

export default function App() {
  const [pdfFile, setPdfFile] = useState<File | null>(null);
  const [pdfError, setPdfError] = useState<string | null>(null);
  const [dragPaper, setDragPaper] = useState(false);
  const [repoUrl, setRepoUrl] = useState("");
  const [repoTouched, setRepoTouched] = useState(false);
  const [dragRepo, setDragRepo] = useState(false);

  const [phase, setPhase] = useState<"idle" | "processing" | "done" | "error">("idle");
  const [runId, setRunId] = useState<string | null>(null);
  const [startedAt, setStartedAt] = useState(0);
  const [stage, setStage] = useState("QUEUED");
  const [runData, setRunData] = useState<RunResponse | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const [openCheck, setOpenCheck] = useState<number | null>(0);
  const [openDetail, setOpenDetail] = useState<number | null>(null);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const resultsRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLDivElement>(null);
  const heroRef = useRef<HTMLElement>(null);

  const checkRef = useReveal<HTMLDivElement>();
  const stepsRef = useReveal<HTMLDivElement>();
  const statsRef = useReveal<HTMLDivElement>();
  const formRef = useReveal<HTMLDivElement>();
  const detailsRef = useReveal<HTMLDivElement>();

  const repoError = validateRepoUrl(repoUrl);
  const repoComplete = isRepoUrlComplete(repoUrl);
  const canSubmit = Boolean(pdfFile) && repoComplete && phase !== "processing";

  const acceptPaperFile = (file: File | null | undefined) => {
    setPdfError(null);
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".pdf") && file.type !== "application/pdf") {
      setPdfError("Only a PDF file is accepted for the paper.");
      return;
    }
    if (file.size > 60 * 1024 * 1024) {
      setPdfError("This PDF is larger than 60 MB.");
      return;
    }
    setPdfFile(file);
  };

  const acceptRepoText = (text: string) => {
    setRepoUrl(text.trim());
    setRepoTouched(true);
  };

  const handleSubmit = async () => {
    if (!pdfFile) {
      setPdfError("Add the research paper PDF first.");
      return;
    }
    if (!repoComplete) {
      setRepoTouched(true);
      return;
    }
    setSubmitError(null);
    setRunData(null);
    setPhase("processing");
    setStage("QUEUED");
    setStartedAt(Date.now());
    try {
      const res = await startAnalysis(pdfFile, repoUrl);
      setRunId(res.run_id);
      setStage(res.stage || "QUEUED");
      if (res.state !== "running") {
        setRunData(res as RunResponse);
        setPhase(res.state === "failed" ? "error" : "done");
        if (res.state === "failed") {
          setSubmitError(formatRunError(res.error));
        }
      }
    } catch (err) {
      setPhase("error");
      setSubmitError(err instanceof Error ? err.message : "The request could not be sent.");
    }
  };

  useEffect(() => {
    if (phase !== "processing" || !runId) return;
    let cancelled = false;
    const poll = async () => {
      try {
        const data = await fetchRun(runId);
        if (cancelled) return;
        setStage(data.stage || "QUEUED");
        if (data.state !== "running") {
          setRunData(data);
          setPhase(data.state === "failed" ? "error" : "done");
          if (data.state === "failed") {
            setSubmitError(formatRunError(data.error));
          }
        }
      } catch (err) {
        if (cancelled) return;
        setPhase("error");
        setSubmitError(err instanceof Error ? err.message : "Lost contact with the server.");
      }
    };
    poll();
    const timer = window.setInterval(poll, 1500);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [phase, runId]);

  useEffect(() => {
    if (phase !== "done" || !runData?.report) return;
    const handle = window.setTimeout(() => {
      resultsRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    }, 120);
    return () => window.clearTimeout(handle);
  }, [phase, runData]);

  /* Pointer parallax and glow for the hero. */
  useEffect(() => {
    const hero = heroRef.current;
    if (!hero) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    let raf = 0;
    const onMove = (e: PointerEvent) => {
      const rect = hero.getBoundingClientRect();
      const x = (e.clientX - rect.left) / rect.width;
      const y = (e.clientY - rect.top) / rect.height;
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        hero.style.setProperty("--mx", `${(x * 100).toFixed(1)}%`);
        hero.style.setProperty("--my", `${(y * 100).toFixed(1)}%`);
        hero.style.setProperty("--px", `${(x - 0.5).toFixed(3)}`);
        hero.style.setProperty("--py", `${(y - 0.5).toFixed(3)}`);
      });
    };
    hero.addEventListener("pointermove", onMove);
    return () => {
      hero.removeEventListener("pointermove", onMove);
      cancelAnimationFrame(raf);
    };
  }, []);

  const scrollToCheck = useCallback(() => {
    inputRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, []);

  return (
    <div className="relative min-h-screen bg-mist text-ink">
      <div className="pointer-events-none fixed inset-0 z-0">
        <NeuralBackdrop nodes={44} seed={7} />
      </div>

      {phase === "processing" && pdfFile ? (
        <ProcessingOverlay stage={stage} startedAt={startedAt} pdfName={pdfFile.name} repoUrl={repoUrl} />
      ) : null}

      {/* ---------------- HERO ---------------- */}
      <header ref={heroRef} className="relative isolate flex min-h-[100svh] flex-col overflow-hidden">
        <div
          className="absolute inset-0"
          style={{ transform: "translate3d(calc(var(--px, 0) * -14px), calc(var(--py, 0) * -10px), 0) scale(1.03)" }}
        >
          <HeroBackdrop />
          <NeuralBackdrop className="opacity-70" nodes={28} seed={3} />
        </div>
        <div className="hero-glow pointer-events-none absolute inset-0" />
        <div className="pointer-events-none absolute inset-0 bg-gradient-to-b from-mist/50 via-transparent to-mist" />

        <div className="relative z-10 mx-auto flex w-full max-w-[1400px] flex-1 flex-col px-6 pb-10 pt-8 md:px-10">
          <nav className="flex items-center justify-between">
            <span className="font-display text-lg font-medium tracking-tight text-ink">FraudSearch</span>
            <button
              type="button"
              onClick={scrollToCheck}
              className="group inline-flex items-center gap-2 rounded-lg border border-ink/15 bg-paper/70 px-4 py-2 text-sm text-ink backdrop-blur transition-colors hover:border-electric hover:text-electric"
            >
              Run a check
              <span className="transition-transform group-hover:translate-x-1">→</span>
            </button>
          </nav>

          <div className="flex flex-1 flex-col justify-center py-16">
            <h1 className="animate-rise font-display text-[17vw] leading-[0.86] font-medium tracking-[-0.055em] text-ink md:text-[13.5vw] lg:text-[12rem]">
              FraudSearch
            </h1>
            <p className="animate-rise mt-8 max-w-xl text-base leading-relaxed text-mute md:text-lg">
              You have read the paper. You have cloned the repo. Now you want to know if the two agree.
              FraudSearch reads both, lines them up row by row, and shows you every place where the words
              and the code drift apart, with the quote and the line number attached.
            </p>
          </div>

          {/* Animated scroll cue */}
          <div className="flex items-center gap-4">
            <div className="relative flex h-12 w-4 items-start justify-center overflow-hidden">
              <span className="absolute inset-y-0 w-px bg-ink/15" />
              <span className="animate-scroll-dot relative mt-1 h-1.5 w-1.5 rounded-full bg-electric" />
            </div>
            <div className="animate-scroll-chevron text-sm text-mute">
              Scroll down to see how it works
            </div>
          </div>
        </div>
      </header>

      {/* ---------------- CHECK FORM ---------------- */}
      <section id="check" ref={inputRef} className="relative z-10 scroll-mt-6 border-t border-line">
        <div className="relative mx-auto max-w-[1400px] px-6 py-24 md:px-10 md:py-28">
          <div ref={formRef}>
            <div className="max-w-2xl">
              <h2 className="reveal font-display text-4xl leading-[1.02] font-medium tracking-tight text-ink md:text-6xl">
                Bring the paper and the repo.
              </h2>
              <p className="reveal mt-5 text-base leading-relaxed text-mute">
                Two inputs and one button. When both are in place, we start reading the paper and cloning
                the repository at the same time. A first run often takes a few minutes, since a long paper
                with plenty of tables gives us more to work through.
              </p>
            </div>

            <div className="reveal mt-14 grid gap-0 rounded-3xl border border-line bg-paper shadow-[0_24px_60px_-40px_rgba(11,18,32,0.25)] lg:grid-cols-2">
              {/* PAPER INPUT */}
              <div className="flex flex-col p-7 md:p-9">
                <div className="flex items-center justify-between">
                  <span className="font-sans text-[11px] font-medium tracking-[0.14em] text-electric uppercase">Research paper</span>
                </div>
                <h3 className="mt-4 font-display text-2xl font-medium text-ink">Drop the paper here</h3>
                <p className="mt-3 max-w-sm text-sm leading-relaxed text-mute">
                  Use the version you would cite. If the page scan has no text layer, the extraction gets
                  weaker, so a published or author uploaded PDF gives the cleanest read.
                </p>

                <div
                  role="button"
                  tabIndex={0}
                  onClick={() => fileInputRef.current?.click()}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") fileInputRef.current?.click();
                  }}
                  onDragOver={(e) => {
                    e.preventDefault();
                    setDragPaper(true);
                  }}
                  onDragLeave={() => setDragPaper(false)}
                  onDrop={(e) => {
                    e.preventDefault();
                    setDragPaper(false);
                    const files = e.dataTransfer.files;
                    if (files.length > 1) {
                      setPdfError("Only one paper at a time. Drop a single PDF.");
                      return;
                    }
                    acceptPaperFile(files[0]);
                  }}
                  className={`group/drop relative mt-6 flex min-h-[240px] cursor-pointer flex-col items-center justify-center overflow-hidden rounded-2xl border-2 border-dashed px-6 py-10 text-center transition-all duration-300 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-electric/20 ${
                    dragPaper
                      ? "scale-[1.01] border-electric bg-sky shadow-[0_0_0_5px_rgba(59,130,255,0.14)]"
                      : pdfFile
                        ? "border-electric bg-sky shadow-[0_0_0_4px_rgba(59,130,255,0.1)]"
                        : "border-ink/25 bg-gradient-to-b from-paper to-fog hover:border-electric hover:from-sky hover:to-sky hover:shadow-[0_0_0_4px_rgba(59,130,255,0.08)]"
                  }`}
                >
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept="application/pdf,.pdf"
                    className="hidden"
                    onChange={(e) => {
                      const files = e.target.files;
                      if (files && files.length > 1) {
                        setPdfError("Only one paper at a time. Choose a single PDF.");
                        return;
                      }
                      acceptPaperFile(files?.[0]);
                      e.target.value = "";
                    }}
                  />
                  {pdfFile ? (
                    <div className="animate-rise w-full">
                      <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl border border-electric/25 bg-paper text-electric shadow-[0_10px_24px_-14px_rgba(59,130,255,0.6)]">
                        <svg viewBox="0 0 24 24" className="h-6 w-6" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                          <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8Z" />
                          <path d="M14 3v5h5" />
                        </svg>
                      </div>
                      <p className="mt-4 break-all text-sm font-medium text-ink">{pdfFile.name}</p>
                      <p className="mt-1 font-sans text-[11px] tabular-nums text-mute">{formatBytes(pdfFile.size)}</p>
                      <div className="mt-5 flex items-center justify-center gap-3">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            fileInputRef.current?.click();
                          }}
                          className="rounded-lg border border-ink/15 bg-paper px-4 py-1.5 text-xs text-ink transition-colors hover:border-electric hover:text-electric"
                        >
                          Replace
                        </button>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setPdfFile(null);
                          }}
                          className="rounded-lg border border-ink/15 bg-paper px-4 py-1.5 text-xs text-ink transition-colors hover:border-alarm hover:text-alarm"
                        >
                          Remove
                        </button>
                      </div>
                    </div>
                  ) : (
                    <>
                      <div className="flex h-14 w-14 items-center justify-center rounded-2xl border border-electric/25 bg-paper text-electric shadow-[0_10px_24px_-14px_rgba(59,130,255,0.6)] transition-transform duration-300 group-hover/drop:-translate-y-1">
                        <svg viewBox="0 0 24 24" className="h-6 w-6" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                          <path d="M12 16V4" />
                          <path d="m7 9 5-5 5 5" />
                          <path d="M4 16v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2" />
                        </svg>
                      </div>
                      <p className="mt-5 text-[15px] font-medium text-ink">Drag and drop a PDF here</p>
                      <p className="mt-1 text-xs text-mute">PDF only</p>
                    </>
                  )}
                </div>
                {pdfError ? <p className="mt-3 text-xs text-alarm">{pdfError}</p> : null}
              </div>

              {/* REPO INPUT */}
              <div className="flex flex-col border-t border-line p-7 md:p-9 lg:border-t-0 lg:border-l">
                <div className="flex items-center justify-between">
                  <span className="font-sans text-[11px] font-medium tracking-[0.14em] text-electric uppercase">GitHub repository</span>
                </div>
                <h3 className="mt-4 font-display text-2xl font-medium text-ink">Paste a versioned repo URL</h3>
                <p className="mt-3 max-w-sm text-sm leading-relaxed text-mute">
                  The link needs to point at one commit, not a branch, so the code stays still while we
                  read it.
                </p>

                <div
                  onDragOver={(e) => {
                    e.preventDefault();
                    setDragRepo(true);
                  }}
                  onDragLeave={() => setDragRepo(false)}
                  onDrop={(e) => {
                    e.preventDefault();
                    setDragRepo(false);
                    const text = e.dataTransfer.getData("text/uri-list") || e.dataTransfer.getData("text/plain");
                    if (text) acceptRepoText(text.split("\n")[0]);
                  }}
                  className={`mt-6 rounded-2xl border-2 border-dashed p-4 transition-all duration-300 ${
                    dragRepo
                      ? "border-electric bg-sky shadow-[0_0_0_4px_rgba(59,130,255,0.12)]"
                      : repoTouched && repoError
                        ? "border-alarm/70 bg-alarm/5"
                        : repoComplete
                          ? "border-electric bg-sky"
                          : "border-ink/20 bg-fog focus-within:border-electric focus-within:bg-sky"
                  }`}
                >
                  <label htmlFor="repo-url" className="font-mono text-[10px] tracking-[0.16em] text-mute uppercase">
                    Repository URL
                  </label>
                  <input
                    id="repo-url"
                    type="url"
                    value={repoUrl}
                    onChange={(e) => acceptRepoText(e.target.value)}
                    onBlur={() => setRepoTouched(true)}
                    onPaste={(e) => {
                      const text = e.clipboardData.getData("text");
                      if (text.includes("\n")) {
                        e.preventDefault();
                        acceptRepoText(text.split(/\s+/)[0]);
                      }
                    }}
                    spellCheck={false}
                    autoComplete="off"
                    placeholder="https://github.com/owner/repo/tree/<commit>"
                    className="mt-2 w-full bg-transparent font-mono text-[13px] text-ink placeholder:text-mute/50 focus:outline-none"
                  />
                  <div className="mt-3 flex min-h-[18px] items-center gap-2 text-xs">
                    {repoComplete ? (
                      <span className="text-mint">✓ That link points at one commit. Good to go.</span>
                    ) : repoTouched && repoError ? (
                      <span className="text-alarm">{repoError}</span>
                    ) : (
                      <span className="text-mute/70">Waiting for a full URL that ends with a commit hash.</span>
                    )}
                  </div>
                </div>

                <div className="mt-5 rounded-2xl border border-line bg-fog p-4">
                  <p className="font-mono text-[10px] tracking-[0.16em] text-electric uppercase">How to get the right link</p>
                  <ol className="mt-3 space-y-2 text-xs leading-relaxed text-mute">
                    <li>
                      <span className="mr-1.5 font-sans font-medium text-electric">1.</span>
                      Open the repository on GitHub in your browser.
                    </li>
                    <li>
                      <span className="mr-1.5 font-sans font-medium text-electric">2.</span>
                      Open the Commits page, or use the branch selector, and pick the commit you want to
                      check. A full hash from the Commits page works best.
                    </li>
                    <li>
                      <span className="mr-1.5 font-sans font-medium text-electric">3.</span>
                      Copy the address bar. It must contain <span className="font-mono text-ink">/tree/</span>{" "}
                      right before the commit hash.
                    </li>
                  </ol>
                  <div className="mt-3 rounded-lg border border-line bg-paper px-3 py-2.5 font-mono text-[11px] break-all text-ink">
                    https://github.com/&lt;owner&gt;/&lt;repo&gt;/tree/&lt;commit-hash&gt;
                  </div>
                  <p className="mt-2.5 text-[11px] leading-relaxed text-mute/80">
                    Good: <span className="font-mono text-ink">.../tree/a2e0bb77ec7c1a25e8e0579ba517ffb41358b844</span>
                    <br />
                    Rejected: <span className="font-mono text-ink">.../tree/main</span>, bare repo links,
                    and links with extra folders after the hash.
                  </p>
                </div>
                {repoComplete ? (
                  <p className="mt-4 truncate font-mono text-[11px] text-mute">
                    commit {repoUrl.trim().split("/").pop()}
                  </p>
                ) : null}
              </div>
            </div>

            {/* SUBMIT */}
            <div className="reveal mt-8 flex flex-col items-start gap-4 sm:flex-row sm:items-center">
              <button
                type="button"
                onClick={handleSubmit}
                disabled={!canSubmit}
                className={`group inline-flex items-center gap-3 rounded-xl px-8 py-4 font-display text-base font-medium transition-all ${
                  canSubmit
                    ? "bg-ink text-paper hover:bg-electric"
                    : "cursor-not-allowed border border-line bg-fog text-mute/50"
                }`}
              >
                <span className="inline-block h-2 w-2 rounded-full bg-current" />
                Start discrepancy check
                <span className="transition-transform group-enabled:group-hover:translate-x-1">→</span>
              </button>
              <p className="text-xs leading-relaxed text-mute sm:max-w-sm">
                {!pdfFile && !repoComplete
                  ? "Add a paper PDF and a pinned repository URL to enable the button."
                  : !pdfFile
                    ? "Still needed: the research paper PDF."
                    : !repoComplete
                      ? "Still needed: a valid versioned repository URL."
                      : "Both inputs are ready. The check runs in the background while you stay on this page."}
              </p>
            </div>

            {submitError ? (
              <div className="mt-5 max-w-2xl rounded-xl border border-alarm/40 bg-alarm/5 p-4 text-sm leading-relaxed text-alarm">
                {submitError}
              </div>
            ) : null}

            {/* RESULTS */}
            <div ref={resultsRef} className="scroll-mt-8 pt-20">
              {phase === "done" && runData?.report ? (
                <ResultsTable
                  report={runData.report}
                  pdfName={runData.pdf_name}
                  repoUrl={runData.repo_url}
                  warnings={runData.warnings}
                  partialReasons={runData.partial_reasons}
                />
              ) : (
                <div className="rounded-3xl border border-dashed border-ink/15 bg-paper/80 px-6 py-14 text-center">
                  <p className="mx-auto max-w-xl font-display text-xl font-medium text-mute">
                    {phase === "processing"
                      ? "The check is running. The table will appear here when it finishes, and the page will scroll down to meet it."
                      : "Once a check finishes, the full comparison table lands in this spot. Every row will show what the paper claims, what the code holds, and how the two compare, with the quotes and line numbers attached."}
                  </p>
                </div>
              )}
            </div>
          </div>
        </div>
      </section>


      {/* ---------------- WHAT WE CHECK ---------------- */}
      <section className="relative z-10 overflow-hidden">
        <div className="mx-auto max-w-[1400px] px-6 py-24 md:px-10 md:py-32">
          <div ref={checkRef} className="grid gap-14 lg:grid-cols-[0.9fr_1.1fr]">
            <div className="lg:sticky lg:top-16 lg:self-start">
              <h2 className="reveal font-display text-4xl leading-[1.02] font-medium tracking-tight text-ink md:text-6xl">
                Two sources. One honest table.
              </h2>
              <p className="reveal mt-6 max-w-md text-base leading-relaxed text-mute">
                A paper and its repository rarely agree on every last detail. A learning rate gets rounded
                in the write up. A layer quietly drops out of a refactor. A metric was tuned on a slightly
                different split. None of that is proof of anything on its own, but all of it is worth
                knowing before you build on the work.
              </p>
              <p className="reveal mt-4 max-w-md text-base leading-relaxed text-mute">
                So we put the claims and the code next to each other and walk through them one by one.
                Every result in the final report points back to the exact place it was found.
              </p>
            </div>

            <div className="border-t border-line">
              {CHECKS.map((item, index) => {
                const open = openCheck === index;
                return (
                  <div
                    key={item.title}
                    className="reveal-x group border-b border-line"
                    style={{ ["--reveal-delay" as string]: `${index * 60}ms` }}
                  >
                    <button
                      type="button"
                      onClick={() => setOpenCheck(open ? null : index)}
                      aria-expanded={open}
                      className="flex w-full items-baseline gap-5 py-6 text-left md:gap-8"
                    >
                      <span className="font-sans text-[12px] font-medium tabular-nums text-electric">{String(index + 1).padStart(2, "0")}</span>
                      <span className="flex-1">
                        <span className="link-underline font-display text-xl font-medium tracking-tight text-ink md:text-2xl">
                          {item.title}
                        </span>
                        <span className="mt-1.5 block text-sm leading-relaxed text-mute">{item.intro}</span>
                      </span>
                      <span
                        className={`text-lg text-lavender transition-transform duration-500 ${open ? "rotate-45 text-electric" : "group-hover:translate-x-1"}`}
                      >
                        +
                      </span>
                    </button>
                    <div
                      className="grid transition-[grid-template-rows] duration-500 ease-out"
                      style={{ gridTemplateRows: open ? "1fr" : "0fr" }}
                    >
                      <div className="overflow-hidden">
                        <p className="max-w-xl pb-7 pl-[2.4rem] text-[15px] leading-relaxed text-ink/70 md:pl-[3.4rem]">
                          {item.body}
                        </p>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </section>

      {/* ---------------- HOW IT WORKS ---------------- */}
      <section className="relative z-10 border-t border-line bg-paper/70">
        <div className="mx-auto max-w-[1400px] px-6 py-24 md:px-10 md:py-32">
          <div ref={stepsRef}>
            <div className="max-w-2xl">
              <h2 className="reveal font-display text-4xl leading-[1.02] font-medium tracking-tight text-ink md:text-6xl">
                Three steps, in plain words.
              </h2>
              <p className="reveal mt-6 text-base leading-relaxed text-mute">
                There is nothing to set up and nothing to install. You bring the two things you already
                have, the paper and the repository, and we do the reading in between. Here is what happens
                after you press the button.
              </p>
            </div>

            <div className="mt-16">
              {STEPS.map((step, index) => (
                <div
                  key={step.n}
                  className="reveal group grid gap-4 border-t border-line py-10 md:grid-cols-[160px_1fr] md:gap-10"
                  style={{ ["--reveal-delay" as string]: `${index * 90}ms` }}
                >
                  <div className="flex items-start gap-4">
                    <span className="font-display text-5xl font-medium tracking-tight text-lavender/60 transition-colors duration-500 group-hover:text-electric md:text-6xl">
                      {step.n}
                    </span>
                  </div>
                  <div>
                    <h3 className="font-display text-2xl font-medium tracking-tight text-ink md:text-3xl">
                      {step.title}
                    </h3>
                    <p className="mt-4 max-w-2xl text-[15px] leading-relaxed text-mute">{step.body}</p>
                  </div>
                </div>
              ))}
              <div className="border-t border-line" />
            </div>

            <div ref={statsRef} className="mt-20 grid gap-10 md:grid-cols-3 md:gap-6">
              {STATS.map((stat, index) => (
                <div
                  key={stat.label}
                  className="reveal border-l border-line pl-6"
                  style={{ ["--reveal-delay" as string]: `${index * 110}ms` }}
                >
                  <div className="font-display text-5xl font-medium tracking-tight text-ink">
                    <CountUp to={stat.value} />
                  </div>
                  <div className="mt-1 font-sans text-[11px] font-medium tracking-[0.14em] text-electric uppercase">{stat.label}</div>
                  <p className="mt-3 max-w-xs text-sm leading-relaxed text-mute">{stat.body}</p>
                </div>
              ))}
            </div>
          </div>
        </div>
      </section>

      {/* ---------------- QUESTIONS ---------------- */}
      <section className="relative z-10 border-t border-line bg-paper/70">
        <div className="mx-auto max-w-[1400px] px-6 py-24 md:px-10 md:py-28">
          <div ref={detailsRef} className="grid gap-12 lg:grid-cols-[0.8fr_1.2fr]">
            <div>
              <h2 className="reveal font-display text-4xl leading-[1.02] font-medium tracking-tight text-ink md:text-5xl">
                Questions people ask first.
              </h2>
              <p className="reveal mt-5 max-w-sm text-base leading-relaxed text-mute">
                A few things that come up before a first run.
              </p>
            </div>
            <div className="border-t border-line">
              {DETAILS.map((item, index) => {
                const open = openDetail === index;
                return (
                  <div key={item.q} className="reveal border-b border-line">
                    <button
                      type="button"
                      onClick={() => setOpenDetail(open ? null : index)}
                      aria-expanded={open}
                      className="flex w-full items-center gap-4 py-5 text-left"
                    >
                      <span className="flex-1 font-display text-lg font-medium text-ink md:text-xl">{item.q}</span>
                      <span
                        className={`text-lg text-lavender transition-transform duration-500 ${open ? "rotate-45 text-electric" : ""}`}
                      >
                        +
                      </span>
                    </button>
                    <div
                      className="grid transition-[grid-template-rows] duration-500 ease-out"
                      style={{ gridTemplateRows: open ? "1fr" : "0fr" }}
                    >
                      <div className="overflow-hidden">
                        <p className="max-w-2xl pb-6 text-[15px] leading-relaxed text-mute">{item.a}</p>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </section>

      {/* ---------------- FOOTER ---------------- */}
      <footer className="relative z-10 border-t border-line bg-paper/60">
        <div className="mx-auto flex max-w-[1400px] flex-col gap-8 px-6 py-12 md:flex-row md:items-end md:justify-between md:px-10">
          <div>
            <p className="font-display text-3xl font-medium tracking-tight text-ink">FraudSearch</p>
            <p className="mt-2 max-w-md text-sm leading-relaxed text-mute">
              A reading aid for research. It shows where a paper and its code disagree. It does not decide
              intent, and it is not an accusation.
            </p>
          </div>
          <div className="font-mono text-[10px] tracking-[0.16em] text-mute/70 uppercase">
            <p>Common Format v1.2.0 · Report schema v1.2.0</p>
          </div>
        </div>
      </footer>
    </div>
  );
}
