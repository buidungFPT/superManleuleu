import unittest
from unittest.mock import patch

import remake


class SuppliedTranslationTests(unittest.TestCase):
    def _prepare_function(self):
        prepare = getattr(remake, "_prepare_segment_translations", None)
        self.assertTrue(
            callable(prepare),
            "The timing preparation path must accept an existing translation",
        )
        return prepare

    def test_existing_translation_skips_machine_translation(self):
        prepare = self._prepare_function()
        segments = [
            {"start": 0.0, "end": 1.0, "text": "你好"},
            {"start": 1.0, "end": 2.0, "text": "再见"},
        ]
        supplied = "[1] Xin chào\n[2] Tạm biệt"

        with (
            patch.object(
                remake,
                "translate_segments",
                side_effect=AssertionError("Google translation must not run"),
            ),
            patch.object(
                remake,
                "translate_segments_ai",
                side_effect=AssertionError("AI translation must not run"),
            ),
        ):
            result = prepare(segments, remake.Options(), supplied)

        self.assertEqual([segment["vi"] for segment in result], ["Xin chào", "Tạm biệt"])

    def test_existing_translation_requires_all_detected_line_numbers(self):
        prepare = self._prepare_function()
        segments = [
            {"start": 0.0, "end": 1.0, "text": "你好"},
            {"start": 1.0, "end": 2.0, "text": "再见"},
        ]

        with self.assertRaisesRegex(RuntimeError, r"\[2\]"):
            prepare(segments, remake.Options(), "[1] Xin chào")


if __name__ == "__main__":
    unittest.main()
