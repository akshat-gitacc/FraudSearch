import { useMemo } from "react";

type Props = {
  className?: string;
  nodes?: number;
  seed?: number;
};

type Point = { x: number; y: number; r: number; glow: boolean; delay: number };
type Edge = { a: Point; b: Point };

/** Small deterministic random generator, so the graph is stable between renders. */
function makeRandom(seed: number) {
  let s = (seed * 9301 + 49297) % 233280;
  return () => {
    s = (s * 9301 + 49297) % 233280;
    return s / 233280;
  };
}

function buildGraph(count: number, seed: number, width = 1440, height = 900) {
  const rand = makeRandom(seed);
  const pts: Point[] = Array.from({ length: count }, () => ({
    x: 30 + rand() * (width - 60),
    y: 30 + rand() * (height - 60),
    r: 1 + rand() * 1.3,
    glow: rand() < 0.16,
    delay: rand() * 7,
  }));
  const edges: Edge[] = [];
  const maxDist = 240;
  for (let i = 0; i < pts.length; i++) {
    const links = 1 + Math.floor(rand() * 3);
    pts
      .map((p, j) => ({ j, d: Math.hypot(p.x - pts[i].x, p.y - pts[i].y) }))
      .filter((o) => o.j !== i && o.d < maxDist)
      .sort((a, b) => a.d - b.d)
      .slice(0, links)
      .forEach(({ j }) => {
        if (i < j) edges.push({ a: pts[i], b: pts[j] });
      });
  }
  return { pts, edges };
}

/** A faint blue node graph with a few softly pulsing nodes. */
export default function NeuralBackdrop({ className = "", nodes = 38, seed = 11 }: Props) {
  const { pts, edges } = useMemo(() => buildGraph(nodes, seed), [nodes, seed]);
  const plain = useMemo(() => pts.filter((p) => !p.glow), [pts]);
  const glowing = useMemo(() => pts.filter((p) => p.glow), [pts]);

  return (
    <div className={`pointer-events-none absolute inset-0 overflow-hidden ${className}`} aria-hidden="true">
      <svg
        className="h-full w-full"
        viewBox="0 0 1440 900"
        preserveAspectRatio="xMidYMid slice"
        role="presentation"
      >
        <g stroke="#3b82ff" strokeWidth="1" strokeOpacity="0.085">
          {edges.map((edge, i) => (
            <line key={i} x1={edge.a.x} y1={edge.a.y} x2={edge.b.x} y2={edge.b.y} />
          ))}
        </g>
        <g fill="#3b82ff" fillOpacity="0.22">
          {plain.map((p, i) => (
            <circle key={i} cx={p.x} cy={p.y} r={p.r} />
          ))}
        </g>
        {glowing.map((p, i) => (
          <g
            key={`g${i}`}
            className="neural-glow"
            style={{ animationDelay: `${p.delay.toFixed(2)}s` }}
            fill="#3b82ff"
          >
            <circle cx={p.x} cy={p.y} r={7} fillOpacity="0.1" />
            <circle cx={p.x} cy={p.y} r={p.r + 0.4} fillOpacity="0.7" />
          </g>
        ))}
      </svg>
    </div>
  );
}
