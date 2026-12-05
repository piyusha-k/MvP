# GreenVenture: a voice AI agent for profitable businesses that don't harm nature

**AI Tech Fest 2026 · Challenge 3 (AI Agent) · Team MvP: Devina, Piyusha, Muntaha**

- **Live app:** https://mvp-iuwb.onrender.com (open it in Chrome or Edge)
- **Code:** https://github.com/piyusha-k/MvP

An entrepreneur pitches a business idea out loud. GreenVenture listens and asks the two or three questions that
matter most. Then it gets to work: it plans its steps, looks figures up in the fact sheet or on the web, builds
a business model with pessimistic, likely and optimistic cases, scores the impact on nature, designs a greener
version, and speaks the results back. Every number on screen is computed by a tool and shows its source. When
the entrepreneur changes something ("my budget is only 300k", "the mall wants 10 per cent"), the agent updates
only what changed and says what moved, from what to what.

![GreenVenture: conversation, business model, sustainability scorecard and the agent's plan](docs/screenshot.png)

## Run it on your own computer

You need about 10 minutes. The app runs on Windows, macOS and Linux.

### 1. Install what you need (once)

- **Python 3.10 or newer** from https://www.python.org/downloads/. On Windows, tick **"Add python.exe to PATH"**
  on the first screen of the installer.
- **Chrome or Edge.** Speech recognition doesn't work in Firefox and works poorly in Safari.
- **A Google Gemini API key.** Go to https://aistudio.google.com, sign in with a Google account and click
  **Get API key**. The key is free, but the free tier allows only a small number of requests a day per model,
  and one answer from the advisor can use several requests. For more than a short try-out, turn on billing for
  the key.
- **Git** (optional) from https://git-scm.com. Without Git, download the code as a ZIP instead (step 2).

### 2. Save the code on your computer

With Git, open a terminal (on Windows, PowerShell) and run:

```bash
git clone https://github.com/piyusha-k/MvP.git
cd MvP
```

Without Git, open https://github.com/piyusha-k/MvP, click the green **Code** button, then **Download ZIP**.
Unzip it, then open a terminal in the unzipped `MvP-main` folder (or `cd` into it).

### 3. Install the app (once)

**Windows (PowerShell):**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
notepad .env
```

**macOS or Linux:**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
open -e .env          # Linux: nano .env
```

The last command opens the settings file `.env`. Paste your key after `GEMINI_API_KEY=` and save the file. Keep
`.env` private: it is listed in `.gitignore`, so Git won't upload it.

### 4. Check and start it

```bash
python -m greenventure.cli --check
python -m greenventure
```

The first command checks the fact sheet, the calculator, web search and your key. The second starts the app.
Open **http://127.0.0.1:8000** in Chrome or Edge.

### 5. Use it

1. Click **Start conversation** and allow the microphone.
2. Tap the mic (or hold **Space**) and pitch your idea, for example *"I want to open a café in Dubai that cuts
   food and plastic waste."* You can also type.
3. Answer the advisor's questions. Watch the progress bar, the plan and the tool calls while it works.
4. Look at **Money**, **Nature**, **What-if**, **Assumptions & sources** and **Changes**, and switch between
   **baseline** and **greener**.
5. Change something ("the landlord wants 10 per cent of revenue") and watch it update.

No key yet? Click **Demo** to load a sample business (a mobile car wash in Dubai) and explore the whole dashboard.
Demo mode doesn't use the AI.

### Stopping and starting again

Press **Ctrl+C** in the terminal to stop the app. To start it again later, open a terminal in the `MvP` folder,
activate the environment and start the app:

```powershell
.venv\Scripts\Activate.ps1
python -m greenventure
```

On macOS or Linux, use `source .venv/bin/activate` instead of the first line.

### Optional: text-only mode and tests

```bash
python -m greenventure.cli      # chat in the terminal, no microphone
python -m pytest -q             # 68 tests; no API key or internet needed
```

## What it does

| What judges look for | How GreenVenture does it |
|---|---|
| Agentic behaviour | Writes and updates a visible **plan**, chooses its own **tool calls** (8 tools) and **refines** the existing model when information changes. A **progress bar** (Questions → Research → Money → Nature → Greener plan → Done) shows where it is. |
| Business model | Customers, value proposition, how it makes money, investment, revenue, running costs, profit, margin and **payback** in **pessimistic / likely / optimistic** cases, plus the inputs that move profit most. |
| Environmental reasoning | A **Sustainability Scorecard** rates energy, water, waste, carbon, materials, end of life and biodiversity from 0 to 100 (50 = typical for the sector), lists where the business is not sustainable, and compares a costed **greener version** with the baseline. |
| Evidence and sources | Every input carries a source: the entrepreneur, a fact-sheet ID, a web page, a calculation or a labelled assumption. The engine **rejects** fact IDs that don't exist and web pages the agent never read. A **Sources** line sits under every reply. |
| Calculations | All arithmetic is done by a safe calculator and the model engine, never by the language model. |
| Honesty and red flags | **Red-flag banners** for ideas that lose money in the pessimistic case, break a law, are unsafe or harm nature. Law and safety flags must cite a source; money flags come straight from the numbers. |
| Voice | Free browser speech-to-text and text-to-speech; tap to talk or hold Space; optional hands-free mode; tap the mic while the agent talks or works to interrupt it. |
| Robustness | Tool failures come back as explained errors, so the agent says so instead of guessing. Bad tool input is never run. Rate limits are retried, and a used-up daily allowance gets a plain message. |

Also in the app:

- **What-if sandbox.** Drag any input (price, volume, wages...) and see profit, payback and impacts recalculated
  instantly by the same engine, with no AI call. "Ask the advisor to apply these" makes it a real, logged change.
- **Pop-out scorecard.** Opens the scorecard in its own window that updates live, for a second screen or projector.
- **Download plan** saves the business plan as Markdown. **Dark mode** is in the top bar.

## How it works

```
 Browser (Chrome/Edge)             Python server (FastAPI)                               Google Gemini
 ┌──────────────────────┐  text  ┌────────────────────────────────────────────┐ request ┌──────────────┐
 │ mic → speech-to-text │ ─────► │ agent loop (greenventure/gemini_agent.py)  │ ──────► │ Gemini Flash │
 │ dashboard ◄── events │ ◄───── │   plan → tool calls → results → reply      │ ◄────── │ (or Claude)  │
 │ speaker ◄── TTS      │  SSE   │ 8 tools · business-model engine            │         └──────────────┘
 └──────────────────────┘        │ session: history, model, sources           │──► fact sheet (data/facts)
                                 └────────────────────────────────────────────┘──► web (DuckDuckGo, Wikipedia)
```

1. **Listen.** The browser turns speech into text and sends it to `/api/chat`.
2. **Think and act.** The agent loop sends the system prompt (`greenventure/prompts.py`), the 8 tool definitions
   (`greenventure/tools/__init__.py`) and the conversation to Gemini. Gemini decides what to do next: update the
   plan, ask a question, look up a fact, search the web, calculate, update the business model, rate
   sustainability or raise a red flag. Our code runs each tool and sends the result back. This repeats until the
   agent has an answer.
3. **Show and speak.** Every step streams to the browser: the activity panel shows the agent working, the
   dashboard redraws from the model, and each sentence is spoken as soon as it is complete.

The business-model engine (`greenventure/tools/business_model.py`) is a small spreadsheet the agent edits through
one tool. **Inputs** are named numbers with pessimistic, likely and optimistic values and a source. **Lines** are
formulas for investment, revenue, running costs and impacts. **Variants** are the baseline and a greener copy with
only the differences changed. Every update recalculates all three cases and records what changed.

### Add the official fact sheet

Copy the organisers' fact sheet (PDF, Markdown, text or JSON) into `data/facts/` and restart. The agent searches
it first and cites entries by ID. See `data/facts/README.md`.

## Settings (`.env`)

| Variable | Default | Meaning |
|---|---|---|
| `GV_PROVIDER` | `gemini` | `gemini` (Google) or `anthropic` (Claude) |
| `GEMINI_API_KEY` | – | Your Gemini key from aistudio.google.com |
| `GV_MODEL` | `gemini-3.8-flash` | Leave empty for the default. If you see the daily-allowance message, try `gemini-3.6-flash`, `gemini-3.5-flash` or `gemini-3.5-flash-lite`; each model has its own free allowance |
| `GV_EFFORT` | `low` | How hard the model thinks: `low` is fastest for voice; `medium` is more careful |
| `GV_PROGRESS_NOTES` | `true` | Show short progress notes between tool calls |
| `GV_SEARCH` | `free` | Web evidence from DuckDuckGo, Bing and Brave metasearch plus Wikipedia, no key needed |
| `GV_HOST`, `GV_PORT` | `127.0.0.1`, `8000` | Where the app listens |
| `ANTHROPIC_API_KEY` | – | Only for `GV_PROVIDER=anthropic` (default model `claude-opus-5-5`) |

## Troubleshooting

| Problem | Fix |
|---|---|
| `python` is not recognised (Windows) | Reinstall Python and tick "Add python.exe to PATH", or use `py` instead of `python` |
| "Running scripts is disabled on this system" (PowerShell) | Run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, answer `Y`, then activate again |
| "No API key found" | Put your key after `GEMINI_API_KEY=` in `.env`, save, and restart the app |
| "Used up today's free Gemini allowance" | Set `GV_MODEL=gemini-3.6-flash` (or another model above) in `.env` and restart, or turn on billing for the key |
| "model ... was not found" | Leave `GV_MODEL=` empty or use one of the models above |
| The mic button does nothing | Use Chrome or Edge, or type instead |
| "Microphone blocked" | Click the camera/mic icon in the address bar and allow the microphone |
| The agent hears itself | Use headphones, or untick **Hands-free** |
| Web search fails | The agent says so and uses the fact sheet or asks you; check the internet connection |
| Errors after a fresh install | `pip install -r requirements-lock.txt` installs the exact versions we tested |

## Put your own copy online (Render)

1. Sign in at https://render.com with GitHub and choose **New → Web Service**, then this repository.
2. Build command: `pip install -r requirements.txt`. Start command:
   `uvicorn greenventure.server:app --host 0.0.0.0 --port $PORT`
3. Add the environment variables `GEMINI_API_KEY`, `GV_PROVIDER=gemini` and, if needed, `GV_MODEL`.
4. Create the service and open the `onrender.com` link when it says **Live**. Free services sleep when idle, so the
   first visit can take up to a minute.

## Project layout

```
greenventure/
  gemini_agent.py     agent loop for Google Gemini (default): tool calls, retries, interrupts
  agent.py            the same loop for Claude (GV_PROVIDER=anthropic)
  prompts.py          system prompt
  session.py          conversation state and source checks
  demo.py             the Demo business
  server.py           web server: page, chat stream, state, what-if, demo, reset, interrupt, health
  cli.py              terminal chat and --check self-test
  config.py           settings from .env
  tools/
    __init__.py       the 8 tool definitions, input checks and dispatcher
    business_model.py scenario engine: inputs, formulas, variants, payback, scorecard, red flags
    calculator.py     safe arithmetic
    facts.py          fact-sheet loader and search
    search.py         free web search and page reader
    sources.py        builds the Sources line under each reply
static/               index.html, app.js, style.css (main app); scorecard.html, scorecard.js (pop-out)
data/facts/           starter_fact_sheet.md (put the official fact sheet here too)
tests/                68 tests that need no API key
```

## Models and tools

| Part | What we use | Cost |
|---|---|---|
| Language model | Google Gemini Flash (default) or Claude, with function calling | free tier, or pay per use |
| Speech-to-text | Web Speech API in Chrome/Edge | free |
| Text-to-speech | Browser and system voices | free |
| Web evidence | `ddgs` metasearch with a Wikipedia fallback; `httpx` and `pypdf` to read pages | free |
| Maths | Our own safe calculator and scenario engine | free |
| Fact-sheet search | Keyword (BM25) search over Markdown, PDF and JSON | free |
