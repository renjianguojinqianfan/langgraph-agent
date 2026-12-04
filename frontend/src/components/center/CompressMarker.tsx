import { compressMarkerText } from "../../lib/markers";
import type { TraceMarker } from "../../types";

export function CompressMarker({ marker }: { marker: TraceMarker }) {
  const d = marker.data;
  return (
    <div className="px-1 py-1 text-machine text-tertiary">
      {compressMarkerText(d)}
      {d.strategy ? `，策略 ${d.strategy}` : ""}
    </div>
  );
}
