import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import osgint


class OsgintTests(unittest.TestCase):
    def setUp(self):
        osgint.jsonOutput.clear()
        osgint.fileJsonOutput.clear()
        osgint.Output.clear()
        osgint.emailOutput.clear()

    @patch("osgint.requests.get")
    def test_batch_profile_keeps_repository_count(self, get):
        get.return_value = Mock(
            status_code=200,
            json=lambda: {
                "login": "octocat",
                "public_repos": 8,
                "public_gists": 4,
            },
        )

        self.assertTrue(osgint.findInfoFromUsername("octocat", batch=True))
        result = osgint.fileJsonOutput["octocat"]

        self.assertEqual(result["public_repos"], 8)
        self.assertEqual(result["public_gists_count"], 4)
        self.assertEqual(result["public_gists"], "https://gist.github.com/octocat")

    @patch("osgint.requests.get")
    def test_api_error_is_recorded_in_batch_output(self, get):
        get.return_value = Mock(status_code=403)

        self.assertFalse(osgint.findInfoFromUsername("octocat", batch=True))
        self.assertEqual(
            osgint.fileJsonOutput["octocat"]["error"],
            "GitHub API request failed with status 403",
        )

    @patch("osgint.requests.get")
    def test_repository_lookup_uses_api_data(self, get):
        next_page = "https://api.github.com/users/octocat/repos?per_page=100&page=2"
        get.side_effect = [
            Mock(
                status_code=200,
                links={"next": {"url": next_page}},
                json=lambda: [{"name": "forked", "fork": True}],
            ),
            Mock(
                status_code=200,
                links={},
                json=lambda: [{"name": "original", "fork": False}],
            ),
        ]

        self.assertEqual(osgint.findReposFromUsername("octocat"), ["original"])
        get.assert_called_with(next_page, params=None, timeout=15)

    @patch("osgint.findPublicKeysFromUsername")
    @patch("osgint.requests.get")
    def test_full_scan_includes_older_commit_author_emails(self, get, find_keys):
        commits_url = "https://api.github.com/repos/octocat/original/commits"
        next_page = commits_url + "?author=octocat&per_page=100&page=2"
        noreply_email = "octocat@users.noreply.github.com"
        older_email = "octocat@example.com"
        get.side_effect = [
            Mock(
                status_code=200,
                links={},
                json=lambda: [{"name": "original", "fork": False}],
            ),
            Mock(
                status_code=200,
                links={"next": {"url": next_page}},
                json=lambda: [{"commit": {"author": {"email": noreply_email}}}],
            ),
            Mock(
                status_code=200,
                links={},
                json=lambda: [
                    {"commit": {"author": {"email": older_email}}},
                    {"commit": {"author": {"email": noreply_email}}},
                ],
            ),
        ]

        with patch("builtins.print"):
            osgint.fullScan("octocat", json_mode=True)

        self.assertEqual(osgint.jsonOutput["email"], [older_email, noreply_email])
        get.assert_any_call(
            commits_url, params={"author": "octocat", "per_page": 100}, timeout=15
        )
        get.assert_called_with(next_page, params=None, timeout=15)

    @patch("osgint.requests.get")
    def test_rate_limit_is_not_a_negative_result(self, get):
        get.return_value = Mock(status_code=429)
        osgint.findUsernameFromEmail("person@example.com")
        self.assertNotIn("username", osgint.jsonOutput)
        self.assertIn("429", osgint.jsonOutput["error"])
        self.assertIn("429", osgint.Output[0])

    @patch("osgint.requests.get")
    def test_empty_search_returns_not_found(self, get):
        get.return_value = Mock(status_code=200, json=lambda: {"items": []})
        osgint.findUsernameFromEmail("person@example.com")
        self.assertEqual(osgint.jsonOutput, {"username": "Not found"})

    @patch("osgint.requests.get")
    def test_email_lookup_uses_encoded_query_parameters(self, get):
        get.return_value = Mock(
            status_code=200,
            json=lambda: {"items": [{"login": "octocat"}]},
        )

        osgint.findUsernameFromEmail("person+tag@example.com")

        self.assertEqual(osgint.jsonOutput["username"], "octocat")
        get.assert_called_once_with(
            "https://api.github.com/search/users",
            params={"q": "person+tag@example.com"},
        )

    @patch("osgint.fullScan")
    @patch("osgint.findInfoFromUsername", return_value=True)
    def test_input_file_ignores_empty_lines_and_whitespace(self, find_info, full_scan):
        with tempfile.TemporaryDirectory() as directory:
            input_path = Path(directory) / "usernames.txt"
            output_path = Path(directory) / "result.json"
            input_path.write_text(" octocat \n\n  torvalds\t\n", encoding="utf-8")

            osgint.findInfoFromFile(input_path, output_path)

            self.assertEqual(
                [call.args for call in find_info.call_args_list],
                [("octocat",), ("torvalds",)],
            )
            self.assertTrue(
                all(call.kwargs == {"batch": True} for call in find_info.call_args_list)
            )
            self.assertEqual(json.loads(output_path.read_text()), {})
            self.assertEqual(full_scan.call_count, 2)

    def test_batch_json_stdout_matches_saved_file(self):
        with tempfile.TemporaryDirectory() as directory:
            input_path = Path(directory) / "usernames.txt"
            output_path = Path(directory) / "result.json"
            input_path.write_text("octocat\n", encoding="utf-8")

            with patch("osgint.requests.get", return_value=Mock(status_code=404)):
                with redirect_stdout(io.StringIO()) as stdout:
                    osgint.findInfoFromFile(input_path, output_path, json_mode=True)

            self.assertEqual(json.loads(stdout.getvalue()), json.loads(output_path.read_text()))

    def test_cli_inputs_are_mutually_exclusive(self):
        with self.assertRaises(SystemExit) as error, patch("sys.stderr"):
            osgint.parse_args(["--username", "octocat", "--input", "users.txt"])

        self.assertEqual(error.exception.code, 2)

    @patch("osgint.findPublicKeysFromUsername")
    @patch("osgint.findEmailFromUsername")
    def test_full_scan_does_not_depend_on_global_args(self, find_email, find_keys):
        osgint.jsonOutput["login"] = "octocat"

        with patch("builtins.print"):
            osgint.fullScan("octocat", json_mode=True)

        self.assertEqual(osgint.jsonOutput["email"], [])
        find_email.assert_called_once_with("octocat")
        find_keys.assert_called_once_with("octocat", False)

    @patch("osgint.findPublicKeysFromUsername")
    @patch("osgint.findEmailFromUsername")
    @patch("osgint.requests.get")
    def test_cli_prints_unicode_profile_to_ascii_stdout(self, get, find_email, find_keys):
        bio = "GitHub’s 🐙"
        get.return_value = Mock(status_code=200, json=lambda: {"bio": bio})

        with io.TextIOWrapper(io.BytesIO(), encoding="ascii") as stdout:
            with redirect_stdout(stdout):
                osgint.main(["-u", "octocat"])
            stdout.flush()
            expected_bio = bio.encode("ascii", errors="backslashreplace")
            self.assertIn(expected_bio, stdout.buffer.getvalue())

        with redirect_stdout(io.StringIO()) as stdout:
            osgint.main(["-u", "octocat", "--json"])
        self.assertEqual(json.loads(stdout.getvalue())["bio"], bio)


if __name__ == "__main__":
    unittest.main()
