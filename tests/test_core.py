import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import database
import file_extractors
import main
import ollama_client
import schemas
import validation


class TestMenuNinjaFixes(unittest.TestCase):
    def test_tax_type_validation_uses_correct_key(self):
        lists = validation.load_validation_lists(main.DEFAULT_TEMPLATE)
        item = {
            "categoryName": "Starters",
            "productName": "Paneer Tikka",
            "masterStatus": "Active",
            "menuStatus": "Active",
            "stockStatus": "Active",
            "dietaryTag": "Veg",
            "taxCategory": "Services",
            "taxType": "GST",
            "taxValue": 5,
            "variations": [{"name": "", "sellingPrice": 220, "listingPrice": 220}],
        }
        errors = validation.validate_item(item, lists, {})
        self.assertFalse(any(e["field"] == "taxType" for e in errors))

    def test_unicode_grounding_keeps_non_latin_items(self):
        extraction = schemas.MenuExtraction(
            currency="SAR",
            items=[
                schemas.MenuItem(
                    category="Appetizers",
                    product_name="حمص",
                    description="Hummus",
                    source_text="حمص 15",
                    variations=[schemas.Variation(name="", price=15.0, listing_price=15.0)],
                )
            ],
        )
        grounded = file_extractors._ground_text_extraction(extraction, "المقبلات\nحمص 15\nمتبل 18")
        self.assertEqual(len(grounded.items), 1)
        self.assertEqual(grounded.items[0].product_name, "حمص")

    def test_gemini_default_model_is_valid(self):
        self.assertEqual(ollama_client.GEMINI_MODEL, "gemini-2.5-flash")

    def test_custom_gemini_model_is_used_first(self):
        called_urls = []

        def fake_post(url, json=None, headers=None, timeout=60):
            called_urls.append(url)
            resp = MagicMock()
            resp.status_code = 200
            resp.raise_for_status = MagicMock()
            resp.json.return_value = {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": '{"currency":"INR","document_notes":[],"items":[{"category":"Starters","product_name":"Soup","description":"","dietary_tag":"veg","confidence":0.95,"source_text":"Soup 90","variations":[{"name":"","price":90,"listing_price":90}]}]}'
                                }
                            ]
                        }
                    }
                ]
            }
            return resp

        with patch.object(ollama_client.requests, "post", side_effect=fake_post):
            ext = ollama_client.extract_from_text_with_gemini(
                "Soup 90",
                api_key="test-key",
                model="gemini-2.5-pro",
            )
        self.assertEqual(len(ext.items), 1)
        self.assertTrue(called_urls[0].startswith("https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-pro:generateContent"))

    def test_list_gemini_models_includes_hydrogen_and_merges_live_api(self):
        # Catalog without API key includes Gemini 4 Hydrogen, Neon, Carbon, etc.
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=False):
            old_key = ollama_client.GEMINI_API_KEY
            ollama_client.GEMINI_API_KEY = None
            try:
                catalog = ollama_client.list_gemini_models(api_key="")
            finally:
                ollama_client.GEMINI_API_KEY = old_key
        ids = [m["id"] for m in catalog["models"]]
        self.assertIn("gemini-4-hydrogen", ids)
        self.assertIn("gemini-4-neon", ids)
        self.assertIn("gemini-4-carbon", ids)

        # Live API merge includes generateContent models and skips non-generateContent models
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.return_value = {
            "models": [
                {
                    "name": "models/gemini-4-hydrogen",
                    "displayName": "Gemini 4 Hydrogen",
                    "supportedGenerationMethods": ["generateContent"],
                },
                {
                    "name": "models/gemini-experimental-99",
                    "displayName": "Gemini Experimental 99",
                    "supportedGenerationMethods": ["generateContent", "streamGenerateContent"],
                },
                {
                    "name": "models/gemini-embedding-001",
                    "displayName": "Embedding Only",
                    "supportedGenerationMethods": ["embedContent"],
                },
            ]
        }
        with patch.object(ollama_client.requests, "get", return_value=mock_resp):
            merged = ollama_client.list_gemini_models(api_key="live-key")
        self.assertEqual(merged["source"], "api+catalog")
        merged_ids = [m["id"] for m in merged["models"]]
        self.assertIn("gemini-experimental-99", merged_ids)
        self.assertIn("gemini-4-hydrogen", merged_ids)
        self.assertNotIn("gemini-embedding-001", merged_ids)

    def test_webhook_validation_blocks_localhost_and_private_ips(self):
        self.assertEqual(
            main._validate_webhook_url("https://example.com/webhook"),
            "https://example.com/webhook",
        )
        for bad_url in [
            "ftp://example.com/hook",
            "http://localhost:8000/hook",
            "http://127.0.0.1:8000/hook",
            "http://169.254.169.254/latest/meta-data",
            "http://10.0.0.1/hook",
        ]:
            with self.assertRaises(ValueError):
                main._validate_webhook_url(bad_url)

    def test_draft_add_and_delete_item_persistence(self):
        orig_db = database.DB_FILE
        orig_url = database.DATABASE_URL
        tmp_dir = Path(tempfile.mkdtemp(prefix="mn_test_db_"))
        try:
            database.DB_FILE = tmp_dir / "test.db"
            database.DATABASE_URL = None
            database.init_db()

            # Seeded POS keys should not be static defaults
            companies = database.get_all_pos_companies()
            keys = {c["company_name"]: c["api_key"] for c in companies}
            self.assertNotEqual(keys["Petpooja"], "petpooja-secret-key-999")
            self.assertTrue(keys["Petpooja"].startswith("pos-"))

            draft_id = database.create_draft("Test Cafe", {}, [], created_by="local@admin")
            database.add_draft_item(
                draft_id,
                {
                    "id": "orig1",
                    "categoryName": "Drinks",
                    "productName": "Cold Coffee",
                    "variations": [{"name": "", "sellingPrice": 120, "listingPrice": 120}],
                },
            )

            # Simulate UI deleting orig1 and adding temp_new1
            updated = main.update_draft(
                draft_id,
                {
                    "businessName": "Test Cafe",
                    "items": [
                        {
                            "id": "temp_new1",
                            "categoryName": "Drinks",
                            "productName": "Iced Tea",
                            "variations": [{"name": "", "sellingPrice": 90, "listingPrice": 90}],
                        }
                    ],
                },
                user={"email": "local@admin", "role": "super_admin"},
            )
            names = [it["productName"] for it in updated["items"]]
            self.assertEqual(names, ["Iced Tea"])
            self.assertFalse(updated["items"][0]["id"].startswith("temp_"))

            # Approving without a posCompanyId must not fail with UnboundLocalError on execute_query
            updated["items"][0]["approved"] = True
            main.update_draft(
                draft_id,
                {"businessName": "Test Cafe", "items": updated["items"]},
                user={"email": "local@admin", "role": "super_admin"},
            )
            exported = main.approve_and_export_menu(
                draft_id,
                {"approvedAgreement": True},
                user={"email": "local@admin", "role": "super_admin"},
            )
            self.assertEqual(exported["status"], "success")
            self.assertTrue(exported["downloadOutputUrl"].startswith("data:"))
        finally:
            database.DB_FILE = orig_db
            database.DATABASE_URL = orig_url
            for p in tmp_dir.glob("*"):
                p.unlink(missing_ok=True)
            tmp_dir.rmdir()


if __name__ == "__main__":
    unittest.main()
