"""离线验证主页统计、链接和手写内容的保护。"""

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import update_releases as profile

NOW = profile.timestamp("2026-12-16T16:30:00Z")


def repo(name, pushed="2026-12-16T16:00:00Z", **flags):
    return dict(name=name, pushed_at=pushed, private=False, archived=False,
                disabled=False, fork=False) | flags


def release(tag, when="2026-12-16T16:01:00Z", **flags):
    return dict(tag_name=tag, published_at=when, draft=False, prerelease=False) | flags


def render(repos, releases):
    def fetch(path):
        if path == f"users/{profile.OWNER}/repos":
            return repos
        return releases[path.split("/")[2]]

    with patch.object(profile, "pages", side_effect=fetch):
        return profile.render(NOW)


class ProfileTests(unittest.TestCase):
    def test_only_original_public_projects(self):
        excluded = [repo("skip", **{key: True}) for key in ("private", "archived", "disabled", "fork")]
        body = render([*excluded, repo(profile.OWNER.upper()), repo("visible")], {"visible": []})
        self.assertIn("**1** 个项目更新", body)
        self.assertIn("[visible]", body)
        self.assertIn("暂时还没有", body)

    def test_publication_time_window_and_latest_per_project(self):
        data = [
            release("current", prerelease=True),
            release("boundary", "2026-11-16T16:30:00Z"),
            release("out", "2026-11-16T16:29:59Z"),
            release("draft", draft=True),
            release("future", "2026-12-17T16:30:00Z"),
            release("missing", None),
        ]
        body = render([repo("app"), repo("docs", None)], {"app": data, "docs": []})
        self.assertIn("**1** 个项目发布 **2** 个版本", body)
        self.assertIn("`2026.12.17`", body)
        self.assertIn("current)（预发布）", body)
        self.assertEqual(body.count("[app]"), 1)
        self.assertNotIn("boundary", body)
        self.assertNotIn("[docs]", body)

    def test_order_limits_and_special_characters(self):
        repos = [repo(f"app{i}") for i in range(9)]
        data = {f"app{i}": [release("v1", f"2026-12-0{i}T00:00:00Z")] if i else []
                for i in range(9)}
        data["app8"] = [release("v(2)/x#<b>")]
        body = render(repos, data)
        self.assertEqual(body, render(reversed(repos), data))
        self.assertEqual(body.count("/releases/tag/"), 5)
        self.assertEqual(body.count("[app"), 8)
        self.assertLess(body.index("[app8]"), body.index("[app7]"))
        self.assertIn("v%282%29/x%23%3Cb%3E", body)
        self.assertNotIn("<b>", body)

    @patch("urllib.request.urlopen")
    def test_pagination(self, request):
        first, last = io.BytesIO(b"[1]"), io.BytesIO(b"[2]")
        first.headers = {"Link": '<https://api.github.com/items?page=2>; rel="next"'}
        last.headers = {"Link": '<https://api.github.com/items?page=1>; rel="prev"'}
        request.side_effect = [first, last]
        self.assertEqual(list(profile.pages("items")), [1, 2])
        self.assertTrue(request.call_args.args[0].full_url.endswith("&page=2"))

    @patch("time.sleep")
    @patch("urllib.request.urlopen")
    def test_transient_errors_retry_but_permission_errors_stop(self, request, sleep):
        page = io.BytesIO(b"[1]")
        page.headers = {}
        request.side_effect = [URLError("网络中断"), TimeoutError(), page]
        self.assertEqual(list(profile.pages("items")), [1])
        self.assertEqual(sleep.call_count, 2)
        request.side_effect = HTTPError("https://api.github.com", 403, "权限不足", {}, None)
        with self.assertRaises(HTTPError):
            list(profile.pages("items"))
        self.assertEqual(request.call_count, 4)

    def test_invalid_markers_leave_original_untouched(self):
        start, end = profile.START, profile.END
        with tempfile.TemporaryDirectory() as folder, patch.object(profile, "render") as generate:
            path = Path(folder) / "README.md"
            for text in ("", start, end, end + start, start * 2 + end, start + end * 2):
                path.write_text(text)
                with self.assertRaises(ValueError):
                    profile.update(path)
                self.assertEqual(path.read_text(), text)
            generate.assert_not_called()

    def test_preserves_edits_on_error_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(profile, "render") as generate:
            path = Path(folder) / "README.md"
            original = f"个人介绍\r\n{profile.START}\r\n旧内容\r\n{profile.END}\r\n页尾".encode()
            path.write_bytes(original)
            generate.side_effect = [TimeoutError(), "新内容", "新内容"]
            with self.assertRaises(TimeoutError):
                profile.update(path)
            self.assertEqual(path.read_bytes(), original)
            profile.update(path)
            self.assertEqual(path.read_bytes(), original.replace("旧".encode(), "新".encode()))
            with patch.object(Path, "write_bytes") as write:
                profile.update(path)
                write.assert_not_called()
