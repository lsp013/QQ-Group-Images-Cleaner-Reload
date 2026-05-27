import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from lib.QQCleanerApp import (
    format_month_list,
    get_windows_accent_color,
    windows_abgr_to_rgb_hex,
)
from lib.i18n import I18N_STRINGS

from lib.core import (
    DELETE_MODE_PERMANENT,
    DELETE_MODE_TRASH,
    ScanCanceled,
    TIME_POLICY_EARLIEST,
    TIME_POLICY_MODIFIED,
    FileRecord,
    aggregate_records,
    delete_files,
    discover_qq_accounts,
    format_size,
    is_path_inside_root,
    records_for_cutoff,
    records_for_month_keys,
    records_for_range,
    scan_files,
)


class CoreServiceTests(unittest.TestCase):
    def test_i18n_language_keys_match(self):
        self.assertEqual(set(I18N_STRINGS["zh"]), set(I18N_STRINGS["en"]))

    def test_format_month_list_shows_all_months_within_limit(self):
        month_keys = [(2024, 1), (2024, 2), (2024, 12)]

        text = format_month_list(month_keys, "and {count} more")

        self.assertEqual(text, "2024-01, 2024-02, 2024-12")

    def test_format_month_list_appends_remaining_count_after_limit(self):
        month_keys = [(2024 + index // 12, index % 12 + 1) for index in range(25)]

        text = format_month_list(month_keys, "and {count} more")

        self.assertTrue(text.startswith("2024-01, 2024-02"))
        self.assertIn("2025-12", text)
        self.assertTrue(text.endswith("and 1 more"))
        self.assertNotIn("2026-01", text)

    def test_scan_files_recurses_and_counts_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            nested = root / "aa" / "bb"
            nested.mkdir(parents=True)
            first = root / "root.dat"
            second = nested / "nested.dat"
            first.write_bytes(b"abc")
            second.write_bytes(b"12345")

            records = scan_files(str(root))

        self.assertEqual(len(records), 2)
        self.assertEqual(sum(record.size for record in records), 8)

    def test_discover_qq_accounts_filters_valid_group2_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            documents = Path(tmp)
            valid = documents / "Tencent Files" / "123" / "Image" / "Group2"
            valid.mkdir(parents=True)
            (documents / "Tencent Files" / "456" / "Image").mkdir(parents=True)
            (documents / "Tencent Files" / "not-a-qq" / "Image" / "Group2").mkdir(
                parents=True
            )

            with patch("lib.core.get_documents_path", return_value=str(documents)):
                self.assertEqual(discover_qq_accounts(), ["123"])

    def test_discover_qq_accounts_returns_empty_when_tencent_files_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("lib.core.get_documents_path", return_value=tmp):
                self.assertEqual(discover_qq_accounts(), [])

    def test_aggregate_uses_selected_time_policy(self):
        record = FileRecord(
            path="image.jpg",
            size=100,
            created_time=1704067200,  # 2024-01-01
            modified_time=1719792000,  # 2024-07-01
            accessed_time=1719792000,
        )

        earliest_group = aggregate_records([record], TIME_POLICY_EARLIEST)[0]
        modified_group = aggregate_records([record], TIME_POLICY_MODIFIED)[0]

        self.assertEqual((earliest_group.year, earliest_group.month), (2024, 1))
        self.assertEqual((modified_group.year, modified_group.month), (2024, 7))

    def test_records_for_cutoff_uses_month_groups(self):
        records = [
            FileRecord("a.jpg", 1, 1704067200, 1704067200, 1704067200),
            FileRecord("b.jpg", 1, 1711929600, 1711929600, 1711929600),
        ]
        groups = aggregate_records(records, TIME_POLICY_MODIFIED)

        selected = records_for_cutoff(groups, 2024, 1)

        self.assertEqual([record.path for record in selected], ["a.jpg"])

    def test_records_for_range_same_year_and_cross_year(self):
        records = [
            FileRecord("a.jpg", 1, 1704067200, 1704067200, 1704067200),
            FileRecord("b.jpg", 1, 1717200000, 1717200000, 1717200000),
            FileRecord("c.jpg", 1, 1735689600, 1735689600, 1735689600),
        ]
        groups = aggregate_records(records, TIME_POLICY_MODIFIED)

        same_year = records_for_range(groups, 2024, 1, 2024, 6)
        cross_year = records_for_range(groups, 2024, 6, 2025, 1)

        self.assertEqual([record.path for record in same_year], ["b.jpg", "a.jpg"])
        self.assertEqual([record.path for record in cross_year], ["c.jpg", "b.jpg"])

    def test_records_for_month_keys_merges_discrete_months(self):
        records = [
            FileRecord("a.jpg", 1, 1704067200, 1704067200, 1704067200),
            FileRecord("b.jpg", 1, 1717200000, 1717200000, 1717200000),
            FileRecord("c.jpg", 1, 1735689600, 1735689600, 1735689600),
        ]
        groups = aggregate_records(records, TIME_POLICY_MODIFIED)

        selected = records_for_month_keys(groups, {(2024, 1), (2025, 1)})

        self.assertEqual([record.path for record in selected], ["c.jpg", "a.jpg"])

    def test_scan_files_can_be_canceled(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for index in range(3):
                folder = root / str(index)
                folder.mkdir()
                (folder / "file.dat").write_text("x", encoding="utf-8")

            should_cancel = {"value": False}

            def progress_callback(current, total):
                should_cancel["value"] = True

            with self.assertRaises(ScanCanceled):
                scan_files(
                    str(root),
                    progress_callback=progress_callback,
                    cancel_token=lambda: should_cancel["value"],
                )

    def test_delete_files_permanent(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "delete.me"
            target.write_text("x", encoding="utf-8")

            result = delete_files([str(target)], DELETE_MODE_PERMANENT)

            self.assertEqual(result.deleted_count, 1)
            self.assertFalse(target.exists())

    def test_delete_files_with_root_allows_inside_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "delete.me"
            target.write_text("x", encoding="utf-8")

            result = delete_files(
                [str(target)],
                DELETE_MODE_PERMANENT,
                root_path=str(root),
            )

            self.assertEqual(result.deleted_count, 1)
            self.assertEqual(result.error_count, 0)
            self.assertFalse(target.exists())

    def test_delete_files_with_root_blocks_outside_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "root"
            root.mkdir()
            outside = base / "outside.me"
            outside.write_text("x", encoding="utf-8")

            result = delete_files(
                [str(outside)],
                DELETE_MODE_PERMANENT,
                root_path=str(root),
                safety_error_message="blocked",
            )

            self.assertEqual(result.deleted_count, 0)
            self.assertEqual(result.error_count, 1)
            self.assertEqual(result.errors[0], (str(outside), "blocked"))
            self.assertTrue(outside.exists())

    def test_delete_files_with_root_blocks_root_itself(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            result = delete_files(
                [str(root)],
                DELETE_MODE_PERMANENT,
                root_path=str(root),
            )

            self.assertEqual(result.deleted_count, 0)
            self.assertEqual(result.error_count, 1)
            self.assertTrue(root.exists())

    def test_delete_files_with_root_normalizes_dotdot_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "root"
            nested = root / "nested"
            nested.mkdir(parents=True)
            inside = root / "safe.me"
            outside = base / "outside.me"
            inside.write_text("x", encoding="utf-8")
            outside.write_text("x", encoding="utf-8")

            inside_with_dotdot = nested / ".." / "safe.me"
            outside_with_dotdot = root / ".." / "outside.me"

            self.assertTrue(is_path_inside_root(str(inside_with_dotdot), str(root)))
            self.assertFalse(is_path_inside_root(str(outside_with_dotdot), str(root)))

            result = delete_files(
                [str(inside_with_dotdot), str(outside_with_dotdot)],
                DELETE_MODE_PERMANENT,
                root_path=str(root),
            )

            self.assertEqual(result.deleted_count, 1)
            self.assertEqual(result.error_count, 1)
            self.assertFalse(inside.exists())
            self.assertTrue(outside.exists())

    def test_delete_files_trash_uses_send2trash(self):
        calls = []
        fake_module = types.SimpleNamespace(send2trash=lambda path: calls.append(path))

        with patch.dict("sys.modules", {"send2trash": fake_module}):
            result = delete_files(["a.jpg"], DELETE_MODE_TRASH)

        self.assertEqual(result.deleted_count, 1)
        self.assertEqual(calls, ["a.jpg"])

    def test_delete_files_trash_blocks_outside_file_before_send2trash(self):
        calls = []
        fake_module = types.SimpleNamespace(send2trash=lambda path: calls.append(path))

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "root"
            root.mkdir()
            outside = base / "outside.jpg"
            outside.write_text("x", encoding="utf-8")

            with patch.dict("sys.modules", {"send2trash": fake_module}):
                result = delete_files(
                    [str(outside)],
                    DELETE_MODE_TRASH,
                    root_path=str(root),
                )

        self.assertEqual(result.deleted_count, 0)
        self.assertEqual(result.error_count, 1)
        self.assertEqual(calls, [])

    def test_format_size(self):
        self.assertEqual(format_size(1024 * 1024), "1.00 MB")

    def test_windows_abgr_to_rgb_hex(self):
        self.assertEqual(windows_abgr_to_rgb_hex(0xFFD47800), "#0078D4")

    def test_windows_accent_color_fallback_off_windows(self):
        with patch("lib.QQCleanerApp.sys.platform", "linux"):
            self.assertEqual(get_windows_accent_color(), "#0078D4")


if __name__ == "__main__":
    unittest.main()
