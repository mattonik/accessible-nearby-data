"""python3 -m unittest discover scripts"""
import unittest

from add_streets import assign_streets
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


class StreetTests(unittest.TestCase):
    def fill(self, *roads, **fields):
        s = {"latitude": 48.1, "longitude": 17.1, "street": None, **fields}
        assign_streets([s], roads)
        return s["street"]

    def test_nearest_street_wins(self):
        far, near = ("Far", [(48.1006, 17.09), (48.1006, 17.11)]), ("Near", [(48.0998, 17.09), (48.0998, 17.11)])
        self.assertEqual(self.fill(far, near), "Near")  # both pass by; their end points are over 700 m away
        self.assertEqual(self.fill(near, far), "Near")

    def test_distant_street_is_ignored(self):
        self.assertIsNone(self.fill(("Far", [(48.102, 17.09), (48.102, 17.11)])))
        self.assertIsNone(self.fill(("Ends early", [(48.1, 17.09), (48.1, 17.098)])))

    def test_mapped_address_is_kept(self):
        self.assertEqual(self.fill(("Near", [(48.1, 17.09), (48.1, 17.11)]), street="Mapped"), "Mapped")


if __name__ == "__main__":
    unittest.main()
