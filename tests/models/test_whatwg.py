# The WHATWG have various tests that can be used to validate the URL parsing.
#
# https://url.spec.whatwg.org/

import json

import pytest

import httpx

# URL test cases from...
# https://github.com/web-platform-tests/wpt/blob/master/url/resources/urltestdata.json
with open("tests/models/whatwg.json", "r", encoding="utf-8") as input:
    test_cases = json.load(input)
    test_cases = [
        item
        for item in test_cases
        if not isinstance(item, str) and not item.get("failure")
    ]


@pytest.mark.parametrize("test_case", test_cases)
def test_urlparse(test_case):
    if test_case["href"] in ("a: foo.com", "lolscheme:x x#x%20x"):
        # Skip these two test cases.
        # WHATWG cases where are not using percent-encoding for the space character.
        # Anyone know what's going on here?
        return

    p = httpx.URL(test_case["href"])

    # Test cases include the protocol with the trailing ":"
    protocol = p.scheme + ":"
    # Include the square brackets for IPv6 addresses.
    host = p.raw_host.decode("ascii")
    hostname = f"[{host}]" if ":" in host else host
    # The test cases use a string representation of the port.
    port = "" if p.port is None else str(p.port)
    # The public URL decodes percent-escapes in `.path`; `raw_path` keeps
    # the literal form the WHATWG cases assert (and includes the query).
    path = p.raw_path.decode("ascii").split("?", 1)[0]
    if path == "/" and test_case["pathname"] == "":
        # The public URL normalizes an empty path to "/".
        path = ""
    # The 'search' and 'hash' components in the whatwg tests are semantic, not literal.
    # Our parsing differentiates between no query/hash and empty-string query/hash.
    query = p.query.decode("ascii")
    search = "" if query == "" else "?" + query
    # The public URL decodes percent-escapes in `.fragment`; recover the
    # literal fragment from the serialized URL.
    fragment = str(p).split("#", 1)[1] if "#" in str(p) else ""
    hash = "" if fragment == "" else "#" + fragment

    # URL hostnames are case-insensitive.
    # We normalize these, unlike the WHATWG test cases.
    assert protocol == test_case["protocol"]
    assert hostname.lower() == test_case["hostname"].lower()
    assert port == test_case["port"]
    assert path == test_case["pathname"]
    assert search == test_case["search"]
    assert hash == test_case["hash"]
