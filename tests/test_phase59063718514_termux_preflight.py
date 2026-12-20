import pytest

from scripts.termux_gateway_preflight import assess

PREFIX = "/data/data/com.termux/files/usr"

def test_native_candidate_never_grants_authority():
    result = assess(10400, PREFIX, PREFIX + "/bin/python", "/system")
    assert result["native_context"] == "CANDIDATE"
    assert result["binder_identity"] == "UNVERIFIED"
    assert result["termux_integration"] == "UNVERIFIED"
    assert result["deployment"] == "BLOCKED"
    assert result["synthetic_only"] is True

@pytest.mark.parametrize("uid,prefix,exe,root", [
    (0, PREFIX, PREFIX + "/bin/python", "/system"),
    (10400, PREFIX, "/usr/bin/python", "/system"),
    (10400, "/usr", "/usr/bin/python", "/system"),
    (10400, PREFIX, PREFIX + "/bin/python", ""),
    (2000, PREFIX, PREFIX + "/bin/python", "/system"),
    (10400, PREFIX, PREFIX + "-fake/bin/python", "/system"),
])
def test_unverified_context(uid, prefix, exe, root):
    result = assess(uid, prefix, exe, root)
    assert result["native_context"] == "UNVERIFIED"
    assert result["deployment"] == "BLOCKED"
    assert result["termux_integration"] == "UNVERIFIED"
