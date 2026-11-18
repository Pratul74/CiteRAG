from __future__ import annotations

import re
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import api.main as api_main


async def _no_op(*_args, **_kwargs):
    return None


class FrontendStaticTests(unittest.TestCase):
    def test_react_build_and_legacy_client_are_served(self):
        with patch.object(api_main, "resume_interrupted_ingestions", _no_op), patch.object(api_main, "close_db", _no_op):
            with TestClient(api_main.app) as client:
                root = client.get("/app/")
                self.assertEqual(root.status_code, 200)
                if (Path(__file__).parent.parent / "frontend" / "dist").exists():
                    self.assertIn('id="root"', root.text)
                    script = re.search(r'src="([^"]+\.js)"', root.text)
                    self.assertIsNotNone(script)
                    self.assertEqual(client.get(script.group(1)).status_code, 200)
                else:
                    self.assertIn("Document chat (legacy)", root.text)
                legacy = client.get("/app/legacy/")
                self.assertEqual(legacy.status_code, 200)
                self.assertIn("Document chat (legacy)", legacy.text)
                self.assertEqual(client.get("/app/styles.css").status_code, 200)
                self.assertEqual(client.get("/app/app.js").status_code, 200)


if __name__ == "__main__":
    unittest.main()
