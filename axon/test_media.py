"""All HTTP connections are replaced before any client call."""
import json
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from axon.channels.media import MediaError, fetch_media


SECRET = "synthetic-token"


def page(rows, after=None):
    payload = {"data": rows}
    if after is not None:
        payload["paging"] = {"next": "https://other.invalid/path?access_token=secret",
                             "cursors": {"after": after}}
    return json.dumps(payload).encode()


def entry(key, product="FEED", **extra):
    return {"id": key, "media_type": "VIDEO", "media_product_type": product, **extra}


class MediaPreview(TestCase):
    def test_separate_facebook_login_reads_caption_from_same_account(self):
        self.response.read.return_value = page([entry("12", "REELS", caption="День открытых дверей")])
        result = fetch_media("123", SECRET, "v27.0", "post", facebook_login=True)
        self.assertEqual(self.factory.call_args.args, ("graph.facebook.com",))
        self.assertIn("caption", self.conn.request.call_args.args[1])
        self.assertEqual(result[0]["caption_source"], "caption")
        self.assertEqual(result[0]["kind"], "reel")

    def setUp(self):
        self.factory = self.enterContext(patch("axon.channels.media.http.client.HTTPSConnection"))
        self.conn = self.factory.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200

    def fetch(self, kind="post"):
        return fetch_media("123", SECRET, "v27.0", kind)

    def test_cursor_only_and_deduplication(self):
        self.response.read.side_effect = [page([entry("1")], "a&x=2#"),
                                          page([entry("1"), entry("2", "REELS")])]
        result = self.fetch()
        self.assertEqual([(x["key"], x["kind"]) for x in result], [("1", "post"), ("2", "reel")])
        for call in self.factory.call_args_list:
            self.assertEqual(call.args, ("graph.instagram.com",))
        for call in self.conn.request.call_args_list:
            method, path = call.args
            self.assertEqual(method, "GET")
            self.assertEqual(urlsplit(path).path, "/v27.0/123/media")
            self.assertNotIn(SECRET, path)
            self.assertNotIn("other.invalid", path)
            self.assertEqual(call.kwargs["headers"]["Authorization"], "Bearer " + SECRET)
        params = parse_qs(urlsplit(self.conn.request.call_args.args[1]).query)
        self.assertEqual(params["after"], ["a&x=2#"])
        self.assertNotIn("x", params)
        self.assertNotIn("media_url", params["fields"][0])
        self.assertNotIn("media_product_type", params["fields"][0])
        self.assertNotIn("caption", params["fields"][0])
        self.assertEqual(self.conn.close.call_count, 2)

    def test_instagram_login_descriptive_text_and_explicit_reel_link(self):
        self.response.read.return_value = page([
            {"id": "11", "media_type": "IMAGE", "alt_text": "Фото команды"},
            {"id": "12", "media_type": "VIDEO", "permalink": "https://www.instagram.com/reel/demo/"},
            {"id": "13", "media_type": "VIDEO"},
        ])
        first, second, third = self.fetch()
        self.assertEqual(first["caption"], "Фото команды")
        self.assertEqual(first["caption_source"], "alt_text")
        self.assertEqual(second["kind"], "reel")
        self.assertEqual(third["kind"], "post")
        self.assertEqual(third["caption"], "")

    def test_stories_remove_temporary_urls(self):
        url = "https://cdn.example.invalid/file?signature=private"
        self.response.read.return_value = page([
            entry("11", "STORY", media_url=url, thumbnail_url=url, permalink=url),
            entry("12", "STORY", caption="Новый год " + url,
                  permalink="https://www.instagram.com/stories/demo/12/?signature=private"),
        ])
        result = self.fetch("story")
        self.assertEqual(result[0]["kind"], "story")
        self.assertEqual(result[0]["permalink"], "")
        self.assertEqual(result[1]["permalink"], "https://www.instagram.com/stories/demo/12/")
        self.assertEqual(result[1]["caption"], "Новый год")
        self.assertNotIn("private", repr(result))
        self.assertIn("/123/stories?", self.conn.request.call_args.args[1])

    def test_credentials_and_request_targets_are_checked_before_connecting(self):
        for args in [("../me", SECRET, "v27.0", "post"), ("123", "x\r\ny", "v27.0", "post"),
                     ("123", SECRET, "v27.0/more", "story"), ("123", SECRET, "v27.0", "reel")]:
            with self.assertRaises(ValueError):
                fetch_media(*args)
        self.factory.assert_not_called()

    def test_redirect_or_http_error_never_leaks_credentials(self):
        for status in (301, 302, 307, 401, 429, 500):
            self.response.status = status
            with self.assertRaises(MediaError) as caught:
                self.fetch()
            self.assertNotIn(SECRET, str(caught.exception))
            self.response.read.assert_not_called()
        self.assertEqual(self.conn.request.call_count, 6)
        self.assertEqual(self.conn.close.call_count, 6)

    def test_timeout_and_invalid_responses_raise_fixed_errors(self):
        for response in [TimeoutError(SECRET), b"broken", b"x" * 524289,
                         b'{"error":{"message":"synthetic-token"}}', page([entry("unknown")]),
                         page([entry("1", "STORY")]), page([entry("1")] * 26)]:
            self.response.read.side_effect = [response]
            with self.assertRaises(MediaError) as caught:
                self.fetch()
            self.assertNotIn(SECRET, str(caught.exception))

    def test_paging_is_bounded_and_cycles_are_rejected(self):
        self.response.read.side_effect = [page([entry(str(i))], str(i)) for i in range(1, 9)]
        self.assertEqual(len(self.fetch()), 4)
        self.response.read.side_effect = [page([], "repeat"), page([], "repeat")]
        with self.assertRaisesRegex(MediaError, "paging"):
            self.fetch()
