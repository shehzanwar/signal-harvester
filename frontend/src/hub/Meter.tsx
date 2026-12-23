/** One labelled bar. */
export function Meter({ label, value, max, shown }: { label: string; value: number; max: number; shown?: string }) {
  return (
    <div className="meter">
      <span>{label}</span>
      <span><i style={{ width: `${max ? Math.max(0, (value / max) * 100) : 0}%` }} /></span>
      <b>{shown ?? value}</b>
    </div>
  );
}
