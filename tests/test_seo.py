"""Public crawling contracts: language URLs, metadata, discovery and exclusions."""

from html.parser import HTMLParser
import json
import os
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from fastapi.testclient import TestClient
from frontiers.app import create_app
from frontiers.public_pages import PUBLIC_EN, SITE_VERIFICATION, translations


class Page(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.tags = []
        self.feed(source)

    def handle_starttag(self, name, attrs):
        self.tags.append((name, dict(attrs)))

    def find(self, tag_name, **attrs):
        return [a for tag, a in self.tags if tag == tag_name and all(a.get(k) == v for k, v in attrs.items())]


class SEOTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(create_app())
        self.addCleanup(self.client.close)

    def test_language_content_is_stable_without_javascript(self):
        for language, phrase in (("ru", "Frontiers — карточная игра"), ("en", "Frontiers — a card game")):
            for requested in ("en-US", "ru-RU"):
                response = self.client.get(f"/{language}/", headers={"Accept-Language": requested})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["content-language"], language)
                page = Page(response.text)
                self.assertEqual(page.find("html")[0]["lang"], language)
                self.assertIn(phrase, response.text)
                self.assertEqual(len(page.find("title")), 1)
                self.assertEqual(page.find("link", rel="canonical")[0]["href"], f"https://frontiersgame.top/{language}/")
                self.assertEqual({a["hreflang"] for a in page.find("link", rel="alternate")}, {"ru", "en", "x-default"})

    def test_articles_are_readable_without_game_runtime(self):
        for language in ("ru", "en"):
            for name in ("about", "rules", "guide"):
                response = self.client.get(f"/{language}/{name}")
                self.assertEqual(response.status_code, 200)
                page = Page(response.text)
                self.assertEqual(len(page.find("h1")), 1)
                self.assertTrue(page.find("meta", name="description")[0]["content"])
                self.assertNotIn("/static/app.js", response.text)
                self.assertNotIn("/static/i18n.js", response.text)
                for link in page.find("a"):
                    if link.get("href", "").startswith("/"):
                        self.assertEqual(self.client.get(link["href"]).status_code, 200, link)

    def test_sitemap_contains_only_eight_canonical_public_pages(self):
        response = self.client.get("/sitemap.xml")
        self.assertIn("application/xml", response.headers["content-type"])
        root = ElementTree.fromstring(response.content)
        urls = [node.text for node in root.findall("{*}url/{*}loc")]
        self.assertEqual(len(set(urls)), 8)
        for url in urls:
            path = url.removeprefix("https://frontiersgame.top")
            response = self.client.get(path, follow_redirects=False)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("noindex", response.headers.get("x-robots-tag", ""))
            self.assertEqual(Page(response.text).find("link", rel="canonical")[0]["href"], url)
        robots = self.client.get("/robots.txt")
        self.assertIn("Sitemap: https://frontiersgame.top/sitemap.xml", robots.text)
        self.assertNotIn("Disallow: /static", robots.text)

    def test_duplicate_redirect_keeps_invites_and_room_urls_are_not_indexed(self):
        response = self.client.get("/static/index.html?room=ABCD2345", follow_redirects=False)
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response.headers["location"], "/?room=ABCD2345")
        for path in ("/?room=ABCD2345", "/en/?room=ABCD2345", "/ru/?room=ABCD2345", "/docs", "/openapi.json", "/api/catalog", "/healthz"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertIn("noindex", response.headers["x-robots-tag"])
        self.assertEqual(self.client.get("/missing-page").status_code, 404)

    def test_metadata_preview_assets_and_structured_data(self):
        response = self.client.get("/en/")
        page = Page(response.text)
        for prop in ("og:title", "og:description", "og:url", "og:image"):
            self.assertTrue(page.find("meta", property=prop)[0]["content"])
        image = page.find("meta", property="og:image")[0]["content"]
        self.assertEqual(self.client.get(image.removeprefix("https://frontiersgame.top")).status_code, 200)
        for image in Page(self.client.get("/en/about").text).find("img"):
            self.assertEqual(self.client.get(image["src"]).status_code, 200)
            self.assertTrue(image["alt"])
        schema = json.loads(response.text.split('<script type="application/ld+json">', 1)[1].split('</script>', 1)[0])
        self.assertEqual(schema["@type"], "VideoGame")
        self.assertTrue(schema["isAccessibleForFree"])
        self.assertNotIn("aggregateRating", schema)

    def test_custom_origin_and_optional_verification_values(self):
        with patch.dict(os.environ, {"FRONTIERS_PUBLIC_ORIGIN": "https://example.test/", "FRONTIERS_GOOGLE_SITE_VERIFICATION": 'test"<token>', "FRONTIERS_YANDEX_VERIFICATION": "yandex-test"}):
            with TestClient(create_app()) as client:
                source = client.get("/ru/").text
                page = Page(source)
                self.assertEqual(page.find("meta", name="google-site-verification")[0]["content"], 'test"<token>')
                self.assertEqual(page.find("meta", name="yandex-verification")[0]["content"], "yandex-test")
                self.assertEqual(page.find("link", rel="canonical")[0]["href"], "https://example.test/ru/")
                self.assertNotIn("frontiersgame.top", client.get("/sitemap.xml").text)

    def test_official_verification_is_present_with_missing_or_empty_environment(self):
        for token_env in ({}, {"FRONTIERS_GOOGLE_SITE_VERIFICATION": "", "FRONTIERS_YANDEX_VERIFICATION": " "}):
            with patch.dict(os.environ, token_env, clear=True):
                with TestClient(create_app()) as client:
                    for path in ("/", "/ru/", "/en/"):
                        page = Page(client.get(path).text)
                        for name, value in SITE_VERIFICATION["https://frontiersgame.top"].items():
                            self.assertEqual(page.find("meta", name=name)[0]["content"], value)

    def test_other_domains_do_not_receive_official_ownership_tokens(self):
        with patch.dict(os.environ, {"FRONTIERS_PUBLIC_ORIGIN": "https://example.test"}, clear=True):
            with TestClient(create_app()) as client:
                page = Page(client.get("/").text)
                for name in ("google-site-verification", "yandex-verification"):
                    self.assertFalse(page.find("meta", name=name))

    def test_full_verification_tags_are_accepted_as_environment_values(self):
        with patch.dict(os.environ, {
                "FRONTIERS_GOOGLE_SITE_VERIFICATION": '<meta name="google-site-verification" content="new-google-code" />',
                "FRONTIERS_YANDEX_VERIFICATION": '<meta name="yandex-verification" content="new-yandex-code" />'}):
            with TestClient(create_app()) as client:
                page = Page(client.get("/").text)
                self.assertEqual(page.find("meta", name="google-site-verification")[0]["content"], "new-google-code")
                self.assertEqual(page.find("meta", name="yandex-verification")[0]["content"], "new-yandex-code")

    def test_public_responses_are_compressed_and_head_supported(self):
        response = self.client.get("/en/", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(response.headers["content-encoding"], "gzip")
        for path in ("/ru/", "/en/rules", "/robots.txt", "/sitemap.xml"):
            response = self.client.head(path)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.content, b"")

    def test_shared_translation_dictionary_is_parseable(self):
        self.assertGreater(len(translations()), len(PUBLIC_EN))
        self.assertEqual(translations()["Карточные дуэли"], "Card duels")
