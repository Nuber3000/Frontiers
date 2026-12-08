import struct
import unittest

from fastapi.testclient import TestClient

from frontiers.app import create_app


class IPhoneWebAppTests(unittest.TestCase):
    def test_every_public_entry_includes_standalone_settings(self):
        app = create_app()
        with TestClient(app) as client:
            for path in ("/ru/", "/en/", "/ru/rules", "/en/about", "/en/guide"):
                html = client.get(path).text
                self.assertEqual(html.count('rel="manifest"'), 1, path)
                self.assertEqual(
                    html.count('name="apple-mobile-web-app-capable" content="yes"'),
                    1,
                    path,
                )
                self.assertIn('rel="apple-touch-icon"', html)
        app.state.accounts.db.close()

    def test_packaged_manifest_and_icon_can_be_served(self):
        app = create_app()
        with TestClient(app) as client:
            response = client.get("/static/app.webmanifest")
            self.assertEqual(response.status_code, 200)
            self.assertIn("application/manifest+json", response.headers["content-type"])
            manifest = response.json()
            self.assertEqual(manifest["display"], "standalone")
            self.assertEqual(manifest["scope"], "/")
            icon = client.get(manifest["icons"][0]["src"])
            self.assertEqual(icon.headers["content-type"], "image/png")
            self.assertEqual(struct.unpack(">II", icon.content[16:24]), (1024, 1024))
        app.state.accounts.db.close()


if __name__ == "__main__":
    unittest.main()
