# AGENTS.md — handoff for AI agents (Codex, Claude Code, Cursor)

Read this first. It says what this repo is, what was done in the last
session (Dec 2026), how to run it, and what to do next, in priority order.

## What this is

**Digital Deckhand Lead CRM** (`app.py`, Streamlit). An internal tool for
cold outreach to marine businesses (fishing charters, boat tours, rentals,
dive shops, marinas):

1. **Find leads**: `discover.py` pulls marine businesses that have a website
   from OpenStreetMap. *New this session.*
2. **Analyse leads**: the pipeline (`engine/`) opens each site in headless
   Chromium and takes desktop and mobile screenshots. It detects the tech
   stack, crawls for emails, phones and social links, and sends the
   screenshots and page text to Groq's vision model. Then it combines a
   weighted score (visual 35 / inquiry 20 / local SEO 15 / technical 10 /
   commercial 10 / trust 10) into Pursue / Maybe / Skip / Manual review and
   drafts an outreach email.
3. **Manage leads**: a SQLite store (`leads.db`, gitignored) holds pipeline
   statuses (New → Reviewing → Approved/Rejected → Contacted → Replied →
   Won/Lost / Suppressed), notes and editable email drafts.

`cli.py` runs the same pipeline headless. `README.md` covers the Streamlit
Cloud deploy.

## Repo map

| Path | What it is |
| --- | --- |
| `app.py` | The whole Streamlit UI (~775 lines, CSS inlined at the top). Tabs: Upload & Run, + Add Lead, Sync. Below them: the lead table and a detail panel. |
| `discover.py` | **New.** OSM/Overpass lead discovery, stdlib only. Writes a CSV with `Company Name, Website` plus context columns. |
| `engine/pipeline.py` | Per-lead orchestration; `OUTPUT_FIELDS` defines the output columns. |
| `engine/scraper.py` | Playwright: screenshots plus crawling contact, about and team pages. |
| `engine/contacts.py` | Email, phone and social extraction and email confidence. Tested in `tests/test_contacts.py`. |
| `engine/ai_analysis.py` | Groq vision call and JSON schema. |
| `engine/scoring.py` | Weighted overall score and status. |
| `engine/niches.py` | Niche profiles (`fishing_charter`, `general_charter`): weights and outreach voice. |
| `engine/leads_store.py` | SQLite store: dedupe by Website, CRM fields, stale re-check. |
| `engine/speed.py` | Optional PageSpeed Insights check. |

## Run it locally

Needs Python 3.11 (`runtime.txt`). The pinned `playwright==1.49.0` doesn't
support 3.13+.

```bash
uv venv --python 3.11 .venv          # or: python3.11 -m venv .venv
uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/playwright install chromium
PATH="$PWD/.venv/bin:$PATH" .venv/bin/streamlit run app.py
```

The `PATH` prefix matters: `app.py` runs `playwright install chromium` from
`PATH` on startup and stops if that fails.

Groq API key: paste it in the sidebar under **API keys & options**, or put
it in `.streamlit/secrets.toml` (gitignored; see `secrets.toml.example`).
**Never commit keys.**

## What was done in the last session

- **Added `discover.py`.** It queries the Overpass API in 2°×2° tiles over 8
  US regions: FL, GULF, SE, MIDATL, NE, WEST, LAKES, HI (145 tiles).
  - **What it collects:** `leisure=marina`, `amenity=boat_rental|dive_centre`,
    `shop=boat|fishing|water_sports|scuba_diving`, plus a name match
    (charter, sportfish, fishing, dive, kayak, tour…). Every result must have
    a `website` or `contact:website` tag.
  - **Filters:** branded chains (West Marine, Bass Pro…), `.org/.gov/.edu/.us`
    domains, social-only URLs, hotel chains, schools, restaurants, parks,
    piers, and yacht/sailing clubs.
  - **Dedupe:** one lead per domain.
  - **Categories:** each lead gets one of Fishing / boat charter,
    Dive / snorkel, Boat / watersport rental, Boat tour / cruise, Marina,
    Boat dealer / service, or Tackle / bait shop.
  - **Cache and servers:** responses are cached in `.discover_cache/`
    (gitignored), so reruns are instant. The public Overpass servers are
    often overloaded. `overpass.openstreetmap.fr` worked with bbox queries;
    area queries timed out. The script rotates servers with backoff.
  - **Usage:**
    `python3 discover.py --output raw_leads.csv [--regions FL,GULF]`
- **Result:** about 1,100+ unique leads with websites across US coasts and
  the Great Lakes. Roughly 60% have a phone number and about 20% have an
  email in OSM. The CSV is **not committed**: `*.csv` is gitignored and this
  repo is public. Regenerate it with the command above (~30 min uncached),
  or ask Andrei for the file.
- **The local run of the app was checked.** It loads with no errors and the
  Upload & Run tab works.
- **Not done yet:** the AI pipeline has **not** been run on the discovered
  leads. That needs a Groq key and takes 20–40 s per lead.

## Next steps (priority order)

### 1. Put discovery in the app
- Add a **"Find leads"** tab in front of Upload & Run. It should have region
  multiselect, category multiselect, and a "Find" button with a progress
  bar. It should call `discover.py` as an importable function (refactor
  `main()` into `discover(regions, categories) -> list[dict]`).
- Show the results in a selectable table with checkboxes. Then either:
  - **"Add to store"**: insert as `New` with no AI run, or
  - **"Analyse selected"**: send them to the existing pipeline.
- Save `Category`, `City`, `State`, `Phone` and `Email (OSM)` into the store.
  Add these columns to `leads_store.EXTRA_COLS` so they survive and can be
  filtered.
- Use the OSM phone and email as fallback contacts in `engine/contacts.py`
  when the crawl finds none.

### 2. Match niches to what discovery finds
Only `fishing_charter` and `general_charter` exist. Discovery also returns
marinas, dive shops, rentals, dealers and tackle shops.
- Either add profiles in `engine/niches.py` (`dive_shop`, `boat_rental`,
  `marina`), or auto-pick the niche from `Category` per lead.
- Default the batch filter to the best-fit categories: Fishing / boat
  charter, Boat tour / cruise, Dive / snorkel, Boat / watersport rental.

### 3. Batch running at scale
- Processing is sequential and blocking, at 20–40 s per lead. Add:
  - a "max leads this run" cap,
  - resume, by skipping leads already analysed in the store (`lookup` exists),
  - handling for Groq 429 rate limits: back off and retry, don't fail the lead.
- Keep it to one browser at a time on Streamlit Cloud (1 GB RAM). Locally,
  concurrency of 2–3 is fine behind a setting.

### 4. UI/UX improvements
These were seen while running the app at desktop width.

**Bugs and polish**
- The **"Example CSV"** button text is truncated ("Examp…") at narrower
  widths. Give the column more room or use an icon button with a tooltip.
- The **"Run pipeline"** button is disabled until a CSV is uploaded, but its
  muted gold reads as broken. Use a clear disabled style plus helper text,
  e.g. "Upload a CSV to start". Also disable it with a reason when no Groq
  key is set.
- The **empty state** ("No leads yet…") is a near-white box on the dark
  theme. The text contrast is too low and it clashes with the theme. Restyle
  it with theme tokens and add a primary action, e.g. "Find leads" or
  "Upload CSV".
- **The Groq key is hidden** inside a collapsed "API keys & options"
  expander. Show a visible "Setup needed: add Groq key" callout at the top
  until a key is set.
- `st.markdown('<div class="detail-card">')` … `'</div>'` (around
  `app.py:603` and `:775`) does **not** wrap Streamlit widgets: Streamlit
  closes the div at once. Use `st.container(border=True)` or a keyed
  container with CSS (`st.container(key="detail")` →
  `.st-key-detail { … }`).
- All the CSS is one inlined string at the top of `app.py`. Move it to
  `assets/app.css`, define tokens for colour, spacing and radius (one design
  system), and remove one-off values.

**Workflow**
- **Lead table:** use `st.dataframe` with column config. Add a score
  progress bar, link columns for the website, a status pill, and filters
  for status, category, state and score range. Add search.
- **Detail panel:** put the desktop and mobile screenshots side by side next
  to the score breakdown (this is the most persuasive view for outreach).
  Add a "Copy email" button and a `mailto:` link that is pre-filled.
- **Pipeline status:** offer it as a quick action (segmented control) in the
  detail view, not just a selectbox. Add keyboard-friendly next/prev lead
  navigation.
- **Progress during runs:** show per-lead step text (screenshot → contacts
  → AI → score), the elapsed time and an ETA.
- **Mobile:** check at 375 px. The sidebar takes the full width and the tabs
  wrap.

### 5. Hygiene
- `.claude/settings.json` in the repo has machine-specific allow rules with
  absolute paths from Andrei's Mac. Consider removing it from git.
- Add tests for `discover.py` filtering (`excluded()`, `clean_url()`,
  `category()`) like `tests/test_contacts.py`.

## Rules

- Never commit API keys, `leads.db`, screenshots, or lead CSVs. The repo is
  **public**.
- OSM data is © OpenStreetMap contributors (ODbL). Keep the `Source` column.
- Don't scrape Google Maps, Yelp or TripAdvisor HTML; it breaks their terms.
  If more coverage is needed, use the Google Places API (official, paid
  beyond the free tier) as a second source in `discover.py`.
- Before sending any outreach, check emails flagged "needs verification".
  Respect `Suppressed`.
