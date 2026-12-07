export function JobProgress({ percent, label }: { percent: number; label: string }) {
  return (
    <div className="mt-2 flex items-center gap-2">
      <div className="h-1.5 w-48 overflow-hidden rounded-full bg-muted/30">
        <div
          className={`h-full rounded-full bg-accent transition-all duration-500 ${
            percent === 0 ? "animate-pulse" : ""
          }`}
          style={{ width: `${Math.max(percent, 6)}%` }}
        />
      </div>
      <span className="text-xs text-muted">{label}</span>
    </div>
  );
}