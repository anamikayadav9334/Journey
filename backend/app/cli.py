"""Terminal chat with Journey: `python -m app.cli` (from backend/).

Shows the reply, chips and a one-line trace per turn. Commands:
  /state  show trip state     /trace  full trace of the last turn
  /new    start a new session /quit   exit
  /hold   tap "Hold for 24 hours" (structured action, no LLM)
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from app.config import get_settings
from app.core.money import format_inr
from app.core.pipeline import Pipeline, TurnResult
from app.db import dispose_engine, get_sessionmaker
from app.models import Session
from app.services.runtime import build_services

DIM, BOLD, TEAL, AMBER, RESET = "\033[2m", "\033[1m", "\033[36m", "\033[33m", "\033[0m"


async def new_session(sm):
    async with sm() as s, s.begin():
        row = Session(
            guest_name="Demo Guest", guest_phone_masked="+91 900XXXXX01", user_agent="cli"
        )
        s.add(row)
        await s.flush()
        return row.id


def show(r: TurnResult, debug: bool) -> None:
    if r.text:
        print(f"\n{TEAL}{BOLD}Journey:{RESET} {r.text}")
    for c in r.cards:
        total = format_inr(c["total_paise"]) if c.get("total_paise") else ""
        print(f"  {AMBER}[{c['kind']}]{RESET} {c['title']} · {c['subtitle']} {total}")
    if r.chips:
        print("  " + "  ".join(f"[{c}]" for c in r.chips))
    if debug:
        t = r.trace
        u = (t.get("understand") or {}).get("result") or {}
        tools = ", ".join(
            f"{x['tool']}{'' if x['ok'] else '!'}({x['ms']}ms)" for x in t.get("tools", [])
        )
        plan = (t.get("plan") or {}).get("next_action")
        print(
            f"{DIM}  route={t.get('route')} intent={u.get('intent')} plan={plan} "
            f"tools=[{tools}] reply={t.get('reply_source')} "
            f"grounding={((t.get('respond') or {}).get('violations') or 'ok')} "
            f"{t.get('total_ms')}ms{RESET}"
        )


async def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(description="Chat with Journey in the terminal")
    ap.add_argument("--quiet", action="store_true", help="hide the per-turn trace line")
    ap.add_argument("--script", help="file with one guest message per line (non-interactive)")
    args = ap.parse_args(argv)

    settings = get_settings()
    sm = get_sessionmaker()
    services = await build_services(settings, sm)
    if services.llm is None:
        print(f"{AMBER}No Gemini key/models configured: running templates only.{RESET}")
    pipe = Pipeline(services)
    sid = await new_session(sm)
    print(f"{DIM}Demo with fictional data. Session {sid}. /quit to exit.{RESET}")

    async def queued(eta: float) -> None:
        print(f"{DIM}  Journey is thinking… (queued ~{eta:.0f}s){RESET}")

    lines = Path(args.script).read_text().splitlines() if args.script else None  # noqa: ASYNC240
    last: TurnResult | None = None
    while True:
        if lines is not None:
            if not lines:
                break
            msg = lines.pop(0).strip()
            print(f"\n{BOLD}You:{RESET} {msg}")
        else:
            try:
                prompt = f"\n{BOLD}You:{RESET} "
                msg = (await asyncio.to_thread(input, prompt)).strip()
            except (EOFError, KeyboardInterrupt):
                break
        if not msg:
            continue
        if msg == "/quit":
            break
        if msg == "/new":
            sid = await new_session(sm)
            print(f"{DIM}New session {sid}{RESET}")
            continue
        if msg == "/state":
            print(json.dumps(last.state if last else {}, indent=2, default=str))
            continue
        if msg == "/trace":
            print(json.dumps(last.trace if last else {}, indent=2, default=str))
            continue
        try:
            if msg == "/hold":
                last = await pipe.handle(sid, action={"action": "hold", "payload": {}})
            else:
                last = await pipe.handle(sid, text=msg, on_queued=queued)
        except Exception as exc:  # e.g. the DB connection dropped: report and keep chatting
            print(f"{AMBER}  (error: {type(exc).__name__}: {str(exc)[:120]} — try again){RESET}")
            continue
        show(last, debug=not args.quiet)
    await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
