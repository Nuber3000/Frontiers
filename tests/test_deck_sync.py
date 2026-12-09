import hashlib
import unittest

from fastapi.testclient import TestClient

from frontiers.accounts import deck_revision
from frontiers.app import create_app
from frontiers.catalog import STARTER_DECK

DECK = {
    "name": "Стража 🌍 O'Brien",
    "faction": "burgundy",
    "leader": "sun",
    "cards": list(STARTER_DECK),
}
PASSWORD = "a long offline test passphrase !"


class DeckSyncTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.client = TestClient(self.app)
        response = self.client.post(
            "/api/account/register",
            json={"username": "sync_user", "password": PASSWORD},
        )
        self.assertEqual(response.status_code, 201)
        self.uid = response.json()["user"]["id"]

    def tearDown(self):
        self.client.close()
        self.app.state.accounts.db.close()

    def op(self, kind="put", base=None, deck=None, key="a" * 32, nonce="b" * 32):
        result = {"nonce": nonce, "id": key, "type": kind, "base": base}
        if kind == "put":
            result["deck"] = deck or DECK
        return result

    def sync(self, ops, owner=None):
        return self.client.post(
            "/api/account/deck-sync",
            json={"owner": owner or self.uid, "operations": ops},
        )

    def test_creation_retry_is_idempotent_and_revision_matches_content(self):
        first = self.sync([self.op()])
        self.assertEqual(first.status_code, 200, first.text)
        saved = first.json()["results"][0]["deck"]
        self.assertEqual(saved["revision"], deck_revision(DECK))
        retry = self.sync([self.op()]).json()
        self.assertEqual(retry["results"][0]["deck"], saved)
        self.assertEqual(len(retry["decks"]), 1)

    def test_stale_update_and_stale_delete_do_not_overwrite_other_device(self):
        original = self.sync([self.op()]).json()["decks"][0]
        latest = {**DECK, "name": "Changed elsewhere"}
        changed = self.sync([self.op(base=original["revision"], deck=latest)]).json()[
            "decks"
        ][0]
        for operation in (
            self.op(
                base=original["revision"], deck={**DECK, "name": "Offline changes"}
            ),
            self.op("delete", base=original["revision"]),
        ):
            result = self.sync([operation]).json()
            self.assertEqual(result["results"][0]["status"], "conflict")
            self.assertEqual(result["decks"], [changed])

    def test_deleted_deck_is_not_resurrected_by_stale_update(self):
        original = self.sync([self.op()]).json()["decks"][0]
        delete = self.op("delete", base=original["revision"])
        self.assertEqual(self.sync([delete]).json()["decks"], [])
        self.assertEqual(self.sync([delete]).json()["results"][0]["status"], "deleted")
        reply = self.sync([self.op(base=original["revision"])]).json()
        self.assertEqual(reply["results"][0]["status"], "conflict")
        self.assertIsNone(reply["results"][0]["server"])
        self.assertEqual(reply["decks"], [])

    def test_owner_binding_prevents_cross_account_upload(self):
        self.assertEqual(self.sync([self.op()], owner="f" * 32).status_code, 409)
        self.assertEqual(self.app.state.accounts.decks(self.uid), [])

    def test_ownership_and_batch_validation_are_atomic(self):
        other = self.app.state.accounts.authenticate("other", PASSWORD, True)[1]
        self.app.state.accounts.save(other["id"], DECK, "")
        foreign = self.app.state.accounts.decks(other["id"])[0]["id"]
        self.assertEqual(self.sync([self.op(key=foreign)]).status_code, 404)
        invalid = self.op(deck={**DECK, "cards": ["not_a_card"]}, key="c" * 32)
        self.assertEqual(self.sync([self.op(), invalid]).status_code, 400)
        self.assertEqual(self.app.state.accounts.decks(self.uid), [])
        self.assertEqual(self.sync([self.op()] * 11).status_code, 422)

    def test_legacy_updates_are_seen_by_sync_revision_checks(self):
        saved = self.client.post("/api/account/decks", json=DECK).json()
        updated = self.client.post(
            "/api/account/decks/" + saved["id"], json={**DECK, "name": "Legacy client"}
        ).json()
        result = self.sync([self.op(base=saved["revision"], key=saved["id"])]).json()
        self.assertEqual(result["results"][0]["status"], "conflict")
        self.assertEqual(result["decks"], [updated])


class OfflinePackageTests(unittest.TestCase):
    def test_only_public_resources_and_exact_content_hashes_are_packaged(self):
        app = create_app()
        with TestClient(app) as client:
            response = client.get("/api/offline-package")
            self.assertEqual(response.status_code, 200, response.text)
            package = response.json()
            files = {item["url"]: item for item in package["files"]}
            self.assertEqual(
                {url for url in files if url.startswith("/api/")},
                {"/api/catalog", "/api/local-engine"},
            )
            self.assertEqual(
                package["bytes"], sum(item["bytes"] for item in files.values())
            )
            for path in (
                "/ru/",
                "/en/rules",
                "/api/catalog",
                "/api/local-engine",
                "/static/pyodide-0.29.3/pyodide-lock.json",
                "/static/app.webmanifest",
            ):
                content = client.get(path).content
                self.assertEqual(
                    hashlib.sha256(content).hexdigest(), files[path]["sha256"], path
                )
            worker = client.get("/service-worker.js")
            self.assertEqual(worker.status_code, 200)
            self.assertEqual(worker.headers["service-worker-allowed"], "/")
            self.assertIn(package["version"], worker.text)
            self.assertNotIn("__FRONTIERS_PACKAGE__", worker.text)
            self.assertNotIn("/api/account", files)
        app.state.accounts.db.close()


if __name__ == "__main__":
    unittest.main()
