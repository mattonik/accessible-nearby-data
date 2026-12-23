"""python3 -m unittest discover scripts"""
import unittest

from build_snapshots import to_spot


def spot(category, **tags):
    return to_spot(category, {"id": 1, "lat": 48.1, "lon": 17.1, "tags": tags})


class AccessTests(unittest.TestCase):
    def test_private_places_are_dropped(self):
        for access in ("private", "no", "residents"):
            self.assertIsNone(spot("disabledParking", parking_space="disabled", access=access))
            self.assertIsNone(spot("playground", leisure="playground", access=access))
            self.assertIsNone(spot("toilet", amenity="toilets", access=access, disabled="yes"))

    def test_explicit_permission_for_disabled_people_wins(self):
        self.assertIsNotNone(spot("disabledParking", parking_space="disabled", access="no", disabled="designated"))
        self.assertIsNotNone(spot("disabledParking", parking_space="disabled", access="private", **{"access:disabled": "yes"}))

    def test_customers_only_is_marked(self):
        self.assertEqual(spot("toilet", amenity="toilets", access="customers")["access"], "customers")

    def test_public_places_have_no_access_field(self):
        for tags in ({}, {"access": "yes"}, {"access": "permissive"}, {"access": "permit"}):
            self.assertNotIn("access", spot("disabledParking", parking_space="disabled", **tags))


if __name__ == "__main__":
    unittest.main()
