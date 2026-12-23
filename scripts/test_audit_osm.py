"""python3 -m unittest discover scripts"""
import unittest
from datetime import date
from unittest import mock

import audit_osm
from audit_osm import compare, distance, flag, read_layer, rows

M = 1 / 111320  # one metre of latitude in degrees


def square(north_m, size_m=4, lat=48.0, lon=17.0):
    s, d = lat + north_m * M, size_m * M
    return [(s, lon), (s + d, lon), (s + d, lon + d), (s, lon + d), (s, lon)]


def place(shape, i=1, edited=date(2026, 1, 1), **tags):
    return {"kind": "way", "id": i, "shape": shape, "tags": tags or {"parking_space": "disabled"}, "edited": edited}


def flags(*places, today=date(2026, 6, 1)):
    flag(list(places), today, 0, 1)
    return [p["flags"] for p in places]


class DistanceTests(unittest.TestCase):
    def test_gap_between_shapes(self):
        self.assertAlmostEqual(distance(square(0), square(10)), 6, places=2)
        self.assertAlmostEqual(distance([(48.0, 17.0)], [(48.0 + 5 * M, 17.0)]), 5, places=2)

    def test_containing_and_crossing_shapes_touch(self):
        inner = [(48.0 + 20 * M, 17.0 + 20 * M)]
        self.assertEqual(distance(inner, square(0, 40)), 0)
        self.assertEqual(distance(square(0, 40), inner), 0)
        wide = [(48.0 + 10 * M, 17.0 - 50 * M), (48.0 + 12 * M, 17.0 - 50 * M), (48.0 + 12 * M, 17.0 + 90 * M), (48.0 + 10 * M, 17.0 + 90 * M), (48.0 + 10 * M, 17.0 - 50 * M)]
        self.assertEqual(distance(square(0, 40), wide), 0)  # a cross: no corner lies in the other shape


class CompareTests(unittest.TestCase):
    AREA = [("other", square(-500)), ("other", square(500))]

    def status(self, *features):
        p = place(square(0))
        compare([p], self.AREA + list(features))
        return p["city"]

    def test_status(self):
        self.assertEqual(self.status(), "unrecorded")
        self.assertEqual(self.status(("other", square(0))), "conflict")
        self.assertEqual(self.status(("assigned", square(0))), "assigned")
        self.assertEqual(self.status(("other", square(0)), ("assigned", square(0)), ("public", square(14))), "confirmed")

    def test_neighbouring_parking_is_no_contradiction(self):
        self.assertEqual(self.status(("other", square(9))), "unrecorded")

    def test_places_outside_the_city_are_left_alone(self):
        p = place(square(5000))
        missing, local = compare([p], self.AREA)
        self.assertNotIn("city", p)
        self.assertEqual((missing, local), ([], []))

    def test_missing_public_spaces(self):
        far = square(200)
        missing, _ = compare([place(square(0))], self.AREA + [("public", square(20)), ("public", far)])
        self.assertEqual(missing, [far])


class FlagTests(unittest.TestCase):
    def test_row_needs_enough_neighbours(self):
        line = lambda n: [place(square(i * 4), i) for i in range(n)]
        self.assertEqual([len(g) for g in rows(line(8))], [8])
        self.assertEqual(rows(line(7)), [])
        self.assertEqual(rows([place(square(i * 7), i) for i in range(8)]), [])

    def test_mostly_reserved_car_park(self):
        lot = lambda reserved, total: place(square(0), capacity=total, **{"capacity:disabled": reserved})
        self.assertEqual(flags(lot("5", "10"), lot("5", "11"), lot("4", "4"), lot("5", "yes")), [["reserved"], [], [], []])

    def test_old_edit_unless_checked_since(self):
        old = date(2020, 1, 1)
        self.assertEqual(flags(place(square(0), edited=old), place(square(0), edited=old, parking_space="disabled", check_date="2025-05-01"),
                               place(square(0), edited=old, check_date="2025-05")), [["stale"], [], ["stale"]])


class LayerTests(unittest.TestCase):
    LAYER = {"url": "https://example.test/0", "field": "T", "public": ["P"], "assigned": ["A"]}

    def read(self, count, *pages):
        feature = lambda v: {"attributes": {"T": v}, "geometry": {"x": 17.0, "y": 48.0}}
        answers = [{"count": count}] + [{"features": [feature(v) for v in page]} for page in pages]
        with mock.patch.object(audit_osm, "get_json", side_effect=answers) as get:
            return read_layer(self.LAYER), get

    def test_reads_all_pages_and_only_the_category(self):
        features, get = self.read(3, ["P", "A"], ["x"])
        self.assertEqual(features, [("public", [(48.0, 17.0)]), ("assigned", [(48.0, 17.0)]), ("other", [(48.0, 17.0)])])
        self.assertEqual({c.args[1].get("outFields", "T") for c in get.call_args_list}, {"T"})

    def test_partial_or_changed_layer_is_an_error(self):
        with self.assertRaises(RuntimeError):
            self.read(3, ["P", "A"], [])
        with self.assertRaises(RuntimeError):
            self.read(1, ["new code"])


if __name__ == "__main__":
    unittest.main()
