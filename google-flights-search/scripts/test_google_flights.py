#!/usr/bin/env python3

import argparse
import importlib.util
import sys
import unittest
from datetime import date
from pathlib import Path


MODULE_PATH = Path(__file__).with_name("google_flights.py")
SPEC = importlib.util.spec_from_file_location("google_flights", MODULE_PATH)
assert SPEC and SPEC.loader
gf = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = gf
SPEC.loader.exec_module(gf)


class GoogleFlightsTests(unittest.TestCase):
    def make_args(self, **overrides):
        values = dict(
            origin=["SIN"],
            destination=["TPE"],
            depart=date(2026, 11, 25),
            return_date=date(2026, 12, 2),
            flex_days=1,
            adults=2,
            child_age=[4, 1],
            infants_in_seat=0,
            infants_on_lap=0,
            cabin="economy",
            currency="sgd",
            locale="en",
            airline=["STARLUX", "China Airlines"],
            exclude_airline=[],
            stops="nonstop",
            exclude_budget=True,
            bags=1,
            max_duration=8,
            result_stage="departing",
            select_departing_index=1,
            top_results=5,
            sort_by="google",
            include_details=True,
        )
        values.update(overrides)
        return argparse.Namespace(**values)

    def test_family_normalization_and_warning(self):
        spec, warnings = gf.make_spec(self.make_args())
        self.assertEqual(spec.travelers.adults, 2)
        self.assertEqual(spec.travelers.children, (4,))
        self.assertEqual(spec.travelers.infants_in_seat, 1)
        self.assertEqual(spec.travelers.ticketed_count, 4)
        self.assertEqual(spec.travelers.passenger_count, 4)
        self.assertTrue(any("infant-in-seat" in warning for warning in warnings))
        self.assertTrue(any("Budget-carrier exclusion" in warning for warning in warnings))

    def test_flexible_date_grid_has_nine_pairs(self):
        spec, _ = gf.make_spec(self.make_args())
        self.assertEqual(len(spec.date_pairs()), 9)

    def test_query_and_url_are_auditable(self):
        spec, _ = gf.make_spec(self.make_args())
        query = spec.query(spec.depart, spec.return_date)
        self.assertIn("Flights to TPE from SIN", query)
        self.assertNotIn("passengers", query)
        self.assertIn("economy", query)
        self.assertIn("nonstop", query)
        self.assertIn("curr=SGD", spec.url(spec.depart, spec.return_date))

    def test_extracts_price_bearing_itinerary_card(self):
        cards = gf.extract_cards(
            [
                "STARLUX 10:20 AM – 3:05 PM Nonstop 4 hr 45 min SGD 1,234 round trip",
                "Navigation SGD 999",
            ],
            ("STARLUX",),
        )
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["price_text"], ["SGD 1,234"])
        self.assertEqual(cards[0]["price_number"], 1234.0)
        self.assertEqual(cards[0]["airline_preference_match"], "matched")

    def test_cards_sort_by_observed_price(self):
        cards = gf.extract_cards(
            [
                "Air A 10:20 AM – 3:05 PM Nonstop 4 hr 45 min SGD 1,234 round trip",
                "Air B 11:20 AM – 4:05 PM Nonstop 4 hr 45 min SGD 999 round trip",
            ]
        )
        self.assertEqual([card["price_number"] for card in cards], [999.0, 1234.0])

    def test_google_rank_is_preserved_when_requested(self):
        cards = gf.extract_cards(
            [
                "Air A 10:20 AM – 3:05 PM Nonstop 4 hr 45 min SGD 1,234 round trip",
                "Air B 11:20 AM – 4:05 PM Nonstop 4 hr 45 min SGD 999 round trip",
            ],
            limit=1,
            sort_by="google",
        )
        self.assertEqual(cards[0]["price_number"], 1234.0)
        self.assertEqual(cards[0]["google_rank"], 1)

    def test_extracts_expanded_aircraft_cabin_and_legroom(self):
        cards = gf.extract_cards(
            [
                "2:45 PM – 7:25 PM STARLUX Airlines 4 hr 40 min SIN–TPE Nonstop "
                "Boeing 787-9 Economy 31 in average legroom SGD 1,392 round trip"
            ],
            sort_by="google",
        )
        self.assertEqual(cards[0]["displayed_airlines"], ["STARLUX Airlines"])
        self.assertEqual(cards[0]["aircraft"], "Boeing 787-9")
        self.assertEqual(cards[0]["cabin"], "Economy")
        self.assertEqual(cards[0]["average_legroom"], "31 in average legroom")
        self.assertTrue(cards[0]["details_observed"])

    def test_splits_concatenated_mixed_airlines(self):
        card = gf.structured_card(
            "11:40 AM – 4:20 PM Singapore AirlinesEVA Air 4 hr 40 min "
            "SIN–TPE Nonstop SGD 1,869 round trip"
        )
        self.assertEqual(card["displayed_airlines"], ["Singapore Airlines", "EVA Air"])

    def test_extracts_google_expanded_detail_wording(self):
        card = gf.structured_card(
            "5:35 PM – 10:20 PM Singapore Airlines 4 hr 45 min TPE–SIN Nonstop "
            "Economy Boeing 787 SQ 879 Above average legroom (32 in) Free Wi-Fi "
            "In-seat power & USB outlets On-demand video SGD 2,004 round trip"
        )
        self.assertEqual(card["aircraft"], "Boeing 787")
        self.assertEqual(card["average_legroom"], "Above average legroom (32 in)")
        self.assertEqual(
            card["amenities"],
            ["Wi-Fi", "in-seat power", "USB power", "on-demand video"],
        )

    def test_stop_filter_variants(self):
        self.assertTrue(gf.matches_stops_filter("Nonstop", "nonstop"))
        self.assertFalse(gf.matches_stops_filter("1 stop", "nonstop"))
        self.assertTrue(gf.matches_stops_filter("1 stop", "one-or-fewer"))
        self.assertTrue(gf.matches_stops_filter("2 stops", "two-or-fewer"))
        self.assertFalse(gf.matches_stops_filter("3 stops", "two-or-fewer"))
        self.assertFalse(gf.matches_stops_filter("Stops unknown", "one-or-fewer"))

    def test_extract_cards_enforces_stop_limit(self):
        cards = gf.extract_cards(
            [
                "Air A 10:20 AM – 3:05 PM Nonstop 4 hr 45 min SGD 1,234 round trip",
                "Air B 11:20 AM – 8:05 PM 2 stops 8 hr 45 min SGD 999 round trip",
            ],
            sort_by="google",
            stops_filter="one-or-fewer",
        )
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["stops"], "Nonstop")

    def test_rejects_invalid_return(self):
        with self.assertRaisesRegex(ValueError, "return date"):
            gf.make_spec(self.make_args(return_date=date(2026, 11, 25)))

    def test_lap_infants_cannot_exceed_adults(self):
        with self.assertRaisesRegex(ValueError, "cannot exceed adults"):
            gf.make_spec(self.make_args(adults=1, child_age=[], infants_on_lap=2))

    def test_lap_infant_counts_as_passenger_not_ticketed_seat(self):
        spec, _ = gf.make_spec(
            self.make_args(
                child_age=[4],
                infants_on_lap=1,
                infants_in_seat=0,
            )
        )
        self.assertEqual(spec.travelers.ticketed_count, 3)
        self.assertEqual(spec.travelers.passenger_count, 4)
        self.assertNotIn("passengers", spec.query(spec.depart, spec.return_date))

    def test_reads_google_passenger_counter_text(self):
        class Counter:
            def inner_text(self, timeout):
                self.assert_timeout = timeout
                return "Remove infant on lap\n1\n1\nAdd infant on lap"

        counter = Counter()
        self.assertEqual(gf.passenger_counter_value(counter), 1)
        self.assertEqual(counter.assert_timeout, 2000)

    def test_google_oops_is_transient_error_not_no_results(self):
        status, confidence, warnings = gf.classify_page(
            "Search results No results returned. Oops, something went wrong. Reload",
            [],
        )
        self.assertEqual(status, "transient-error")
        self.assertEqual(confidence, "low")
        self.assertTrue(any("interactive Chrome fallback" in warning for warning in warnings))

    def test_plain_no_results_without_reload_is_not_transient(self):
        status, _, _ = gf.classify_page("No results returned.", [])
        self.assertEqual(status, "no-results")

    def test_verified_travelers_do_not_require_manual_handoff(self):
        args = self.make_args(
            child_age=[4],
            infants_on_lap=1,
            infants_in_seat=0,
            airline=[],
            exclude_budget=False,
            bags=None,
            max_duration=None,
            stops="any",
        )
        spec, warnings = gf.make_spec(args)
        attempt = gf.Attempt(
            spec.depart.isoformat(),
            spec.return_date.isoformat(),
            spec.url(spec.depart, spec.return_date),
            "ok",
            "high",
            travelers_verified=True,
        )
        payload = gf.result_payload(spec, warnings, [attempt], False, args)
        self.assertNotIn("exact passenger categories", payload["unverified_filters"])
        self.assertFalse(payload["manual_handoff"]["required"])


if __name__ == "__main__":
    unittest.main()
