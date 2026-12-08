"""The production release plan must preserve host-specific configuration."""

import importlib.util
import unittest
from copy import deepcopy
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "frontiers_deploy_release",
    Path(__file__).resolve().parents[1] / "tools" / "deploy-release.py",
)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)
IMAGE = "ghcr.io/nuber3000/frontiers:sha-" + "a" * 40


class ReleasePlanTests(unittest.TestCase):
    def test_preserves_secrets_caddy_and_unrelated_mounts(self):
        old = {
            "services": {
                "app": {
                    "environment": {
                        "FRONTIERS_SESSION_SECRET": "${FRONTIERS_SESSION_SECRET:?required}",
                        "FRONTIERS_TRUSTED_PROXIES": "172.18.0.3/32",
                    },
                    "volumes": ["./extra:/extra:ro"],
                    "restart": "unless-stopped",
                },
                "caddy": {"image": "caddy:pinned"},
            },
            "networks": {"custom": {"external": True}},
        }
        original = deepcopy(old)
        new = release.release_override(old, IMAGE)
        self.assertEqual(old, original)
        self.assertEqual(new["services"]["caddy"], old["services"]["caddy"])
        self.assertEqual(new["networks"], old["networks"])
        app = new["services"]["app"]
        self.assertEqual(app["image"], IMAGE)
        self.assertEqual(
            app["environment"]["FRONTIERS_SESSION_SECRET"],
            old["services"]["app"]["environment"]["FRONTIERS_SESSION_SECRET"],
        )
        self.assertEqual(app["environment"]["FRONTIERS_DATA_DIR"], "/data")
        self.assertEqual(app["volumes"][0], "./extra:/extra:ro")
        self.assertEqual(app["volumes"][1]["target"], "/data")
        self.assertEqual(new["volumes"], {"frontiers_data": {}})

    def test_existing_data_volume_is_not_replaced(self):
        old = {
            "services": {
                "app": {
                    "volumes": [
                        {"type": "volume", "source": "custom", "target": "/data"}
                    ]
                }
            },
            "volumes": {"custom": {"external": True}},
        }
        new = release.release_override(old, IMAGE, True)
        self.assertEqual(old["volumes"], new["volumes"])
        self.assertEqual(
            old["services"]["app"]["volumes"], new["services"]["app"]["volumes"]
        )

    def test_ambiguous_data_mount_and_unpinned_image_are_rejected(self):
        with self.assertRaises(ValueError):
            release.release_override({}, "ghcr.io/nuber3000/frontiers:latest")
        with self.assertRaises(ValueError):
            release.release_override(
                {"services": {"app": {"volumes": ["old:/data"]}}}, IMAGE
            )
        with self.assertRaises(TypeError):
            release.release_override(
                {"services": {"app": {"environment": ["A=B"]}}}, IMAGE
            )

    def test_maintenance_covers_account_mutations_and_sockets(self):
        original = 'frontiersgame.top {\n\theader >Strict-Transport-Security "max-age=31536000"\n\treverse_proxy app:8000 {\n\t}\n}\n'
        new = release.maintenance_config(original)
        self.assertIn("path /api/* /ws/rooms/*", new)
        self.assertIn('header >Strict-Transport-Security "max-age=31536000"', new)
        self.assertEqual(new.count("\treverse_proxy app:8000 {"), 1)
        with self.assertRaises(ValueError):
            release.maintenance_config(new)
        with self.assertRaises(ValueError):
            release.maintenance_config(original + original)


if __name__ == "__main__":
    unittest.main()
