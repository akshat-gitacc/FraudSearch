type Props = { className?: string };

/** Soft daylight mountain backdrop drawn with SVG, plus a pale halftone field. */
export default function HeroBackdrop({ className = "" }: Props) {
  return (
    <div className={`pointer-events-none absolute inset-0 overflow-hidden ${className}`} aria-hidden="true">
      <svg
        className="absolute inset-0 h-full w-full"
        viewBox="0 0 1440 820"
        preserveAspectRatio="xMidYMax slice"
        role="presentation"
      >
        <defs>
          <linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#e8eaee" />
            <stop offset="55%" stopColor="#e3eaf8" />
            <stop offset="100%" stopColor="#d8e2f3" />
          </linearGradient>
          <linearGradient id="peakLight" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stopColor="#f4f5f8" />
            <stop offset="45%" stopColor="#c9dbf5" />
            <stop offset="100%" stopColor="#93b2e8" />
          </linearGradient>
          <linearGradient id="peakMid" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stopColor="#d7e4f8" />
            <stop offset="100%" stopColor="#a9c0ea" />
          </linearGradient>
          <linearGradient id="peakDark" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#b9ccec" />
            <stop offset="100%" stopColor="#dbe6f7" />
          </linearGradient>
          <linearGradient id="fadeBottom" x1="0" y1="0" x2="0" y2="1">
            <stop offset="55%" stopColor="#e8eaee" stopOpacity="0" />
            <stop offset="100%" stopColor="#e8eaee" stopOpacity="1" />
          </linearGradient>
          <pattern id="halftone" width="10" height="10" patternUnits="userSpaceOnUse">
            <circle cx="2" cy="2" r="1.2" fill="#3b82ff" />
          </pattern>
          <mask id="dotMask">
            <rect width="1440" height="820" fill="url(#dotGrad)" />
          </mask>
          <linearGradient id="dotGrad" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stopColor="#fff" stopOpacity="0.75" />
            <stop offset="55%" stopColor="#fff" stopOpacity="0.25" />
            <stop offset="100%" stopColor="#fff" stopOpacity="0" />
          </linearGradient>
        </defs>

        <rect width="1440" height="820" fill="url(#sky)" />

        {/* far ridge */}
        <path
          d="M0 640 L140 560 L260 600 L380 500 L500 560 L620 470 L740 540 L880 440 L1010 520 L1140 430 L1280 520 L1440 470 L1440 820 L0 820 Z"
          fill="#dfe9fa"
          opacity="0.9"
        />

        {/* halftone field behind the peak */}
        <g mask="url(#dotMask)" opacity="0.5">
          <path
            d="M0 520 L180 430 L340 470 L520 330 L640 250 L760 320 L880 220 L1010 320 L1440 380 L1440 560 L0 560 Z"
            fill="url(#halftone)"
          />
        </g>

        {/* main peak */}
        <path d="M610 690 L790 250 L860 150 L900 70 L950 150 L1000 200 L1090 330 L1250 690 Z" fill="url(#peakLight)" />
        <path d="M860 150 L900 70 L950 150 L1000 200 L965 300 L920 240 L880 300 L840 220 Z" fill="#eef0f4" opacity="0.7" />
        <path d="M900 70 L1090 330 L1250 690 L1010 690 L985 430 L950 300 L965 460 L900 340 L880 200 Z" fill="#a8c0ea" opacity="0.5" />
        <path d="M610 690 L790 250 L840 220 L860 400 L800 520 L760 470 L720 600 L660 560 Z" fill="#c7d9f5" opacity="0.6" />

        {/* secondary ridges */}
        <path d="M300 700 L470 380 L560 460 L640 360 L760 700 Z" fill="url(#peakMid)" opacity="0.8" />
        <path d="M1040 700 L1180 400 L1260 500 L1350 420 L1440 560 L1440 700 Z" fill="url(#peakMid)" opacity="0.55" />

        {/* foreground ridge */}
        <path
          d="M0 720 L120 620 L260 690 L420 560 L540 660 L690 600 L820 700 L980 620 L1140 700 L1300 610 L1440 680 L1440 820 L0 820 Z"
          fill="url(#peakDark)"
        />
        <path
          d="M0 780 L200 700 L420 760 L640 690 L860 770 L1080 700 L1300 780 L1440 740 L1440 820 L0 820 Z"
          fill="#e6eefb"
        />

        <rect width="1440" height="820" fill="url(#fadeBottom)" />
      </svg>
    </div>
  );
}
