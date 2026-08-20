import unittest

import gui


class StepTwoButtonTests(unittest.TestCase):
    def test_step_two_button_is_visible_before_step_one_runs(self):
        components = gui.demo.get_config_file()["components"]
        step_two_buttons = [
            component
            for component in components
            if component.get("type") == "button"
            and str(component.get("props", {}).get("value", "")).startswith("▶ Bước 2:")
        ]

        self.assertEqual(len(step_two_buttons), 1)
        self.assertTrue(step_two_buttons[0]["props"]["visible"])

    def test_step_two_sends_the_video_link_to_the_resume_handler(self):
        config = gui.demo.get_config_file()
        components = {component["id"]: component for component in config["components"]}
        resume_handler = next(
            dependency
            for dependency in config["dependencies"]
            if dependency.get("api_name") == "_run_resume"
        )
        first_three_labels = [
            components[component_id].get("props", {}).get("label")
            for component_id in resume_handler["inputs"][:3]
        ]

        self.assertEqual(
            first_three_labels,
            [
                "Link video / file / link kênh (DÁN NHIỀU LINK — mỗi dòng 1 link)",
                "Tên file kết quả",
                "✏️ Bản dịch tiếng Việt — SỬA TRỰC TIẾP rồi bấm Bước 2",
            ],
        )


if __name__ == "__main__":
    unittest.main()
