# GreenVenture: a voice AI agent for profitable businesses that don't harm nature

**AI Tech Fest 2026 · Challenge 3 (AI Agent, "GreenVenture")**

An entrepreneur pitches an idea out loud. GreenVenture listens, asks two or three smart questions, then *works*:
it plans its steps, looks figures up in the fact sheet (or on the web), builds a business model in a small
auditable spreadsheet engine, checks energy, water, waste, carbon and end of life, designs a greener variant,
and speaks the results back. Each number on screen is computed by a tool and linked to its source. When the
entrepreneur changes something ("my budget is only 300k", "the mall wants a cut"), the agent updates only
what changed and says what moved, from what to what.

## What judges will see

| Criterion | How GreenVenture does it |
|---|---|
| Agentic behaviour | The agent writes and updates a **plan** (shown live), chooses its own **tool calls** (7 tools), and **refines** the existing model when information changes. A change log records every recalculation. |
| Business model | Customers, value proposition, how it makes money, capex, revenue, running costs, profit, margin and **payback** in **pessimistic / likely / optimistic** cases, plus the inputs that move profit most (sensitivity). |
| Environmental reasoning | Impact lines for energy, water, waste, carbon and end of life, built from the same inputs; an honest verdict; a **"greener" variant** compared side by side with the baseline (cost, savings, payback, impact change). |
| Evidence and sources | Every input carries a source: `user`, `fact:<ID>`, `web:<URL>`, `calc` or `assumption`. **Citations are verified**: unknown fact IDs and URLs the agent never retrieved are rejected by the engine. Unsourced figures are flagged amber as "assumption, to confirm". |
| Assumptions and calculations | All arithmetic is done by a safe calculator and the model engine, never by the language model. Ranges are explicit and the agent states its key assumptions aloud before each estimate. |
| Voice | Browser speech-to-text and text-to-speech (free, no keys); tap-to-talk, hold-Space push-to-talk, optional hands-free mode, barge-in (tap the mic or press Space while the agent is talking or working, and it stops and listens), and sentence-by-sentence streaming speech. |
| Robustness | Tool failures come back as explained errors (the agent says so instead of guessing); malformed tool input is never run; API features the account doesn't support are switched off automatically and the request is retried; interrupts never corrupt the conversation; transcription errors are checked with the entrepreneur. |
| Code and reproducibility | About 2,700 lines of plain Python and two HTML pages with plain JavaScript; 48 automated tests (no API key needed); `--check` self-test. |

## What makes it different

- **Sustainability Scorecard (live chart).** A dedicated panel, outside the chat, scores the business 0 to 100 on
  energy, water, waste, carbon, materials, end of life and biodiversity, on a fixed rubric (50 = typical for the
  sector). Bars are coloured by status (with icons, never colour alone), and a "Where it is not sustainable" list
  names each hotspot with its reason and fix. The greener variant shows the baseline as a tick on every bar.
  Every rating must cite impact lines or sources; the engine rejects unsupported ratings.
- **Pop-out scorecard.** "Pop out" opens the chart in its own window that updates live, so it can sit on a second
  screen or projector while the entrepreneur talks.
- **What-if sandbox.** The decision-maker drags any input (price, volume, wages...) and sees profit, payback,
  investment and impacts recalculated instantly by the same engine, with no AI call and no change to the model.
  "Ask the advisor to apply these" turns the experiment into a real, logged change.
- **Demo mode.** "Demo" loads a sample business (a mobile car wash in Dubai) through the real engine, so the
  dashboard can be explored without an API key.
- **Dark mode.** Follows the system setting, or toggle it in the top bar (remembered, shared with the pop-out).

## Quick start (about 5 minutes)

Requirements: Python 3.10+, **Chrome or Edge** (for speech recognition), a microphone, internet access, and a
Google Gemini API key (free from aistudio.google.com). Claude also works: set `GV_PROVIDER=anthropic`.

```bash
git clone <your-repo-url> greenventure && cd greenventure
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
```

Credentials: create a key at **aistudio.google.com → Get API key** and put it in `.env` as
`GEMINI_API_KEY=...`. (For Claude instead: `GV_PROVIDER=anthropic` and `ANTHROPIC_API_KEY=...`, or `ant auth login`.)

```bash
python -m greenventure.cli --check   # checks fact sheet, calculator, web search and the language model API
python -m greenventure               # starts the server
```

Open **http://127.0.0.1:8000** in Chrome or Edge, click **Start conversation**, allow the microphone, then tap
the mic (or hold **Space**) and pitch your idea. You can also type.

Text-only mode in the terminal (no microphone): `python -m greenventure.cli`.

### Add the official fact sheet

Copy the organisers' fact sheet (PDF, Markdown, text or JSON) into `data/facts/` and restart. It is indexed
alongside the starter sheet; the agent searches it first and cites entries by ID. See `data/facts/README.md`.

## How it works

```
 Browser (Chrome/Edge)                         Python server (FastAPI)                     Anthropic API
 ┌──────────────────────┐  text  ┌──────────────────────────────────────────┐  stream  ┌──────────────┐
 │ mic → speech-to-text │ ─────► │ agent loop (greenventure/agent.py)        │ ───────► │ Claude Opus  │
 │ dashboard ◄── events │ ◄───── │   plan → tool calls → results → reply     │ ◄─────── │ 5.5          │
 │ speaker ◄── TTS      │  SSE   │ tools: update_plan, lookup_facts,         │          └──────────────┘
 └──────────────────────┘        │   web_search, read_webpage, calculate,    │
                                 │   update_business_model                   │──► fact sheet (data/facts)
                                 │ session: history, model, evidence trail   │──► web (DuckDuckGo/Wikipedia)
                                 └──────────────────────────────────────────┘
```

1. **Listen.** The browser transcribes speech and sends the text to `/api/chat`.
2. **Think and act.** `agent.py` streams a Claude request with the system prompt (`prompts.py`) and seven tools.
   Claude decides what to do: update its plan, ask questions, look up facts, search, calculate, or update the
   business model. Tools run locally; results go back to Claude; the loop repeats until it has an answer.
3. **Show and speak.** Every event (tool start, result, progress note, text) streams to the browser over SSE:
   the activity feed shows the agent working, the dashboard redraws from the model state, and sentences are
   spoken as soon as they are complete.

The system prompt is in `greenventure/prompts.py` and the tool definitions are in `greenventure/tools/__init__.py`.

### The business-model engine (`greenventure/tools/business_model.py`)

A tiny spreadsheet the agent edits through one tool call:

- **inputs**: named numbers with `pessimistic / likely / optimistic` values, a unit, a **source** and a note;
- **lines**: formulas over inputs: `capex`, `revenue` (per year), `opex` (per year), `impact` (per year, with a
  category) and `metric` (helpers such as yearly kWh);
- **variants**: `baseline`, plus e.g. `greener` copied from it with only the differences changed.

Every update recalculates all three cases, payback, margin, the top profit drivers and warnings (loss-making,
missing cost lines, unused inputs), and records a diff, which is what makes refinement visible.

## Configuration (`.env`)

| Variable | Default | Meaning |
|---|---|---|
| `GV_PROVIDER` | `gemini` | `gemini` (Google, `greenventure/gemini_agent.py`) or `anthropic` (Claude, `greenventure/agent.py`) |
| `GEMINI_API_KEY` | – | Google Gemini API key (from aistudio.google.com) |
| `ANTHROPIC_API_KEY` | – | Claude API key, only for `GV_PROVIDER=anthropic` (or use `ant auth login`) |
| `GV_MODEL` | `gemini-3.8-flash` / `claude-opus-5-5` | Model for the chosen provider |
| `GV_EFFORT` | `low` | Thinking effort: `low` is fastest for live voice; `medium` is more careful |
| `GV_FAST` | `true` | Claude only: fast mode (faster output, premium price); turned off automatically if unavailable |
| `GV_PROGRESS_NOTES` | `true` | Show short progress notes between tool calls |
| `GV_REFUSAL_FALLBACK` | `true` | Server-side fallback model if a request is declined by a safety classifier |
| `GV_SEARCH` | `free` | `free` = ddgs metasearch + Wikipedia; `anthropic` = Claude's built-in web search (paid per search) |
| `GV_PORT` | `8000` | Server port |

## Tests

```bash
python -m pytest -q
```

33 tests, no network or API key needed: exact arithmetic of the engine, refinement diffs, greener-variant
comparison, unsafe-expression rejection, citation checking, fact-sheet search (Markdown and PDF), and the agent
loop against a scripted fake Claude (tool round-trips, valid append-only history, automatic feature fallback,
interrupts, malformed tool input, missing credentials, SSE streaming).

## Live demo tips

- Use **Chrome or Edge** and a **headset or earphones**, so the laptop microphone doesn't hear the agent speaking.
  Expo halls are noisy, so prefer **tap-to-talk or hold-Space** over hands-free mode.
- Run `--check` and one warm-up conversation before your slot (this also warms the prompt cache).
- Put the official fact sheet in `data/facts/` and confirm `fact_sheet_entries` at `/api/health`.
- Tap the mic (or press Space) to interrupt the agent; **New session** clears everything; **Download plan** saves
  the model as Markdown.

## Troubleshooting

| Symptom | Fix |
|---|---|
| "No API key found" | Set `GEMINI_API_KEY` in `.env` (or `ANTHROPIC_API_KEY` with `GV_PROVIDER=anthropic`) and restart |
| Mic button does nothing / "needs Chrome or Edge" | Firefox and some Safari versions have no speech recognition; use Chrome or Edge, or type |
| "Microphone blocked" | Click the camera/mic icon in the address bar and allow the microphone for 127.0.0.1 |
| "Speech service unreachable" | Chrome's speech recognition needs internet; check Wi-Fi or type instead |
| Agent repeats what it said | The mic is hearing the speaker: use a headset, or untick Hands-free |
| Web search fails | Fine: the agent says so and uses the fact sheet or asks; check internet/firewall |
| Replies are slow | Keep `GV_EFFORT=low` and `GV_FAST=true`; turn off the VPN; check `/api/health` |
| Errors after a fresh install (a library released a breaking change) | `pip install -r requirements-lock.txt` installs the exact versions the tests passed with |

## Project layout

```
greenventure/
  agent.py            agent loop: streaming Claude calls, tool execution, interrupts, graceful degradation
  prompts.py          system prompt
  session.py          per-conversation state + citation checks
  server.py           FastAPI: UI, SSE chat stream, state, reset, interrupt, health
  cli.py              terminal chat and --check self-test
  config.py           settings from .env
  tools/
    __init__.py       tool schemas sent to Claude + dispatcher + input validation
    business_model.py scenario engine (inputs, formula lines, variants, payback, sensitivity, diffs)
    calculator.py     safe arithmetic (AST whitelist)
    facts.py          fact-sheet loader (md/txt/pdf/json) + BM25 search
    search.py         free web search (ddgs, Wikipedia fallback) + page/PDF reader
static/               index.html, app.js (voice + dashboard), style.css
data/facts/           starter_fact_sheet.md (+ put the official fact sheet here)
tests/                test_tools.py, test_agent.py
```

## Models and tools

| Component | What | Cost |
|---|---|---|
| Language model | Google Gemini (default `gemini-3.8-flash`; streaming, thinking, function calling) or Claude Opus 5.5 | free tier / pay per token |
| Speech-to-text | Web Speech API `SpeechRecognition` in Chrome/Edge | free |
| Text-to-speech | Web Speech API `speechSynthesis` (system/browser voices) | free |
| Web evidence | `ddgs` metasearch (DuckDuckGo, Bing, Brave…) with Wikipedia API fallback; `httpx` + `pypdf` page reader | free |
| Maths | Custom safe calculator and scenario engine (Python) | free |
| Fact sheet search | BM25 keyword search over Markdown/PDF/JSON (Python) | free |
