"""SAGE_DEVICES: the placeholder in .env.example is public, so it is never a live token."""

import unittest

from sage.adapters.http import parse_devices


class Devices(unittest.TestCase):
    def test_a_placeholder_token_stops_the_kernel_and_the_error_names_the_device(self):
        with self.assertRaises(ValueError) as stop:
            parse_devices(f"mac={'m' * 40},reachy=replace-with-a-32-plus-character-token")
        self.assertIn("reachy", str(stop.exception))
        self.assertNotIn("m" * 40, str(stop.exception))  # no token in a log

    def test_real_tokens_are_read_as_before(self):
        self.assertEqual(parse_devices(f"mac={'m' * 40},reachy={'r' * 40}"), {"m" * 40: "mac", "r" * 40: "reachy"})


if __name__ == "__main__":
    unittest.main()
