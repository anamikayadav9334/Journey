import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { MIC_ERRORS, recognizerCtor, type Recognizer } from "../lib/voice";
import { AttachIcon, MicIcon, SendIcon } from "./Icons";

export const MAX_CHARS = 1000;
export const MAX_PHOTO_BYTES = 4 * 1024 * 1024;
const PHOTO_TYPES = ["image/jpeg", "image/png", "image/webp"];

interface Props {
  onSend: (text: string, opts?: { voice?: boolean }) => void;
  onSendPhoto?: (file: File, text: string) => Promise<void>;
  initial?: string;
  disabled?: boolean;
}

export function photoProblem(file: File): string | null {
  if (!PHOTO_TYPES.includes(file.type)) return "Please choose a JPEG, PNG or WebP photo.";
  if (file.size > MAX_PHOTO_BYTES) return "Photos can be up to 4 MB.";
  return null;
}

export default function Composer({ onSend, onSendPhoto, initial = "", disabled = false }: Props) {
  const [text, setText] = useState(initial);
  const [photo, setPhoto] = useState<File | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const [listening, setListening] = useState(false);
  const recRef = useRef<Recognizer | null>(null);
  const viaVoice = useRef(false);
  const Rec = recognizerCtor();
  useEffect(() => setText(initial), [initial]);
  useEffect(() => () => recRef.current?.abort(), []);

  function toggleMic() {
    if (!Rec) return;
    if (listening) {
      recRef.current?.stop();
      return;
    }
    setError(null);
    const rec = new Rec();
    rec.lang = "en-IN";
    rec.interimResults = true;
    rec.continuous = false;
    const before = text.trim();
    rec.onresult = (e) => {
      let heard = "";
      for (let i = 0; i < e.results.length; i++) heard += e.results[i][0].transcript;
      viaVoice.current = true;
      setText([before, heard.trim()].filter(Boolean).join(" ").slice(0, MAX_CHARS));
    };
    rec.onerror = (e) => setError(MIC_ERRORS[e.error] ?? "Voice didn't work. Please type instead.");
    rec.onend = () => setListening(false);
    recRef.current = rec;
    setListening(true);
    try {
      rec.start();
    } catch {
      setListening(false);
    }
  }
  useEffect(() => {
    if (!photo) return setPreview(null);
    const url = URL.createObjectURL(photo);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [photo]);

  const left = MAX_CHARS - text.length;
  const tooLong = left < 0;
  const canSend = !disabled && !tooLong && !sending && (!!text.trim() || !!photo);

  function pick(f: File | undefined) {
    setError(null);
    if (!f) return;
    const problem = photoProblem(f);
    if (problem) return setError(problem);
    setPhoto(f);
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!canSend) return;
    setError(null);
    if (photo && onSendPhoto) {
      setSending(true);
      try {
        await onSendPhoto(photo, text);
        setPhoto(null);
        setText("");
        if (fileRef.current) fileRef.current.value = "";
      } catch (err) {
        setError(err instanceof Error ? err.message : "Couldn't send the photo.");
      } finally {
        setSending(false);
      }
      return;
    }
    recRef.current?.stop();
    onSend(text, viaVoice.current ? { voice: true } : undefined);
    viaVoice.current = false;
    setText("");
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-2 border-t border-line px-4 py-3.5">
      {(preview || error) && (
        <div className="flex items-center gap-3">
          {preview && (
            <div className="relative">
              <img src={preview} alt="Photo to send" className="h-16 w-24 rounded-lg object-cover" />
              <button
                type="button"
                onClick={() => {
                  setPhoto(null);
                  if (fileRef.current) fileRef.current.value = "";
                }}
                className="absolute -right-2 -top-2 flex h-6 w-6 items-center justify-center rounded-full bg-ink text-xs text-white"
                aria-label="Remove photo"
              >
                ×
              </button>
            </div>
          )}
          {error && (
            <p role="alert" className="m-0 text-xs font-semibold text-danger">
              {error}
            </p>
          )}
        </div>
      )}
      <div className="flex items-center gap-2.5">
        {onSendPhoto && (
          <>
            <input
              ref={fileRef}
              id="photo"
              type="file"
              accept={PHOTO_TYPES.join(",")}
              className="sr-only"
              onChange={(e) => pick(e.target.files?.[0])}
            />
            <label
              htmlFor="photo"
              title="Send a photo of a place you like"
              className="flex h-11 w-11 shrink-0 cursor-pointer items-center justify-center rounded-xl border border-line bg-white text-[#3F5049] hover:bg-ground"
            >
              <AttachIcon />
              <span className="sr-only">Attach a photo</span>
            </label>
          </>
        )}
        <label htmlFor="msg" className="sr-only">
          Message
        </label>
        <div className="relative min-w-0 flex-1">
          <input
            id="msg"
            type="text"
            autoComplete="off"
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder={
              listening ? "Listening…" : photo ? "Add a note (optional)…" : "Type your message, or send a photo…"
            }
            aria-describedby={left < 200 ? "msg-count" : undefined}
            aria-invalid={tooLong}
            className="h-11 w-full rounded-xl border border-line-strong px-3.5 text-[15px] text-ink placeholder:text-muted"
          />
          {left < 200 && (
            <span
              id="msg-count"
              className={`absolute -top-5 right-1 text-[11px] font-semibold ${tooLong ? "text-danger" : "text-muted"}`}
            >
              {tooLong ? `${-left} characters over the limit` : `${left} characters left`}
            </span>
          )}
        </div>
        {Rec && (
          <button
            type="button"
            onClick={toggleMic}
            disabled={disabled}
            aria-pressed={listening}
            aria-label={listening ? "Stop listening" : "Speak your message"}
            title="Tap to talk (voice works best in Chrome)"
            className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border ${
              listening ? "border-danger bg-danger-bg text-danger" : "border-line bg-white text-[#3F5049] hover:bg-ground"
            }`}
          >
            <MicIcon />
          </button>
        )}
        <button
          type="submit"
          aria-label={sending ? "Sending photo" : "Send"}
          disabled={!canSend}
          className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-accent text-white hover:bg-accent-dark disabled:opacity-50"
        >
          <SendIcon />
        </button>
      </div>
    </form>
  );
}
