# Google Flights search playbook

## Contents

- Search strategy
- Passenger and fare safeguards
- Airline and budget-carrier constraints
- Departing, returning, and expanded leg details
- Google Flights tools
- Interactive fallback
- Result checklist

## Search strategy

Use a layered search so a restrictive query does not hide useful comparisons:

1. Baseline: requested route, dates, passengers, and cabin.
2. Flexible dates: every valid outbound/return combination in the requested ± window, or the visible Date grid/Price graph.
3. Airline pass: preferred airlines first, then the wider allowed set.
4. Airport pass: nearby origin/destination airports only with permission. Google Flights accepts up to seven airports on each side, but verify this in the current UI.
5. Quality pass: apply stops, duration, layover, bags, fare family, airport-change, and self-transfer constraints.

Normalize stop requests to `any`, `nonstop`, `one-or-fewer`, or `two-or-fewer`.
Apply the same ceiling to both legs unless the user explicitly gives different
outbound and return limits. Verify each observed card: treat unknown stop counts as
unverified rather than assuming compliance.

For vague destinations, use Explore or remove the destination after applying reusable filters. Recheck filters after changing modes because carry-over behavior can change.

## Passenger and fare safeguards

- Use ages on the departure date.
- A traveler under two can be infant-in-seat or infant-on-lap. Never guess silently.
- A child turning two during the trip may require a seat for the whole itinerary; verify with the operating airline.
- Search the exact traveler mix. A one-adult headline fare can differ from family availability.
- Record whether the displayed amount says per traveler, round trip, or total. If the label is unclear, report the price verbatim and mark the total unverified.
- Do not assume children receive a discount.
- Compare carry-on and checked-bag costs. Google’s Bags control adjusts displayed prices from partner-provided data; verify the operating airline’s final policy.
- “Basic Economy” or equivalent restrictions vary by market and airline. Only claim exclusion when the UI confirms the filter or fare brand.

## Airline and budget-carrier constraints

Treat airline preferences as one of:

- preferred: rank these first but allow alternatives
- allowlist: show only these airlines
- tracking set: create separate comparisons or alerts for these airlines

Do not maintain a permanent “budget airline” truth table in the skill; business models and fare products change. Use the user’s stated exclusions, current Google labels, and airline fare details. When unsure, flag the classification.

ScootPlus is a fare product on Scoot, not a separate carrier. An airline-level filter cannot guarantee ScootPlus. Select the itinerary and verify the fare product before presenting it as compliant.

Codeshares need both marketing and operating carriers recorded when an airline constraint matters.

## Departing, returning, and expanded leg details

Treat Google’s lists as stages:

- **Top departing flights:** ranked outbound choices.
- **Top returning flights:** return choices shown only after selecting an outbound.

If the user requests returning flights without choosing an outbound, use the first
Google-ranked departing flight only as an explicit assumption. Report the selected
outbound with every return candidate because its carrier, timing, and price affect the
round trip. Preserve Google’s displayed rank when the user says “top”; do not silently
re-sort by price. Apply the requested cap, such as five.

Expand each requested row when possible and record, per leg:

- departure/arrival time and next-day offsets
- origin/destination, duration, and stops
- marketing and operating carrier
- aircraft model
- cabin or fare product
- average legroom
- Wi-Fi, power, entertainment, emissions, and baggage notes when visible

Use `null` or “not visible” for missing details; never fill aircraft or legroom from
general fleet knowledge. Keep mixed carriers leg-specific. For example:

```json
{
  "departing": {"marketing_airline": "Singapore Airlines"},
  "returning": {"marketing_airline": "EVA Air"}
}
```

Do not imply that this is an all-Singapore-Airlines itinerary. Also distinguish a
codeshare’s marketing airline from its operating airline when Google exposes both.

## Google Flights tools

- **Dates / Date grid:** compare adjacent travel dates; use for ±1–2 day flexibility.
- **Price graph:** inspect weekly or monthly trends.
- **Best:** balances price and convenience.
- **Cheapest:** may include online travel agencies, self-transfers, or airport changes; inspect warnings.
- **Airports:** compare alternatives and add transfer cost/time.
- **Bags:** incorporate supported carry-on/checked-bag fees into displayed prices.
- **Price insight/history:** attribute “low,” “typical,” “high,” and predictions to Google; do not turn them into guarantees.
- **Track prices:** may support selected dates or Any dates. It requires a signed-in account and explicit confirmation before activation.
- **Explore / Flight Deals:** useful for vague regions or flexible ideas. AI deal search is experimental and may require sign-in, so verify its suggestions against the normalized constraints.

## Interactive fallback

The automation runner returns a natural-language Google Flights URL that can be reused interactively. In the browser:

- Treat “No results returned” plus “Oops, something went wrong” as a Google
  application error, not evidence that no itinerary exists. The runner retries
  Google’s Reload action once; use interactive Chrome if `transient-error` persists.
- Do not blame passenger-click timing when the error was visible before those
  controls were changed.

1. Dismiss only ordinary consent dialogs; never bypass bot checks.
2. Confirm all traveler chips individually.
3. Confirm dates and route after every major filter change.
4. Apply airline exclusions and stops.
5. Open Bags, duration, layover, and fare controls as relevant.
6. Inspect at least the first several result cards in Best and Cheapest.
7. Select promising itineraries to reveal return-flight and fare-product details.
8. Capture visible evidence or quote labels verbatim.

If desktop control is required, operate conservatively: avoid booking, payment, sign-in changes, or Track prices without confirmation.

## Result checklist

For each recommended itinerary record:

- observed price text and whether total/per traveler is verified
- outbound and return dates
- airport pair
- marketing and operating airline when visible
- whether the leg is departing or returning and its Google-displayed rank
- flight times and overnight arrival
- stops, layovers, total duration, airport changes, and self-transfer
- aircraft, cabin, average legroom, and amenities when expanded
- fare family/product
- carry-on and checked-bag status
- booking channel
- date/time observed
- direct Google Flights search URL

Also record rejected low-price options and their disqualifying condition. This makes “optimized for cost” auditable rather than merely returning the first cheap card.
