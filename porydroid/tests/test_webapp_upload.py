import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import webapp


class _Handler:
    def __init__(self, body, content_type):
        self.rfile = io.BytesIO(body)
        self.headers = {
            "Content-Type": content_type,
            "Content-Length": str(len(body)),
        }


class MultipartUploadTests(unittest.TestCase):
    def test_32_mib_rom_is_streamed_to_a_temporary_file(self):
        boundary = "----porydroid-test"
        payload = b"ROM" + (b"X" * (32 * 1024 * 1024 - 3))
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="kind"\r\n\r\n'
            f"rom\r\n--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="test.gba"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode() + payload + f"\r\n--{boundary}--\r\n".encode()
        handler = _Handler(
            body, f"multipart/form-data; boundary={boundary}"
        )

        with tempfile.TemporaryDirectory() as tmp:
            upload_dir = Path(tmp) / "porybattle"
            with patch.object(webapp, "UPLOAD_DIR", upload_dir):
                fields, filename, uploaded = webapp._read_multipart(handler)
            try:
                self.assertEqual(fields["kind"], "rom")
                self.assertEqual(filename, "test.gba")
                self.assertEqual(uploaded.stat().st_size, len(payload))
                with uploaded.open("rb") as source:
                    self.assertEqual(source.read(3), b"ROM")
                    source.seek(-3, io.SEEK_END)
                    self.assertEqual(source.read(), b"XXX")
            finally:
                uploaded.unlink(missing_ok=True)


class PoryBattleCatalogTests(unittest.TestCase):
    def test_catalogs_are_reduced_to_fields_used_by_the_builder(self):
        catalogs = webapp._porybattle_catalogs()

        self.assertIn("species", catalogs)
        self.assertIn("moves", catalogs)
        self.assertIn("abilities", catalogs)
        self.assertIn("items", catalogs)
        self.assertIn("natures", catalogs)
        self.assertIn("abilityAliases", catalogs)
        self.assertIn("moveAliases", catalogs)
        self.assertIn("itemAliases", catalogs)
        self.assertTrue(catalogs["species"][0]["levelUpMoves"])
        self.assertEqual("Piel Tosca", catalogs["abilityAliases"]["roughskin"])
        self.assertEqual("Terremoto", catalogs["moveAliases"]["earthquake"])
        self.assertEqual("Cinta Elegida", catalogs["itemAliases"]["choiceband"])
        self.assertEqual(
            {
                "id", "name", "abilities", "levelUpMoves", "teachableMoves", "eggMoves",
                "baseStats", "types", "category", "natDex",
            },
            set(catalogs["species"][0]),
        )
        self.assertIn("hp", catalogs["species"][0]["baseStats"])

    def test_battle_team_resolves_base_forms_items_and_abilities(self):
        battles = webapp._porybattle_battle_dex()["battles"]
        by_id = {battle["id"]: battle for battle in battles}

        tyranitar = by_id["arch7-s2-main-001"]["team"][0]
        self.assertEqual(tyranitar["species"], 248)
        self.assertEqual(tyranitar["ability"], "Chorro Arena")
        self.assertEqual(tyranitar["item"], 501)
        self.assertEqual(tyranitar["evs"], {
            "hp": 0, "atk": 252, "def": 6, "spa": 0, "spd": 0, "spe": 252,
        })

        weavile = by_id["arch7-s2-main-002"]["team"][0]
        self.assertEqual(weavile["species"], 461)
        self.assertEqual(weavile["nickname"], "Weavile")

        floette = by_id["arch7-s2-main-003"]["team"][2]
        self.assertEqual(floette["species"], 1141)

        jolteon = by_id["arch7-s2-main-001"]["team"][4]
        self.assertGreater(sum(jolteon["evs"].values()), 510)


if __name__ == "__main__":
    unittest.main()
