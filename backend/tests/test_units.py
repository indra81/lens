import time

from app import signing
from app.services import clean_tag_name, slugify


def test_slugify_merges_variants():
    assert slugify("  Ancient  Égypt ") == "ancient-egypt"
    assert slugify("EGYPT") == slugify("egypt ") == "egypt"
    assert slugify("!!!") == ""


def test_clean_tag_name():
    assert clean_tag_name("  Giza   pyramid ") == "Giza pyramid"


def test_signed_url_roundtrip_and_tamper():
    url = signing.sign_path("/api/stream/abc", ttl_s=60)
    path, query = url.split("?")
    params = dict(p.split("=") for p in query.split("&"))
    assert signing.verify(path, int(params["exp"]), params["sig"])
    assert not signing.verify("/api/stream/other", int(params["exp"]), params["sig"])
    assert not signing.verify(path, int(time.time()) - 1, params["sig"])
