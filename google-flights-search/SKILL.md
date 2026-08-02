---
name: google-flights-search
description: Search, compare, and monitor flight prices on Google Flights with a Python Playwright first pass and interactive browser or desktop-control fallback. Use for natural-language airfare requests involving exact or flexible dates, families and child ages, multiple airports, preferred or excluded airlines, non-budget or fare-family constraints, departing or returning flight rankings, aircraft/cabin/legroom details, mixed-airline round trips, nonstop/layover/baggage filters, price calendars and graphs, fare history or booking predictions, Explore destinations, or Google Flights price tracking.
---

# Search Google Flights

Use Google Flights as a live comparison source, not as a booking authority. Never claim a fare is available unless it was visibly observed in the current run.

## Normalize the request

Capture:

- origin and destination airports or regions (up to seven each)
- departure and return dates, year, and flexibility in days
- adults, child ages at departure, and whether each child under two travels in a seat or on a lap
- cabin, currency, stops, maximum duration or layover, and baggage
- preferred/allowed and excluded airlines
- whether nearby airports, mixed airlines, self-transfers, or online travel agencies are acceptable

Infer the next future occurrence when a year is omitted and state that assumption. For an infant whose seat status is omitted, use a separate seat for indicative comparison, flag the assumption, and ask before any tracking or booking action. Do not equate “child” with Google’s passenger categories: ages 2–11 are children; under two must be infant-in-seat or infant-on-lap.

Interpret apparent conflicts narrowly. For example, “no budget carrier, but Scoot Plus” means exclude low-cost carriers except a Scoot itinerary only when the ScootPlus product is visibly confirmable. An airline preference is not necessarily an exclusive allowlist; distinguish “prefer,” “only,” and “track.”

Read [references/search-playbook.md](references/search-playbook.md) for family-fare caveats, filtering, nearby airports, tracking, Explore, and the result checklist.

## Run the Playwright first pass

Bootstrap the isolated runtime once after installation or a dependency update:

```bash
scripts/bootstrap_runtime.sh
```

In OpenClaw instructions, resolve the installed skill with `{baseDir}` and invoke
`{baseDir}/scripts/bootstrap_runtime.sh` or
`{baseDir}/scripts/run_google_flights.sh`. Do not embed a username, home directory,
or installation path.

The bootstrap is idempotent. It stores the environment under `$XDG_CACHE_HOME` when
set, otherwise under `~/.cache/google-flights-search/venv`. It installs the pinned
dependencies from `requirements.txt`, installs Chromium, and runs a launch preflight.
Set `GOOGLE_FLIGHTS_VENV` to override the environment location. Never create a venv
inside the installed skill or under `/tmp`, and never use system Python package
installation.

Use the cron-safe bundled runner from the skill directory:

```bash
scripts/run_google_flights.sh \
  --origin SIN --destination TPE \
  --depart 2026-11-25 --return 2026-12-02 \
  --flex-days 2 --adults 2 --child-age 4 --child-age 1 \
  --airline "STARLUX" --airline "China Airlines" \
  --airline "Singapore Airlines" \
  --exclude-budget --currency SGD --output results.json
```

Set the stops filter with one of:

```bash
--stops any
--stops nonstop
--stops one-or-fewer
--stops two-or-fewer
```

Use `--nonstop` as a compatibility alias for `--stops nonstop`. Enforce the
selected limit on both the chosen departing leg and returned candidates.

Count lap infants in the total passenger count even though they do not occupy a
ticketed seat. Still verify the adult/child/infant categories in Google’s passenger
control before treating a family fare as final.

To preserve Google’s ranking and inspect expanded details:

```bash
scripts/run_google_flights.sh ... \
  --result-stage returning --select-departing-index 1 \
  --top-results 5 --sort-by google --include-details
```

Interpret `--result-stage returning` in the context of an outbound selection. Use
`--select-departing-index` when the user names or previously chose an outbound flight.
Otherwise, select Google’s first top departing flight and state that assumption. A
different outbound selection can produce different return choices and total prices.

Do not run bootstrap, `uv venv`, `uv pip`, `pip`, or Playwright browser installation
inside a cron job. Cron must call `scripts/run_google_flights.sh` directly. The
runner performs no installation and exits with an actionable error when the
isolated runtime is missing or unhealthy. Start with `--dry-run` when checking
normalization or URLs. Use `--headed` if consent or locale prompts are likely. Use
`--help` for all options.

Interpret preflight failures separately from Google results:

- `missing-python-package` (exit 10): rerun bootstrap outside cron.
- `missing-browser-binary` (exit 11): rerun bootstrap to install Chromium.
- `browser-runtime-failure` (exit 12): fix host libraries or sandbox permissions.
- `transient-error` in the search JSON: Playwright ran, but Google Flights failed;
  use the interactive fallback.

The script’s `confidence` is evidence quality, not fare quality:

- `high`: structured price-bearing cards were extracted.
- `medium`: relevant page text and prices were found but card structure was weak.
- `low`: blocked page, Google application error, missing results, or unverifiable passenger/filter state.

Treat `low` confidence, an empty itinerary list, a suspiciously generic page, or an unverified critical filter as an automation failure.
When Google shows “No results returned” together with “Oops, something went wrong,”
the runner uses Google’s Reload action once. If the page still fails, it reports
`transient-error`; do not interpret that state as no flights being available. This
error can arrive from Google’s shopping backend before passenger interaction, so
adding arbitrary delays between passenger clicks is not a reliable fix.

## Fall back interactively

Fall back after `transient-error`, `blocked`, low-confidence empty results, or any
critical unverified passenger/filter state. Do not repeatedly reload the standalone
Playwright session.

When the first pass is ineffective:

1. Open the returned `search_url` in an available in-app browser or the user’s existing Chrome session.
2. Verify route, dates, passenger categories, cabin, and currency in the visible controls.
3. Apply filters by accessible labels: stops, airlines, bags, duration, layover, and fare restrictions.
4. Inspect Dates/Date grid and Price graph for flexible trips.
5. Expand candidate rows when aircraft, cabin, legroom, amenities, operating carrier, or fare details are requested.
6. For return results, select the intended outbound before reading “Top returning flights.”
7. Capture the Best and Cheapest views, but reject options that violate constraints or hide self-transfer/airport-change tradeoffs.
8. Use desktop control only when semantic browser control cannot operate the live UI. Reuse the returned URL instead of rebuilding the search.

Google frequently changes CSS and markup. Prefer roles, labels, visible text, and screenshots over brittle class selectors. Never bypass a CAPTCHA. If Google blocks access, report the blocker and provide the search URL for the user.

## Compare systematically

For a cost-optimized flexible request:

1. Search the requested dates as the baseline.
2. Search valid outbound/return combinations within the flexibility window while preserving departure-before-return.
3. Compare preferred-airline results with the broader allowed set.
4. Check nearby airports only when the user allows them; include ground-transfer cost and time.
5. Compare total trip conditions, not only the headline price: passenger count, fare product, bags, stops, duration, airport changes, self-transfer, and booking channel.

Never infer that a headline fare includes checked bags or a premium fare family. Never label a Scoot result “ScootPlus” unless the product is visible after selection or in booking options.

Keep each leg distinct. A result can use Singapore Airlines outbound and EVA Air
returning, or be marketed by one carrier and operated by another. Never flatten that
into “Singapore Airlines/EVA” without identifying which carrier applies to which leg.

## Track prices safely

Tracking changes the user’s Google account and may generate email. Ask for explicit confirmation immediately before toggling Track prices. Confirm whether to track exact dates, any dates, a route, or a selected itinerary. Record the active filters because a tracking alert is only useful when its scope is clear.

Do not promise a fixed alert limit; Google may change account limits. If the user mentions “up to 100,” present it as a user-provided expectation and verify the current UI.

## Report

Include:

- search time, locale, and currency
- normalized traveler mix and every assumption
- exact route/date combinations checked
- best constraint-compliant options with observed price text, airline, times, stops, duration, fare/bag caveats, and source URL
- whether the list is Top departing flights or Top returning flights, its displayed order, and the requested limit
- per-leg marketing/operating airlines, aircraft, cabin, average legroom, amenities, and overnight-day offsets when visible
- the selected outbound context beside every returning option
- cheapest rejected options and the reason for rejection
- date-grid/price-graph insight when visible
- whether Google calls prices low, typical, or high and any prediction, clearly attributed
- critical items that remain unverified
- a concise recommendation and next check/track action

Prices are volatile. Tell the user to recheck the final total and passenger/fare details on the airline or booking site before payment.
