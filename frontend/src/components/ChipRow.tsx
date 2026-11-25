export default function ChipRow({ chips, onPick }: { chips: string[]; onPick: (label: string) => void }) {
  if (chips.length === 0) return null;
  return (
    <div className="flex flex-wrap gap-2 px-5 pb-3" aria-label="Suggested replies">
      {chips.slice(0, 4).map((c) => (
        <button
          key={c}
          type="button"
          onClick={() => onPick(c)}
          className="min-h-tap rounded-full border border-line-strong bg-white px-3.5 text-[13px] font-semibold text-ink hover:bg-ground"
        >
          {c}
        </button>
      ))}
    </div>
  );
}
