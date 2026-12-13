import unittest

from app.request_board.parser import (
    diff_masterpoll_snapshots,
    parse_masterpoll_entries,
)


class MasterPollParserTests(unittest.TestCase):
    def test_splits_entries_on_fixed_person_marker(self):
        parsed = parse_masterpoll_entries(
            "👤 Need wording\nfor profile 👤 Need username\n👤   "
        )
        self.assertEqual(parsed, ["Need wording\nfor profile", "Need username"])

    def test_empty_bubble_returns_no_entries(self):
        self.assertEqual(parse_masterpoll_entries("  "), [])

    def test_detects_new_entries_at_top(self):
        result = diff_masterpoll_snapshots(
            ["request A", "request B", "request C"],
            ["request X", "request Y", "request A", "request B"],
        )
        self.assertEqual(result.new_entries, ("request X", "request Y"))
        self.assertEqual(result.overlap_count, 2)
        self.assertTrue(result.continuous)

    def test_unchanged_snapshot_has_no_new_entries(self):
        entries = ["request A", "request B"]
        result = diff_masterpoll_snapshots(entries, entries)
        self.assertEqual(result.new_entries, ())
        self.assertEqual(result.overlap_count, 2)
        self.assertTrue(result.continuous)

    def test_no_overlap_is_marked_as_possible_gap(self):
        result = diff_masterpoll_snapshots(
            ["old A", "old B"], ["new X", "new Y"]
        )
        self.assertEqual(result.new_entries, ("new X", "new Y"))
        self.assertFalse(result.continuous)

    def test_whitespace_differences_do_not_break_overlap(self):
        result = diff_masterpoll_snapshots(
            ["request   A", "request B"],
            ["request X", "request A", "request B"],
        )
        self.assertEqual(result.new_entries, ("request X",))
        self.assertTrue(result.continuous)


if __name__ == "__main__":
    unittest.main()
