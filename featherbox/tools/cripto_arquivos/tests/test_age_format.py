import base64
import json
import zlib
from pathlib import Path

VECTORS = json.loads(Path(__file__).with_name("vetores_age.json").read_text(encoding="utf-8"))


def file_of(vector):
    data = base64.b64decode(vector["file"], validate=True)
    return zlib.decompress(data) if vector.get("compressed") else data


def test_no_vector_is_missing():
    assert len({vector["name"] for vector in VECTORS}) == len(VECTORS) == 114
    for vector in VECTORS:
        assert set(vector) <= {
            *("name", "expect", "payload", "file_key", "passphrases", "armored", "compressed"),
            "file",
        }
        file_of(vector)
