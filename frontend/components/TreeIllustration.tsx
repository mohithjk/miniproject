import { FallingPetals } from "@/components/FallingPetals";
import { AnimatedRope } from "@/components/AnimatedRope";

export function TreeIllustration() {
  return (
    <div
      className="tree-illustration"
      style={{
        position: "relative",
        background: "transparent",
      }}
    >
      <AnimatedRope />
      <FallingPetals />
    </div>
  );
}
