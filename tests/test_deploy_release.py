"""The production release plan must preserve host-specific configuration."""

import importlib.util
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

spec = importlib.util.spec_from_file_location(
    "frontiers_deploy_release",
    Path(__file__).resolve().parents[1] / "tools" / "deploy-release.py",
)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)
IMAGE = "ghcr.io/nuber3000/frontiers:sha-" + "a" * 40


class ReleasePlanTests(unittest.TestCase):
    def test_telegram_worker_is_private_and_tracks_app_version(self):
        token = "123:local_test_only"
        plan = release.release_override({}, IMAGE, bot_token=token)
        worker = plan["services"]["telegram-service"]
        app_env = plan["services"]["app"]["environment"]
        self.assertNotIn("ports", worker)
        self.assertNotIn("volumes", worker)
        self.assertNotIn("FRONTIERS_SESSION_SECRET", worker["environment"])
        self.assertEqual(worker["environment"]["FRONTIERS_TELEGRAM_BOT_TOKEN"], token)
        key = worker["environment"]["FRONTIERS_TELEGRAM_SERVICE_KEY"]
        self.assertEqual(app_env["FRONTIERS_TELEGRAM_SERVICE_KEY"], key)
        self.assertGreaterEqual(len(key), 32)
        updated = release.release_override(plan, IMAGE[:-1] + "b", True)
        self.assertEqual(
            updated["services"]["telegram-service"]["image"], IMAGE[:-1] + "b"
        )
        self.assertEqual(
            updated["services"]["telegram-service"]["environment"],
            worker["environment"],
        )
        with self.assertRaises(ValueError):
            release.release_override(plan, IMAGE, True, token)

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


class ImageCleanupTests(unittest.TestCase):
    replacement = "sha256:" + "c" * 64

    def setUp(self):
        self.previous = {"Config": {"Image": IMAGE}, "Image": "sha256:" + "b" * 64}

    def test_removes_only_previous_pinned_tag_without_force_or_prune(self):
        run = Mock(side_effect=[self.previous["Image"], "", ""])
        status = release.remove_previous_image(run, self.previous, self.replacement)
        self.assertEqual(status, "removed")
        run.assert_called_with(["docker", "image", "rm", "--no-prune", IMAGE])

    def test_protects_images_used_by_other_containers_or_retagged(self):
        for responses, expected in (
            ([self.previous["Image"], "another-container"], "in_use"),
            ([self.replacement], "tag_changed"),
        ):
            with self.subTest(expected=expected):
                run = Mock(side_effect=responses)
                self.assertEqual(
                    release.remove_previous_image(run, self.previous, self.replacement),
                    expected,
                )
                self.assertEqual(run.call_count, len(responses))
                self.assertTrue(
                    all(
                        call.args[0][:3] != ["docker", "image", "rm"]
                        for call in run.call_args_list
                    )
                )

    def test_leaves_the_running_image_and_unrecognized_images_alone(self):
        run = Mock()
        self.assertEqual(
            release.remove_previous_image(run, self.previous, self.previous["Image"]),
            "same_image",
        )
        foreign = {**self.previous, "Config": {"Image": "caddy:2-alpine"}}
        self.assertEqual(
            release.remove_previous_image(run, foreign, self.replacement),
            "not_pinned_frontiers",
        )
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
