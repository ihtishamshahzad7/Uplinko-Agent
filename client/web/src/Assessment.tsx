import type { Assessment as A } from "./api";
import { Severity } from "./ui";

/** Result for a pair of paths, with the recommended next step. */
export function AssessmentBox({ a }: { a: A }) {
  return (
    <section className={`rounded-lg border p-4 ${a.severity === "none" ? "border-line bg-surface" : a.severity === "minor" ? "border-line bg-warn-bg" : "border-down bg-down-bg"}`}>
      <h2 className="flex flex-wrap items-center gap-2">{a.headline}{a.severity !== "none" && <Severity value={a.severity} />}</h2>
      <p className="mt-1 max-w-[80ch]">{a.action}</p>
    </section>
  );
}
