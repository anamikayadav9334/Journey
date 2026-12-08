# Journey

A grounded, conversational hotel-booking AI agent for six fictional Indian properties
(Goa, Udaipur, Manali, Alleppey). Guests chat in English or Hinglish, by text, voice or
photo; Journey finds a stay, quotes an exact price, holds the room for 24 hours and takes
a **demo** payment. Staff watch every turn on an admin dashboard and can take over a chat.

**Live demo:** https://journey-yr4x.onrender.com (guest chat) ·
https://journey-yr4x.onrender.com/admin (dashboard). Free hosting: the first visit after
idle can take 30-60 s to wake up.

**Demo** (plays automatically, muted, 2.5× speed, ~2.5 min). Click it for the full
6.5-minute video with narration on Loom.

[![Journey demo: click to watch the full video on Loom](docs/demo-preview.gif)](https://www.loom.com/share/6a7379284fd544e092d0497818e0c978)

**Architecture walkthrough (animated, ~4 min):** https://journey-yr4x.onrender.com/walkthrough.html
(source: [frontend/public/walkthrough.html](frontend/public/walkthrough.html)). It follows one
message through every layer and shows which storage is permanent and which is temporary.

> Demo with fictional data, a demo tax rate and a demo payment. Please don't enter real
> personal details.

- Build spec: [JOURNEY_SPEC.md](JOURNEY_SPEC.md) · Design and trade-offs:
  [ENGINEERING_NOTE.md](ENGINEERING_NOTE.md) · Latest eval report:
  [backend/tests/evals/REPORT.md](backend/tests/evals/REPORT.md)

## What it does

| Area | What you can try |
|---|---|
| Guest chat (`/`) | "Villa in North Goa next weekend for 3 friends, private pool, under 20k" → options with exact prices → "hold the first one" → demo payment |
| Changes mid-way | "Actually make it 4 people and one more night" (state updates, re-prices, no restart) |
| Hinglish | "Goa mein next weekend 4 log, pool wala villa chahiye 20k tak" |
| Photos | Attach a photo with a property's sign (exact match) or any villa photo (similar style) |
| Voice (Chrome) | Mic button (speech → editable text) and the "Voice replies" switch |
| For your trip | Add-ons for the quoted stay ("Add to trip" re-prices) and labelled sponsored cards |
| Human help | "I want to talk to a person" → appears in the admin "Needs human" queue |
| Admin (`/admin`) | KPIs, live sessions, takeover chat (passcode), funnel, per-turn trace, audit log |
| Properties (`/properties`) | Property pages with live availability, policies and add-ons |

## How it works (one paragraph)

The LLM **understands** (message → structured JSON) and **writes** (FACTS → reply). Code
**decides and computes**: a deterministic planner picks the next action, tools query the
database (search, availability, room details, pricing, policies, holds, photo matching,
handoff), and every reply is checked against the FACTS block before it is sent (prices,
names, amenities, availability, policies, counts, no sponsored items). If a check fails the
reply is regenerated once, then replaced by a template built from the same facts. Money is
integer paise; dates are IST. See [ENGINEERING_NOTE.md](ENGINEERING_NOTE.md).

## Stack

FastAPI · Postgres (Neon) · SQLAlchemy 2 async · Gemini (free tier) · React + Vite +
TypeScript + Tailwind · WebSockets · deployed as one Render web service.

## Local setup (macOS)

Requirements: Python 3.13, Node 22.

```bash
# backend
cd backend
python3.13 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # fill values (never commit .env)
alembic upgrade head            # create tables
python -m seed.seed             # load demo data (safe to re-run)
uvicorn app.main:app --reload --port 8000     # http://localhost:8000/api/health

# frontend (new terminal)
cd frontend
npm install
npm run dev                     # http://localhost:5173 (proxies /api, /ws to :8000)
```

Databases (free Neon): a Singapore project for local work — `journey` (local dev) and
`journey_test` (wiped by tests) — and a separate project in AWS US West 2 (Oregon) with
`journey_prod` for the live site, next to the Render service.

## Tests and evals

```bash
cd backend && source .venv/bin/activate
ruff check . && ruff format --check .
pytest -q                          # unit + integration (uses TEST_DATABASE_URL)
pytest -m eval -q                  # 20 scripted conversations, replayed (no LLM quota)
python -m tests.evals.run --record # re-record them against real Gemini (uses quota)
cd ../frontend && npm test && npm run build
```

The eval suite (spec section 24) freezes "today" at the recording date so relative dates
and prices are exact on every replay. CI runs all of the above on every push.

## Deploy (Render + Neon, free tiers)

1. Push this repo to GitHub.
2. Render → **New → Blueprint** → pick the repo. [`render.yaml`](render.yaml) creates one
   free web service in Oregon (build: frontend + backend + migrate + seed; start: uvicorn,
   1 worker; health check `/api/health`).
3. In the Render dashboard fill the secret env vars: `DATABASE_URL` (Neon `journey_prod`
   string), `GEMINI_API_KEY`, `ADMIN_PASSCODE`.
4. Optional: UptimeRobot HTTP monitor on `https://<your-app>.onrender.com/api/health`
   every 10 minutes during demo periods (the free instance sleeps when idle).

## Known limitations

- **Free LLM tier**: per-minute and daily limits, and Gemini is often slow under load
  (8-16 s per call, sometimes "high demand" errors), so a reply can take 10-15 s. The app
  allows 18 s per call and 35 s per message, then falls back to a reply built from facts;
  near the daily cap it switches to a guided, template-only mode.
- **Free Render instance** sleeps after idle; the first request after that takes ~30-60 s.
- **Browser voice** works best in Chrome and is weaker on Hinglish.
- **Photo "similar" matching** uses tags from a vision model, not image embeddings.
- **Server region**: the web service runs in Oregon, not Singapore, because Gemini rejects
  requests from Render's Singapore IPs ("User location is not supported"). Keep the Neon
  database in the same region (AWS US West 2), or every reply gets several seconds slower.
- **Single instance**: caches, rate limits and the WebSocket registry are in memory
  (`--workers 1`); uploaded photos live on the instance disk and vanish on redeploy.
- **Fictional** properties, prices and photos (Pixabay, illustrative); demo payment and a
  demo tax rate.
