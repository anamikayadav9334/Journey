import { useParams } from "react-router-dom";

export default function Placeholder({ title }: { title: string }) {
  const params = useParams();
  const detail = Object.values(params).filter(Boolean).join(" / ");
  return (
    <section className="mx-auto max-w-2xl">
      <h1 className="text-2xl font-bold">{title}</h1>
      {detail && <p className="mt-1 font-mono text-sm text-ink/60">{detail}</p>}
      <p className="mt-2 text-ink/70">Coming in a later phase.</p>
    </section>
  );
}
