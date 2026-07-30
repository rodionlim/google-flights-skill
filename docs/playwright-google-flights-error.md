# Playwright and Google Flights `ErrorResponse`

This note records the investigation performed on 30 July 2026 after standalone
Playwright searches showed:

```text
No results returned.
Oops, something went wrong.
```

The same searches worked in the user's existing interactive Chrome session.

## Finding

The failure occurred in Google Flights' shopping backend, not while Playwright
was changing passenger controls.

The page sent:

```text
POST /_/FlightsFrontendUi/data/travel.frontend.flights.
FlightsFrontendService/GetShoppingResults
```

Google returned HTTP `200`, but the captured response body contained:

```text
type.googleapis.com/travel.frontend.flights.ErrorResponse
```

The payload included the numeric value `13`, opaque identifiers, and no
human-readable cause. Google does not publish the private response schema, so
the value must not be presented as a confirmed error code. The trace does not
establish whether the cause was an internal transient failure, session
validation, anti-automation handling, or something else.

`GetShoppingResults` is the internal service that receives the current route,
dates, traveler state, cabin, and filters and returns the itineraries, prices,
and rankings used to render the flight cards. The surrounding Flights page and
its assets loaded normally; this service returned the structured application
error that the page rendered as the generic “Oops” state.

## Tests performed

The same SIN–TPE search was tested with:

- a fresh Playwright browser context and natural-language search URL
- a fresh context and encoded Google Flights deep link
- a temporary persistent Playwright profile
- installed Google Chrome through Playwright
- headed and headless operation
- Singapore locale, timezone, and `gl=SG`
- route and dates entered through the visible Google Flights form
- slower passenger interaction and waiting before passenger changes

All failing attempts reached `GetShoppingResults` successfully and received
HTTP `200` with an `ErrorResponse`. The error was also observed before any
passenger interaction. Increasing the delay between passenger clicks therefore
does not address this failure.

The passenger automation itself successfully verified:

- 2 adults
- 1 child aged 2–11
- 0 infants in their own seat
- 1 infant on lap

Google's collapsed control displays the total as `4 passengers`; the individual
category counters are what establish that this is not four adults.

## Why interactive Chrome may work

The existing Chrome session differs from a new Playwright context in several
ways:

- established Google, consent, locale, and experiment cookies
- existing local/session storage and cached state
- a longer-lived browser profile and possibly a signed-in session
- different automation-identification characteristics

These are plausible explanations, not proven causes. A temporary persistent
Playwright profile still begins empty, so its failure does not rule out an
established-session effect. It also does not rule out automation-related
handling.

Do not copy cookies from the user's normal Chrome profile, automate Google
sign-in, use stealth patches, or bypass CAPTCHA/bot checks. If the hypothesis
needs further testing, use a dedicated headed Playwright profile and let the
user complete any consent or sign-in manually before reusing that profile.

## Current handling

The runner now:

1. sets and verifies each traveler category through semantic controls;
2. detects “No results returned” plus the generic “Oops” state;
3. uses Google's Reload action once;
4. reports `transient-error` if the error persists; and
5. requests interactive Chrome fallback instead of reporting that no flights
   exist.

This is a resilience fix, not a way to force Google's private service to return
results.

## Reproducing the network trace

Enable Playwright tracing around the search:

```python
context.tracing.start(screenshots=True, snapshots=True)
page.goto(search_url, wait_until="domcontentloaded")
# Wait for results or the visible error state.
context.tracing.stop(path="/tmp/google-flights-trace.zip")
```

The archive contains:

- `trace.network`: request and response metadata
- `trace.trace`: actions, timing, and DOM snapshots
- `resources/`: captured response bodies and page assets

To locate the shopping request:

```bash
unzip -p /tmp/google-flights-trace.zip trace.network |
  jq -c 'select(
    .type == "resource-snapshot" and
    (.snapshot.request.url | contains("GetShoppingResults"))
  ) | {
    request: .snapshot.request,
    response: .snapshot.response
  }'
```

Read the response resource named by
`.snapshot.response.content._sha1` from the archive's `resources/` directory.
Also monitor `requestfailed`, HTTP status codes, `pageerror`, and console errors;
in this investigation none explained the failure because the application error
arrived inside a successful HTTP response.

