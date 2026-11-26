import { useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import type { DevPhoto } from "../api/types";

/** Dev-only contact sheet (section 25): reject anything with hotel names, logos, signage,
 *  or a recognisable real hotel; a replacement is picked automatically. */
export default function PhotoReview() {
  const [photos, setPhotos] = useState<DevPhoto[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  useEffect(() => {
    api.devPhotos().then((r) => setPhotos(r.photos)).catch((e: Error) => setMsg(e.message));
  }, []);

  async function reject(file: string) {
    setBusy(file);
    setMsg(null);
    try {
      const r = await api.rejectPhoto(file);
      setPhotos((ps) => (ps ?? []).map((p) => (p.file === file ? { ...p, ...r } : p)).filter((p) => p.file !== file || r.replaced));
      setMsg(r.replaced ? `Replaced ${file}` : `No more candidates for ${file}; removed.`);
    } catch (e) {
      setMsg(e instanceof ApiError ? e.message : "Couldn't replace that photo.");
    } finally {
      setBusy(null);
    }
  }

  const groups = new Map<string, DevPhoto[]>();
  for (const p of photos ?? []) {
    const slug = p.file.split("/")[0];
    groups.set(slug, [...(groups.get(slug) ?? []), p]);
  }

  return (
    <div className="mx-auto flex max-w-[1200px] flex-col gap-6 px-4 py-7 sm:px-7">
      <div>
        <h1 className="m-0 text-3xl font-bold">Photo review (dev)</h1>
        <p className="mt-1 text-sm text-muted">
          Reject anything showing hotel names, logos, signage or a recognisable real hotel. {photos?.length ?? 0} photos.
        </p>
        {msg && <p role="status" className="m-0 text-sm font-semibold text-accent-dark">{msg}</p>}
      </div>
      {[...groups.entries()].map(([slug, list]) => (
        <section key={slug} aria-label={slug}>
          <h2 className="mb-2 mt-0 text-lg">{slug}</h2>
          <ul className="m-0 grid list-none grid-cols-2 gap-3 p-0 md:grid-cols-4">
            {list.map((p) => (
              <li key={p.file} className="panel overflow-hidden">
                <img src={p.url} alt={p.tags} className="h-36 w-full object-cover" loading="lazy" />
                <div className="flex flex-col gap-1 p-2 text-xs">
                  <span className="font-semibold">{p.file.split("/")[1]}</span>
                  <span className="text-muted">
                    by {p.photographer} · <a href={p.page_url} target="_blank" rel="noreferrer">Pixabay</a>
                  </span>
                  <button type="button" className="btn-secondary mt-1" disabled={busy !== null} onClick={() => reject(p.file)}>
                    {busy === p.file ? "Replacing…" : "Reject"}
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}
