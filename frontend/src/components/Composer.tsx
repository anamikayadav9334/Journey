import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { SendIcon } from "./Icons";

export const MAX_CHARS = 1000;

interface Props {
  onSend: (text: string) => void;
  initial?: string;
  disabled?: boolean;
}

export default function Composer({ onSend, initial = "", disabled = false }: Props) {
  const [text, setText] = useState(initial);
  useEffect(() => setText(initial), [initial]);

  const left = MAX_CHARS - text.length;
  const tooLong = left < 0;

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!text.trim() || tooLong || disabled) return;
    onSend(text);
    setText("");
  }

  return (
    <form onSubmit={submit} className="flex items-center gap-2.5 border-t border-line px-4 py-3.5">
      {/* Photo upload arrives in Phase 7, voice in Phase 9 (mockup positions kept free). */}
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
          placeholder="Type your message…"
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
      <button
        type="submit"
        aria-label="Send"
        disabled={disabled || tooLong || !text.trim()}
        className="flex h-11 w-11 items-center justify-center rounded-xl bg-accent text-white hover:bg-accent-dark disabled:opacity-50"
      >
        <SendIcon />
      </button>
    </form>
  );
}
