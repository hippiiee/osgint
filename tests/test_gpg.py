import unittest
from unittest.mock import Mock, patch

import osgint


# Public packet from a disposable Ed25519 key. ID independently reported by GnuPG.
PACKET = bytes.fromhex(
    "9833046b219b0416092b06010401da470f01010740581ed06748be48638b4206"
    "d9b5d3c8ca6fa09bf9200e2fd0bf077e7c50556f62"
)


class PublicKeyTests(unittest.TestCase):
    def test_key_id_ignores_packet_header_format_and_trailing_data(self):
        for header in ("9833", "990033", "c633", "c6ff00000033"):
            with self.subTest(header=header):
                data = bytes.fromhex(header) + PACKET[2:] + b"trailing data"
                self.assertEqual(osgint.primary_key_id(data), "b91820d6ff91ac5f")

    def test_rejects_truncated_and_unrecognized_packets(self):
        for data in (b"", b"\xc6\xc0", PACKET[:-1], b"\xc2" + PACKET[1:]):
            self.assertIsNone(osgint.primary_key_id(data))

    @patch("osgint.requests.get")
    def test_malformed_armor_keeps_other_results(self, get):
        osgint.clearScanState()
        self.addCleanup(osgint.clearScanState)
        osgint.jsonOutput["login"] = "demo"
        get.side_effect = [
            Mock(status_code=200, text="-----BEGIN PGP PUBLIC KEY BLOCK-----\n"
                 "A\n-----END PGP PUBLIC KEY BLOCK-----"),
            Mock(status_code=200, text="ssh-ed25519 test"),
        ]
        osgint.findPublicKeysFromUsername("demo")
        self.assertIn("GPG_warning", osgint.jsonOutput)
        self.assertNotIn("GPG_key_id", osgint.jsonOutput)
        self.assertEqual(osgint.jsonOutput["login"], "demo")
        self.assertIn("SSH_keys", osgint.jsonOutput)
