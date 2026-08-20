import tempfile
import unittest
from pathlib import Path

import digital_products


class DigitalProductTests(unittest.TestCase):
    def content(self):
        return {
            "title": "Практическое руководство",
            "subtitle": "Проверяемый рабочий процесс",
            "audience": "операторы",
            "promise": "настроить процесс",
            "description": "Практическое описание.",
            "tags": ["guide", "workflow"],
            "chapters": [{
                "title": f"Глава {index}",
                "body": " ".join(["практический"] * 250),
                "checklist": ["Проверить настройку", "Записать результат"],
            } for index in range(5)],
            "limitations": ["Результат зависит от оборудования"],
        }

    def candidate(self):
        return {
            "id": 1,
            "evidence": [
                {"title": "Source 1", "url": "https://example.com/1", "source": "github"},
                {"title": "Source 2", "url": "https://example.com/2", "source": "appstore"},
            ],
        }

    def test_quality_gate_accepts_substantial_sourced_guide(self):
        self.assertEqual([], digital_products.validate(self.content(), self.candidate()["evidence"]))

    def test_quality_gate_rejects_thin_content(self):
        content = self.content()
        content["chapters"] = content["chapters"][:1]
        self.assertTrue(digital_products.validate(content, []))

    def test_normalizes_mixed_teleprompter_spelling(self):
        content = digital_products._normalize_content({"title": "Гайд для телепrompter"})
        self.assertEqual("Гайд для телепромптер", content["title"])

    def test_quality_gate_rejects_other_mixed_alphabets(self):
        content = self.content()
        content["title"] = "Ошибочный продуктX"
        self.assertTrue(any("mixed alphabets" in error for error in digital_products.validate(content, self.candidate()["evidence"])))

    def test_package_contains_pdf_listing_and_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = digital_products.write_package(
                self.candidate(), self.content(), Path(tmp), price_cents=900, currency="USD"
            )
            package = Path(manifest["package"])
            self.assertTrue(Path(manifest["pdf"]).read_bytes().startswith(b"%PDF"))
            self.assertTrue((package / "listing.json").is_file())
            self.assertTrue((package / "PUBLISHING.md").is_file())


if __name__ == "__main__":
    unittest.main()
