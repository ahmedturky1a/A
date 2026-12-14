import { AbsoluteFill, Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";

export type TextLine = {
  text: string;
  start: number; // seconds
  end: number;
  style: "title" | "subtitle" | "lower_third" | "cta" | "kinetic";
};

export type MotionSceneProps = {
  width: number;
  height: number;
  fps: number;
  duration: number;
  background: string;
  backgroundTo: string;
  textColor: string;
  accentColor: string;
  fontFamily: string;
  direction: "rtl" | "ltr";
  lines: TextLine[];
  logo: string | null; // file name inside public/ (copied there by the backend)
};

export const defaultProps: MotionSceneProps = {
  width: 1920, height: 1080, fps: 30, duration: 5, background: "#0F172A", backgroundTo: "#1E3A8A",
  textColor: "#FFFFFF", accentColor: "#F59E0B", fontFamily: "DejaVu Sans", direction: "rtl",
  lines: [{ text: "مرحباً بكم", start: 0.2, end: 4.6, style: "title" }], logo: null,
};

const Line: React.FC<{ line: TextLine; p: MotionSceneProps }> = ({ line, p }) => {
  const frame = useCurrentFrame();
  const { fps, height } = useVideoConfig();
  const f0 = Math.round(line.start * fps);
  const f1 = Math.round(line.end * fps);
  if (frame < f0 || frame > f1) return null;
  const local = frame - f0;
  const enter = spring({ frame: local, fps, config: { damping: 14, mass: 0.6 } });
  const exit = interpolate(frame, [f1 - 8, f1], [1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const base = height * (line.style === "title" ? 0.085 : line.style === "cta" ? 0.07 : 0.05);
  const common: React.CSSProperties = {
    fontFamily: p.fontFamily, color: p.textColor, direction: p.direction, fontWeight: 700,
    opacity: Math.min(enter, exit), textShadow: "0 4px 18px rgba(0,0,0,.45)", lineHeight: 1.25,
  };
  if (line.style === "lower_third") {
    const slide = interpolate(enter, [0, 1], [p.direction === "rtl" ? 120 : -120, 0]);
    return (
      <AbsoluteFill style={{ justifyContent: "flex-end", alignItems: p.direction === "rtl" ? "flex-end" : "flex-start",
                             padding: height * 0.08 }}>
        <div style={{ ...common, fontSize: base, background: p.accentColor, padding: "0.3em 0.8em", borderRadius: 8,
                      transform: `translateX(${slide}px)` }}>{line.text}</div>
      </AbsoluteFill>
    );
  }
  if (line.style === "kinetic") {
    const words = line.text.split(/\s+/);
    return (
      <AbsoluteFill style={{ justifyContent: "center", alignItems: "center", flexDirection: "row", flexWrap: "wrap",
                             gap: base * 0.3, padding: "0 8%", direction: p.direction }}>
        {words.map((w, i) => {
          const s = spring({ frame: local - i * 4, fps, config: { damping: 12 } });
          return <span key={i} style={{ ...common, fontSize: base, display: "inline-block",
                                        transform: `translateY(${(1 - s) * 40}px) scale(${0.8 + 0.2 * s})`,
                                        opacity: Math.min(s, exit) }}>{w}</span>;
        })}
      </AbsoluteFill>
    );
  }
  const y = line.style === "subtitle" ? "flex-end" : "center";
  return (
    <AbsoluteFill style={{ justifyContent: y, alignItems: "center", padding: "0 8%", paddingBottom: height * 0.1 }}>
      <div style={{ ...common, fontSize: base, textAlign: "center", transform: `scale(${0.85 + 0.15 * enter})`,
                    ...(line.style === "cta" ? { background: p.accentColor, padding: "0.25em 0.9em", borderRadius: 999 } : {}) }}>
        {line.text}
      </div>
    </AbsoluteFill>
  );
};

export const MotionScene: React.FC<MotionSceneProps> = (p) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const angle = interpolate(frame, [0, durationInFrames], [120, 160]);
  return (
    <AbsoluteFill style={{ background: `linear-gradient(${angle}deg, ${p.background}, ${p.backgroundTo})` }}>
      {p.lines.map((l, i) => <Line key={i} line={l} p={p} />)}
      {p.logo ? (
        <Img src={staticFile(p.logo)} style={{ position: "absolute", top: p.height * 0.04,
              [p.direction === "rtl" ? "left" : "right"]: p.height * 0.04, width: p.width * 0.12 }} />
      ) : null}
    </AbsoluteFill>
  );
};
