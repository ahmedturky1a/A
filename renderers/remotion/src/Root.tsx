import { Composition } from "remotion";
import { MotionScene, MotionSceneProps, defaultProps } from "./MotionScene";

// One composition whose size, fps and length come from the props the backend sends (--props=file.json).
export const RemotionRoot: React.FC = () => (
  <Composition
    id="MotionScene"
    component={MotionScene}
    defaultProps={defaultProps}
    width={1920}
    height={1080}
    fps={30}
    durationInFrames={150}
    calculateMetadata={({ props }: { props: MotionSceneProps }) => ({
      width: props.width,
      height: props.height,
      fps: props.fps,
      durationInFrames: Math.max(1, Math.round(props.duration * props.fps)),
    })}
  />
);
