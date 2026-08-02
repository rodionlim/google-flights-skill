#!/usr/bin/env python3
"""Search Google Flights through Playwright and emit auditable JSON.

The page is intentionally opened through Google's natural-language flight query
because the site's opaque deep-link parameters and markup change frequently.
"""

from __future__ import annotations

import argparse
import itertools
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlencode


PRICE_RE = re.compile(
    r"(?<!\w)(?:SGD|USD|EUR|GBP|AUD|CAD|JPY|TWD|HKD|MYR|THB|IDR|PHP|INR|KRW|CNY|RMB|US\$|S\$|NT\$|€|£|¥|\$)"
    r"\s?[\d][\d,.]*",
    re.IGNORECASE,
)
TIME_RE = re.compile(
    r"\b(?:1[0-2]|0?[1-9]):[0-5]\d\s?[ap]\.?m\.?|\b(?:[01]?\d|2[0-3]):[0-5]\d\b",
    re.IGNORECASE,
)
DURATION_RE = re.compile(r"\b\d+\s*hr(?:s)?(?:\s*\d+\s*min)?\b", re.IGNORECASE)
ROUTE_RE = re.compile(r"\b[A-Z]{3}\s*[–-]\s*[A-Z]{3}\b")
STOP_RE = re.compile(r"\b(?:nonstop|\d+\s+stops?)\b", re.IGNORECASE)
AIRCRAFT_RE = re.compile(
    r"\b(?:"
    r"Airbus\s+A\d{3}(?:-\d{2,3})?|"
    r"Boeing\s+\d{3}(?:-\d{1,3})?(?:\s+(?:Dreamliner|MAX\s+\d+))?|"
    r"Embraer\s+E?\d{3}(?:-E2)?|"
    r"ATR\s+\d{2}(?:-\d{3})?|"
    r"Bombardier\s+(?:CRJ\d+|Q\d+)|"
    r"De Havilland\s+(?:Dash\s+8|Canada\s+DHC-\d+)"
    r")\b",
    re.IGNORECASE,
)
CABIN_RE = re.compile(r"\b(?:basic economy|premium economy|economy|business|first)\b", re.IGNORECASE)
LEGROOM_RE = re.compile(
    r"(?:\b(?:above|below)?\s*average\s+legroom\s*\(\d{2,3}(?:\.\d+)?\s*"
    r"(?:in(?:ches)?|cm)\)|\b\d{2,3}(?:\.\d+)?\s*(?:in(?:ches)?|cm)\s+"
    r"(?:of\s+)?(?:average\s+)?legroom\b)",
    re.IGNORECASE,
)
EMISSIONS_RE = re.compile(r"\b[\d,.]+\s*kg\s+CO2e\b", re.IGNORECASE)
OPERATED_BY_RE = re.compile(
    r"\boperated by\s+(.+?)(?=\s+(?:Airbus|Boeing|Embraer|ATR|Bombardier|De Havilland|"
    r"Economy|Premium Economy|Business|First|\d{2,3}(?:\.\d+)?\s*(?:in|cm)\b|$))",
    re.IGNORECASE,
)
BLOCK_PATTERNS = (
    "unusual traffic",
    "not a robot",
    "captcha",
    "automated queries",
    "before you continue to google",
)
TRANSIENT_ERROR_PATTERNS = (
    "oops, something went wrong",
    "no results returned",
)


@dataclass(frozen=True)
class Travelers:
    adults: int = 1
    children: tuple[int, ...] = ()
    infants_in_seat: int = 0
    infants_on_lap: int = 0

    @classmethod
    def from_args(cls, args: argparse.Namespace) -> tuple["Travelers", list[str]]:
        warnings: list[str] = []
        children: list[int] = []
        inferred_in_seat = args.infants_in_seat
        for age in args.child_age:
            if age < 0 or age > 17:
                raise ValueError(f"child age must be 0–17, got {age}")
            if age < 2:
                inferred_in_seat += 1
                warnings.append(
                    f"Age {age} was treated as infant-in-seat because lap/seat status was not supplied."
                )
            else:
                children.append(age)
        if args.adults < 1:
            raise ValueError("at least one adult is required")
        if min(inferred_in_seat, args.infants_on_lap) < 0:
            raise ValueError("infant counts cannot be negative")
        if args.infants_on_lap > args.adults:
            raise ValueError("infants-on-lap cannot exceed adults")
        return (
            cls(args.adults, tuple(children), inferred_in_seat, args.infants_on_lap),
            warnings,
        )

    @property
    def ticketed_count(self) -> int:
        return self.adults + len(self.children) + self.infants_in_seat

    @property
    def passenger_count(self) -> int:
        return self.ticketed_count + self.infants_on_lap

    def query_phrase(self) -> str:
        parts = [f"{self.adults} adult{'s' if self.adults != 1 else ''}"]
        if self.children:
            child_label = "child age" if len(self.children) == 1 else "children ages"
            parts.append(f"{len(self.children)} {child_label} {', '.join(map(str, self.children))}")
        if self.infants_in_seat:
            parts.append(f"{self.infants_in_seat} infant{'s' if self.infants_in_seat != 1 else ''} in seat")
        if self.infants_on_lap:
            parts.append(f"{self.infants_on_lap} infant{'s' if self.infants_on_lap != 1 else ''} on lap")
        return ", ".join(parts)


@dataclass(frozen=True)
class SearchSpec:
    origins: tuple[str, ...]
    destinations: tuple[str, ...]
    depart: date
    return_date: date | None
    flex_days: int
    travelers: Travelers
    cabin: str
    currency: str
    locale: str
    airlines: tuple[str, ...] = ()
    exclude_airlines: tuple[str, ...] = ()
    stops: str = "any"
    exclude_budget: bool = False
    bags: int | None = None
    max_duration: int | None = None

    def date_pairs(self) -> list[tuple[date, date | None]]:
        shifts = range(-self.flex_days, self.flex_days + 1)
        if self.return_date is None:
            return [(self.depart + timedelta(days=shift), None) for shift in shifts]
        pairs = [
            (self.depart + timedelta(days=out_shift), self.return_date + timedelta(days=back_shift))
            for out_shift, back_shift in itertools.product(shifts, shifts)
        ]
        return [(out, back) for out, back in pairs if back and back > out]

    def query(self, depart: date, return_date: date | None) -> str:
        origin = ", ".join(self.origins)
        destination = ", ".join(self.destinations)
        # Keep the URL query deliberately small. Google currently ignores some
        # otherwise valid flight queries when too many natural-language filters
        # are appended. Fine-grained constraints are verified after page load.
        phrase = f"Flights to {destination} from {origin} on {depart.isoformat()}"
        if return_date:
            phrase += f" through {return_date.isoformat()}"
        else:
            phrase += " one way"
        # Google treats a natural-language total such as "4 passengers" as four
        # adults, and currently ignores category phrases such as "1 infant on
        # lap". The Playwright pass sets and verifies every passenger counter
        # after navigation instead.
        phrase += f" {self.cabin}"
        stop_phrases = {
            "nonstop": " nonstop",
            "one-or-fewer": " 1 stop or fewer",
            "two-or-fewer": " 2 stops or fewer",
        }
        phrase += stop_phrases.get(self.stops, "")
        return phrase

    def url(self, depart: date, return_date: date | None) -> str:
        params = {"q": self.query(depart, return_date), "hl": self.locale, "curr": self.currency}
        return "https://www.google.com/travel/flights?" + urlencode(params)


@dataclass
class Attempt:
    depart: str
    return_date: str | None
    search_url: str
    status: str
    confidence: str
    travelers_verified: bool = False
    transient_retries: int = 0
    result_stage: str = "departing"
    selected_departing: dict[str, Any] | None = None
    paired_itineraries: list[dict[str, Any]] = field(default_factory=list)
    title: str = ""
    cards: list[dict[str, Any]] = field(default_factory=list)
    price_mentions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    screenshot: str | None = None


def split_values(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(item.strip() for value in values for item in value.split(",") if item.strip())


def parse_iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("use YYYY-MM-DD") from exc


def compact(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def unique(items: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(items))


def price_number(price_text: str) -> float | None:
    numeric = re.sub(r"[^\d,.]", "", price_text)
    if not numeric:
        return None
    if "," in numeric and "." in numeric:
        numeric = numeric.replace(",", "") if numeric.rfind(".") > numeric.rfind(",") else numeric.replace(".", "").replace(",", ".")
    elif "," in numeric:
        tail = numeric.rsplit(",", 1)[-1]
        numeric = numeric.replace(",", ".") if len(tail) == 2 else numeric.replace(",", "")
    try:
        return float(numeric)
    except ValueError:
        return None


def displayed_airlines(text: str) -> list[str]:
    times = list(TIME_RE.finditer(text))
    duration = DURATION_RE.search(text)
    if len(times) < 2 or not duration or times[1].end() >= duration.start():
        return []
    value = text[times[1].end() : duration.start()].strip(" ·–-")
    value = re.sub(r"(?<=[a-z])(?=[A-Z])", " · ", value)
    return [part.strip() for part in re.split(r"\s*[·|/]\s*", value) if part.strip()]


def structured_card(text: str) -> dict[str, Any]:
    times = [match.group(0) for match in TIME_RE.finditer(text)]
    duration = DURATION_RE.search(text)
    route = ROUTE_RE.search(text)
    stops = STOP_RE.search(text)
    aircraft = AIRCRAFT_RE.search(text)
    cabin = CABIN_RE.search(text)
    legroom = LEGROOM_RE.search(text)
    emissions = EMISSIONS_RE.search(text)
    operated_by = OPERATED_BY_RE.search(text)
    lowered = text.casefold()
    amenities: list[str] = []
    if "wi-fi" in lowered or "wifi" in lowered:
        amenities.append("Wi-Fi")
    if "in-seat power" in lowered or "power outlet" in lowered:
        amenities.append("in-seat power")
    if "usb" in lowered:
        amenities.append("USB power")
    if "stream entertainment" in lowered:
        amenities.append("streaming entertainment")
    if "on-demand video" in lowered:
        amenities.append("on-demand video")
    return {
        "departure_time": times[0] if times else None,
        "arrival_time": times[1] if len(times) > 1 else None,
        "displayed_airlines": displayed_airlines(text),
        "operating_airline": operated_by.group(1).strip(" ·,") if operated_by else None,
        "duration": duration.group(0) if duration else None,
        "route": route.group(0) if route else None,
        "stops": stops.group(0) if stops else None,
        "aircraft": aircraft.group(0) if aircraft else None,
        "cabin": cabin.group(0) if cabin else None,
        "average_legroom": legroom.group(0) if legroom else None,
        "emissions": emissions.group(0) if emissions else None,
        "amenities": amenities,
        "details_observed": bool(aircraft or legroom),
    }


def observed_stop_count(text: str) -> int | None:
    if re.search(r"\bnonstop\b", text, re.IGNORECASE):
        return 0
    match = re.search(r"\b(\d+)\s+stops?\b", text, re.IGNORECASE)
    return int(match.group(1)) if match else None


def matches_stops_filter(text: str, stops_filter: str) -> bool:
    if stops_filter == "any":
        return True
    maximum = {"nonstop": 0, "one-or-fewer": 1, "two-or-fewer": 2}[stops_filter]
    observed = observed_stop_count(text)
    return observed is not None and observed <= maximum


def extract_cards(
    texts: Iterable[str],
    airlines: tuple[str, ...] = (),
    *,
    limit: int = 20,
    sort_by: str = "price",
    stops_filter: str = "any",
) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    seen: set[str] = set()
    airline_terms = tuple(term.casefold() for term in airlines)
    for google_rank, raw in enumerate(texts, start=1):
        text = compact(raw)
        prices = unique(match.group(0) for match in PRICE_RE.finditer(text))
        if not prices or len(text) < 20 or len(text) > 1600:
            continue
        has_itinerary_signal = bool(TIME_RE.search(text)) or any(
            token in text.casefold() for token in ("nonstop", "stop", "round trip", "one way", "hour", "min")
        )
        if not has_itinerary_signal:
            continue
        if not matches_stops_filter(text, stops_filter):
            continue
        if airline_terms and not any(term in text.casefold() for term in airline_terms):
            # Keep the card because airline filters in the query can be imperfect;
            # callers need evidence to decide whether it is compliant.
            compliance = "unverified"
        else:
            compliance = "matched" if airline_terms else "not-requested"
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        cards.append(
            {
                "google_rank": google_rank,
                "price_text": prices,
                "price_number": price_number(prices[0]),
                "airline_preference_match": compliance,
                "stops_filter": stops_filter,
                "stops_filter_match": True,
                **structured_card(text),
                "observed_text": text,
            }
        )
    if sort_by == "price":
        cards.sort(
            key=lambda card: (
                card["price_number"] is None,
                card["price_number"] if card["price_number"] is not None else float("inf"),
                card["google_rank"],
            )
        )
    return cards[:limit]


def classify_page(body: str, cards: list[dict[str, Any]]) -> tuple[str, str, list[str]]:
    lowered = body.casefold()
    warnings: list[str] = []
    if any(pattern in lowered for pattern in BLOCK_PATTERNS):
        return "blocked", "low", ["Google presented a consent or bot-check page; use interactive fallback."]
    if cards:
        return "ok", "high", warnings
    if has_transient_google_error(body):
        return (
            "transient-error",
            "low",
            [
                "Google Flights returned its generic application error instead of results; "
                "use the interactive Chrome fallback."
            ],
        )
    if PRICE_RE.search(body) and ("flight" in lowered or "depart" in lowered):
        warnings.append("Prices were visible, but structured itinerary cards were not reliably extracted.")
        return "partial", "medium", warnings
    warnings.append("No trustworthy flight-price results were extracted.")
    return "no-results", "low", warnings


def has_transient_google_error(body: str) -> bool:
    lowered = body.casefold()
    return TRANSIENT_ERROR_PATTERNS[0] in lowered or (
        TRANSIENT_ERROR_PATTERNS[1] in lowered and "reload" in lowered
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", action="append", required=True, help="Airport/city; repeat or comma-separate (max 7)")
    parser.add_argument("--destination", action="append", required=True, help="Airport/city; repeat or comma-separate (max 7)")
    parser.add_argument("--depart", required=True, type=parse_iso_date)
    parser.add_argument("--return", dest="return_date", type=parse_iso_date)
    parser.add_argument("--flex-days", type=int, default=0, choices=range(0, 4), metavar="{0,1,2,3}")
    parser.add_argument("--adults", type=int, default=1)
    parser.add_argument("--child-age", type=int, action="append", default=[], help="Age 0–17; repeat per child")
    parser.add_argument("--infants-in-seat", type=int, default=0)
    parser.add_argument("--infants-on-lap", type=int, default=0)
    parser.add_argument("--cabin", choices=("economy", "premium economy", "business", "first"), default="economy")
    parser.add_argument("--currency", default="USD")
    parser.add_argument("--locale", default="en")
    parser.add_argument("--airline", action="append", default=[])
    parser.add_argument("--exclude-airline", action="append", default=[])
    stops_group = parser.add_mutually_exclusive_group()
    stops_group.add_argument(
        "--stops",
        choices=("any", "nonstop", "one-or-fewer", "two-or-fewer"),
        default="any",
        help="Maximum stops allowed on each leg",
    )
    stops_group.add_argument(
        "--nonstop",
        action="store_const",
        dest="stops",
        const="nonstop",
        help="Compatibility alias for --stops nonstop",
    )
    parser.add_argument("--exclude-budget", action="store_true")
    parser.add_argument("--bags", type=int)
    parser.add_argument("--max-duration", type=int, help="Maximum itinerary duration in hours")
    parser.add_argument("--headed", action="store_true")
    parser.add_argument(
        "--browser-channel",
        choices=("chromium", "chrome", "msedge"),
        default="chromium",
        help="Use installed Chrome/Edge, or Playwright's Chromium build",
    )
    parser.add_argument("--timeout", type=int, default=45, help="Page timeout in seconds")
    parser.add_argument("--settle-seconds", type=float, default=4.0)
    parser.add_argument("--max-searches", type=int, default=25, help="Safety cap for flexible-date page loads")
    parser.add_argument(
        "--result-stage",
        choices=("departing", "returning"),
        default="departing",
        help="Return Google-ranked outbound cards or return cards after selecting an outbound",
    )
    parser.add_argument(
        "--select-departing-index",
        type=int,
        default=1,
        help="One-based Google rank to select before collecting returning flights",
    )
    parser.add_argument("--top-results", type=int, default=10, help="Maximum cards per date search (1–20)")
    parser.add_argument(
        "--sort-by",
        choices=("google", "price"),
        default="price",
        help="Preserve Google's displayed ranking or sort extracted cards by price",
    )
    parser.add_argument(
        "--include-details",
        action="store_true",
        help="Expand semantic flight-detail controls to capture aircraft, cabin, and legroom",
    )
    parser.add_argument("--screenshot-dir", type=Path)
    parser.add_argument("--output", type=Path, help="Write JSON here; stdout is always emitted")
    parser.add_argument("--dry-run", action="store_true", help="Normalize and emit URLs without launching Playwright")
    return parser


def make_spec(args: argparse.Namespace) -> tuple[SearchSpec, list[str]]:
    origins = split_values(args.origin)
    destinations = split_values(args.destination)
    if not origins or not destinations:
        raise ValueError("at least one origin and destination are required")
    if len(origins) > 7 or len(destinations) > 7:
        raise ValueError("Google Flights supports at most seven origins and seven destinations")
    if args.return_date and args.return_date <= args.depart:
        raise ValueError("return date must be after departure")
    if args.bags is not None and args.bags < 0:
        raise ValueError("bags cannot be negative")
    travelers, warnings = Travelers.from_args(args)
    spec = SearchSpec(
        origins=origins,
        destinations=destinations,
        depart=args.depart,
        return_date=args.return_date,
        flex_days=args.flex_days,
        travelers=travelers,
        cabin=args.cabin,
        currency=args.currency.upper(),
        locale=args.locale,
        airlines=split_values(args.airline),
        exclude_airlines=split_values(args.exclude_airline),
        stops=args.stops,
        exclude_budget=args.exclude_budget,
        bags=args.bags,
        max_duration=args.max_duration,
    )
    if args.exclude_budget:
        warnings.append("Budget-carrier exclusion is a requested constraint, not a verified permanent airline classification.")
    return spec, warnings


def collect_candidate_texts(page: Any) -> list[str]:
    selectors = ('[role="listitem"]', "li")
    collected: list[str] = []
    for selector in selectors:
        try:
            collected.extend(page.locator(selector).all_inner_texts())
        except Exception:
            continue
    return unique(compact(text) for text in collected if compact(text))


def candidate_card_locators(page: Any, stops_filter: str = "any") -> list[Any]:
    for selector in ('[role="listitem"]', "li"):
        matches: list[Any] = []
        locator = page.locator(selector)
        try:
            for index in range(locator.count()):
                candidate = locator.nth(index)
                text = compact(candidate.inner_text(timeout=1500))
                if (
                    PRICE_RE.search(text)
                    and TIME_RE.search(text)
                    and matches_stops_filter(text, stops_filter)
                ):
                    matches.append(candidate)
        except Exception:
            continue
        if matches:
            return matches
    return []


def collect_card_texts(
    page: Any,
    limit: int,
    include_details: bool,
    stops_filter: str = "any",
) -> tuple[list[str], int]:
    cards = candidate_card_locators(page, stops_filter)[:limit]
    texts: list[str] = []
    expanded = 0
    detail_name = re.compile(r"(?:flight\s+)?details|expand", re.IGNORECASE)
    for card in cards:
        text = compact(card.inner_text(timeout=2000))
        if include_details:
            try:
                buttons = card.get_by_role("button")
                for index in range(buttons.count()):
                    button = buttons.nth(index)
                    name = " ".join(
                        filter(
                            None,
                            (
                                button.get_attribute("aria-label"),
                                button.get_attribute("title"),
                                compact(button.inner_text(timeout=500)),
                            ),
                        )
                    )
                    if detail_name.search(name):
                        button.click(timeout=1500)
                        page.wait_for_timeout(350)
                        text = compact(card.inner_text(timeout=2000))
                        expanded += 1
                        button.click(timeout=1500)
                        break
            except Exception:
                pass
        texts.append(text)
    return texts, expanded


def select_departing_card(
    page: Any,
    one_based_index: int,
    timeout_ms: int,
    stops_filter: str = "any",
) -> dict[str, Any]:
    cards = candidate_card_locators(page, stops_filter)
    if one_based_index < 1 or one_based_index > len(cards):
        raise RuntimeError(
            f"departing index {one_based_index} is unavailable; {len(cards)} price-bearing cards were found"
        )
    card = cards[one_based_index - 1]
    text = compact(card.inner_text(timeout=2000))
    selected = extract_cards(
        [text],
        limit=1,
        sort_by="google",
        stops_filter=stops_filter,
    )
    if selected:
        selected[0]["google_rank"] = one_based_index
    links = card.get_by_role("link")
    link_count = links.count()
    if link_count != 1:
        raise RuntimeError(
            f"departing card {one_based_index} exposed {link_count} selection links; expected exactly one"
        )
    links.nth(0).click(timeout=timeout_ms)
    page.get_by_text(re.compile(r"Top returning flights", re.IGNORECASE)).wait_for(timeout=timeout_ms)
    return selected[0] if selected else {"google_rank": one_based_index, "observed_text": text}


def dismiss_consent(page: Any) -> None:
    for label in ("Accept all", "I agree", "Reject all", "No thanks"):
        try:
            button = page.get_by_role("button", name=re.compile(f"^{re.escape(label)}$", re.IGNORECASE))
            if button.count() and button.first.is_visible():
                button.first.click(timeout=1500)
                page.wait_for_timeout(500)
                return
        except Exception:
            continue


def passenger_counter_value(group: Any) -> int:
    values = {
        int(value)
        for value in re.findall(r"(?m)^\s*(\d+)\s*$", group.inner_text(timeout=2000))
    }
    if len(values) != 1:
        raise RuntimeError(f"could not read passenger counter from {sorted(values)}")
    return values.pop()


def set_passenger_counter(
    dialog: Any,
    *,
    group_label: str,
    remove_label: str,
    add_label: str,
    target: int,
    minimum: int = 0,
) -> None:
    remove = dialog.get_by_role("button", name=remove_label, exact=True)
    add = dialog.get_by_role("button", name=add_label, exact=True)
    if remove.count() != 1 or add.count() != 1:
        raise RuntimeError(f"Google's passenger controls changed for {group_label}")

    while remove.is_enabled():
        remove.click(timeout=2000)
    for _ in range(target - minimum):
        if not add.is_enabled():
            raise RuntimeError(f"Google would not allow {target} for {group_label}")
        add.click(timeout=2000)

    group = dialog.get_by_label(group_label, exact=True)
    if group.count() != 1:
        raise RuntimeError(f"Google's passenger counter changed for {group_label}")
    observed = passenger_counter_value(group)
    if observed != target:
        raise RuntimeError(
            f"passenger verification failed for {group_label}: "
            f"requested {target}, observed {observed}"
        )


def configure_travelers(page: Any, travelers: Travelers, timeout_ms: int) -> None:
    passenger_button = page.get_by_role(
        "button",
        name=re.compile(r"\d+\s+passengers?, change number of passengers\.?", re.IGNORECASE),
    )
    if passenger_button.count() != 1:
        raise RuntimeError("Google's passenger selector was not uniquely available")
    passenger_button.click(timeout=timeout_ms)

    dialog = page.get_by_role("dialog", name="Number of passengers", exact=True)
    dialog.wait_for(state="visible", timeout=timeout_ms)
    counters = (
        (
            "Number of adult passengers",
            "Remove adult",
            "Add adult",
            travelers.adults,
            1,
        ),
        (
            "Number of children aged 2 to 11",
            "Remove child aged 2 to 11",
            "Add child aged 2 to 11",
            len(travelers.children),
            0,
        ),
        (
            "Number of infants in their own seat",
            "Remove infant in seat",
            "Add infant in seat",
            travelers.infants_in_seat,
            0,
        ),
        (
            "Number of infants on lap",
            "Remove infant on lap",
            "Add infant on lap",
            travelers.infants_on_lap,
            0,
        ),
    )
    for group_label, remove_label, add_label, target, minimum in counters:
        set_passenger_counter(
            dialog,
            group_label=group_label,
            remove_label=remove_label,
            add_label=add_label,
            target=target,
            minimum=minimum,
        )

    done = dialog.get_by_role("button", name="Done", exact=True)
    if done.count() != 1:
        raise RuntimeError("Google's passenger dialog did not expose a unique Done button")
    done.click(timeout=timeout_ms)
    dialog.wait_for(state="hidden", timeout=timeout_ms)


def retry_transient_google_error(page: Any, settle_ms: int, timeout_ms: int) -> bool:
    """Use Google's own Reload action once when its flight backend returns an error."""
    page.wait_for_timeout(settle_ms)
    body = compact(page.locator("body").inner_text(timeout=timeout_ms))
    if not has_transient_google_error(body):
        return False

    reload_button = page.get_by_role("button", name="Reload", exact=True)
    if reload_button.count() == 1 and reload_button.is_visible():
        reload_button.click(timeout=timeout_ms)
    else:
        page.reload(wait_until="domcontentloaded", timeout=timeout_ms)
    page.wait_for_timeout(settle_ms)
    return True


def run_browser(spec: SearchSpec, args: argparse.Namespace) -> list[Attempt]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is missing from this interpreter. Run `scripts/bootstrap_runtime.sh` "
            "once, then use `scripts/run_google_flights.sh`, or use interactive fallback."
        ) from exc

    attempts: list[Attempt] = []
    pairs = spec.date_pairs()
    if len(pairs) > args.max_searches:
        pairs = pairs[: args.max_searches]
    if args.screenshot_dir:
        args.screenshot_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright:
        launch_options: dict[str, Any] = {"headless": not args.headed}
        if args.browser_channel != "chromium":
            launch_options["channel"] = args.browser_channel
        browser = playwright.chromium.launch(**launch_options)
        context = browser.new_context(locale=spec.locale, viewport={"width": 1440, "height": 1100})
        page = context.new_page()
        page.set_default_timeout(args.timeout * 1000)
        for index, (depart, return_date) in enumerate(pairs, start=1):
            url = spec.url(depart, return_date)
            attempt = Attempt(depart.isoformat(), return_date.isoformat() if return_date else None, url, "error", "low")
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=args.timeout * 1000)
                dismiss_consent(page)
                configure_travelers(page, spec.travelers, args.timeout * 1000)
                attempt.travelers_verified = True
                if retry_transient_google_error(
                    page,
                    int(args.settle_seconds * 1000),
                    args.timeout * 1000,
                ):
                    attempt.transient_retries = 1
                    attempt.warnings.append(
                        "Google Flights returned its generic error; its Reload action was tried once."
                    )
                attempt.title = page.title()
                attempt.result_stage = args.result_stage
                if args.result_stage == "returning":
                    if return_date is None:
                        raise RuntimeError("returning-flight results require a round trip")
                    attempt.selected_departing = select_departing_card(
                        page,
                        args.select_departing_index,
                        args.timeout * 1000,
                        spec.stops,
                    )
                    page.wait_for_timeout(int(args.settle_seconds * 1000))
                body = compact(page.locator("body").inner_text(timeout=args.timeout * 1000))
                scan_limit = 20 if args.sort_by == "price" else args.top_results
                candidate_texts, expanded_count = collect_card_texts(
                    page,
                    scan_limit,
                    args.include_details,
                    spec.stops,
                )
                if not candidate_texts:
                    candidate_texts = collect_candidate_texts(page)
                attempt.cards = extract_cards(
                    candidate_texts,
                    spec.airlines,
                    limit=args.top_results,
                    sort_by=args.sort_by,
                    stops_filter=spec.stops,
                )
                if attempt.result_stage == "returning" and attempt.selected_departing:
                    attempt.paired_itineraries = [
                        {
                            "departing": attempt.selected_departing,
                            "returning": card,
                        }
                        for card in attempt.cards
                    ]
                if args.include_details and expanded_count == 0:
                    attempt.warnings.append(
                        "No semantic detail toggles were expanded; aircraft, cabin, or legroom may be unavailable."
                    )
                attempt.price_mentions = unique(match.group(0) for match in PRICE_RE.finditer(body))[:50]
                attempt.status, attempt.confidence, classification_warnings = classify_page(
                    body, attempt.cards
                )
                attempt.warnings.extend(classification_warnings)
                if args.screenshot_dir:
                    screenshot = args.screenshot_dir / f"{index:02d}-{depart.isoformat()}.png"
                    page.screenshot(path=str(screenshot), full_page=True)
                    attempt.screenshot = str(screenshot.resolve())
            except Exception as exc:
                attempt.warnings.append(f"{type(exc).__name__}: {exc}")
            attempts.append(attempt)
        context.close()
        browser.close()
    return attempts


def result_payload(
    spec: SearchSpec,
    warnings: list[str],
    attempts: list[Attempt],
    dry_run: bool,
    args: argparse.Namespace,
) -> dict[str, Any]:
    unverified_filters: list[str] = []
    if not attempts or any(not attempt.travelers_verified for attempt in attempts):
        unverified_filters.append("exact passenger categories")
    if spec.airlines:
        unverified_filters.append("preferred/allowed airline selection")
    if spec.exclude_airlines:
        unverified_filters.append("excluded airlines")
    if spec.exclude_budget:
        unverified_filters.append("budget-carrier exclusion")
    if spec.bags is not None:
        unverified_filters.append("bag-inclusive pricing")
    if spec.max_duration:
        unverified_filters.append("maximum itinerary duration")
    if spec.stops != "any":
        unverified_filters.append(
            "Google stops-control state; extracted cards were post-filtered from visible stop counts"
        )
    extraction_failed = any(attempt.confidence == "low" for attempt in attempts) or not attempts
    transient_failed = any(attempt.status == "transient-error" for attempt in attempts)
    return {
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "mode": "dry-run" if dry_run else "playwright",
        "request": {
            **asdict(spec),
            "depart": spec.depart.isoformat(),
            "return_date": spec.return_date.isoformat() if spec.return_date else None,
            "travelers": asdict(spec.travelers),
        },
        "warnings": warnings,
        "unverified_filters": unverified_filters,
        "result_options": {
            "stage": args.result_stage,
            "top_results": args.top_results,
            "sort_by": args.sort_by,
            "include_details": args.include_details,
            "select_departing_index": (
                args.select_departing_index if args.result_stage == "returning" else None
            ),
        },
        "attempts": [asdict(attempt) for attempt in attempts],
        "manual_handoff": {
            "required": extraction_failed or bool(unverified_filters),
            "reason": (
                "Google Flights kept returning its generic application error after one retry."
                if transient_failed
                else
                "Playwright extraction failed or was blocked."
                if extraction_failed
                else "The URL search produced comparison prices, but critical filters require visible UI verification."
                if unverified_filters
                else "No critical unverified filter was detected."
            ),
            "instructions": "Open a search_url interactively and verify passengers, filters, fare product, and final total.",
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if not 1 <= args.top_results <= 20:
            raise ValueError("top-results must be between 1 and 20")
        if not 1 <= args.select_departing_index <= 20:
            raise ValueError("select-departing-index must be between 1 and 20")
        spec, warnings = make_spec(args)
        if args.dry_run:
            attempts = [
                Attempt(
                    depart.isoformat(),
                    return_date.isoformat() if return_date else None,
                    spec.url(depart, return_date),
                    "not-run",
                    "low",
                    result_stage=args.result_stage,
                    warnings=["Dry run: page and filters were not verified."],
                )
                for depart, return_date in spec.date_pairs()[: args.max_searches]
            ]
        else:
            attempts = run_browser(spec, args)
        payload = result_payload(spec, warnings, attempts, args.dry_run, args)
    except (ValueError, RuntimeError) as exc:
        parser.error(str(exc))
        return 2

    rendered = json.dumps(payload, indent=2, ensure_ascii=False)
    print(rendered)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
