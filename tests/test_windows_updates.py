from hashlib import sha256
import json
from pathlib import Path
import runpy
from threading import Event
from types import SimpleNamespace

import httpx
import pytest

pytest.importorskip("velopack")
pytest.importorskip("cryptography")

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from voice_input.windows import updates


@pytest.mark.parametrize(("key", "value"), [
    ("Size", True), ("Size", "12"), ("Size", 0),
    ("SHA256", "not-a-checksum"), ("Version", "../bad"),
    ("FileName", "../package"), ("PackageId", "other"), ("Type", "Delta"),
])
def test_untrusted_release_fields_are_rejected(key, value):
    asset = {
        "PackageId": updates.APP_ID, "Version": "0.2.0", "Type": "Full",
        "FileName": f"{updates.APP_ID}-0.2.0-full.nupkg", "SHA256": "a" * 64, "Size": 12,
    }
    asset[key] = value
    with pytest.raises(ValueError):
        updates.parse_asset(json.dumps({"Assets": [asset]}).encode())


@pytest.mark.parametrize("body", [b"not json", b'{"Assets":[]}', b'{"Assets":[{},{}]}'])
def test_invalid_release_feed_shape_is_rejected(body):
    with pytest.raises(ValueError):
        updates.parse_asset(body)


@pytest.mark.parametrize("matching", [True, False])
def test_release_signing_checks_the_typed_asset(tmp_path, monkeypatch, matching):
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(updates, "PUBLIC_KEY", key.public_key().public_bytes_raw())
    monkeypatch.setenv("UPDATE_SIGNING_KEY", key.private_bytes_raw().hex())
    package = b"release"
    filename = f"{updates.APP_ID}-0.2.0-full.nupkg"
    (tmp_path / filename).write_bytes(package)
    feed = json.dumps({"Assets": [{
        "PackageId": updates.APP_ID, "Version": "0.2.0", "Type": "Full",
        "FileName": filename, "SHA256": sha256(package).hexdigest(), "Size": len(package),
    }]}).encode()
    (tmp_path / updates.FEED).write_bytes(feed)
    script = Path(__file__).resolve().parents[1] / "windows" / "sign-release-feed.py"
    sign = runpy.run_path(str(script))["sign_release"]
    if matching:
        sign(tmp_path, "0.2.0")
        key.public_key().verify((tmp_path / updates.SIGNATURE).read_bytes(), feed)
    else:
        with pytest.raises(ValueError, match="does not match"):
            sign(tmp_path, "0.3.0")
        assert not (tmp_path / updates.SIGNATURE).exists()


@pytest.mark.parametrize(("signed", "failure"), [
    (False, None), (True, None), (False, "offline"), (True, "signature"),
    (True, "missing-signature"), (False, "package"), (False, "cancelled"), (False, "current"),
])
def test_only_new_complete_updates_are_staged(tmp_path, monkeypatch, signed, failure):
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(updates, "PUBLIC_KEY", key.public_key().public_bytes_raw())
    monkeypatch.setattr(updates, "REQUIRE_SIGNED_FEED", signed)
    package = b"test release package"
    filename = f"{updates.APP_ID}-0.2.0-full.nupkg"
    feed = json.dumps({"Assets": [{
        "PackageId": updates.APP_ID, "Version": "0.2.0", "Type": "Full",
        "FileName": filename, "SHA256": sha256(package).hexdigest(), "Size": len(package),
    }]}).encode()
    paths = []

    def respond(request):
        path = request.url.path
        paths.append(path)
        if failure == "offline":
            raise httpx.ConnectError("offline", request=request)
        if path.endswith(updates.FEED):
            return httpx.Response(200, content=feed)
        if path.endswith(updates.SIGNATURE):
            assert signed
            if failure == "missing-signature":
                return httpx.Response(404)
            return httpx.Response(200, content=key.sign(feed if failure != "signature" else b"wrong"))
        assert path.endswith(f"/download/v0.2.0/{filename}")
        return httpx.Response(200, content=package if failure != "package" else b"x" * len(package))

    monkeypatch.setattr(updates, "release_client", lambda: httpx.Client(transport=httpx.MockTransport(respond)))
    release = updates.check_update("0.2.0" if failure == "current" else "0.1.0")
    assert paths[-1].endswith(updates.SIGNATURE if signed else updates.FEED)
    if failure in ("offline", "signature", "missing-signature", "current"):
        assert release is None
        assert not list(tmp_path.iterdir())
        return

    cancel = Event()
    progress = []

    def report(received):
        progress.append(received)
        if failure == "cancelled":
            cancel.set()

    assert updates.stage_update(tmp_path, release, cancel, report) is (failure is None)
    assert progress == [len(package)]
    if failure is None:
        assert (tmp_path / filename).read_bytes() == package
        assert (tmp_path / updates.FEED).read_bytes() == feed
        assert (tmp_path / updates.SIGNATURE).exists() == signed
    else:
        assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(("automatic", "manual_version", "modified", "applied"), [
    (True, None, False, True), (False, None, False, False),
    (False, "0.2.0", False, True), (False, "0.3.0", False, False), (True, None, True, False),
])
def test_apply_staged_requires_consent_and_matching_package(
    tmp_path, monkeypatch, automatic, manual_version, modified, applied,
):
    package = b"package"
    filename = f"{updates.APP_ID}-0.2.0-full.nupkg"
    (tmp_path / filename).write_bytes(b"x" * len(package) if modified else package)
    (tmp_path / updates.FEED).write_text(json.dumps({"Assets": [{
        "PackageId": updates.APP_ID, "Version": "0.2.0", "Type": "Full",
        "FileName": filename, "SHA256": sha256(package).hexdigest(), "Size": len(package),
    }]}))
    update = SimpleNamespace(TargetFullRelease=SimpleNamespace(Version="0.2.0"))
    calls = []
    manager = SimpleNamespace(
        check_for_updates=lambda: update,
        download_updates=lambda asset: calls.append(("download", asset)),
        wait_exit_then_apply_updates=lambda asset, **_: calls.append(("restart", asset)),
    )
    monkeypatch.setattr(updates.velopack, "UpdateManager", lambda _: manager)
    assert updates.apply_staged(tmp_path, "0.1.0", automatic=automatic, version_to_apply=manual_version) is applied
    assert calls == ([("download", update), ("restart", update)] if applied else [])
    assert (tmp_path / filename).exists() is not applied


@pytest.mark.parametrize("redirect", ["http://github.com/update", "https://example.com/update"])
def test_update_redirect_must_stay_on_trusted_https_hosts(monkeypatch, redirect):
    def respond(request):
        assert request.url.host == "github.com"
        return httpx.Response(302, headers={"Location": redirect})

    client = httpx.Client
    monkeypatch.setattr(updates.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(respond), **kw))
    assert updates.check_update("0.1.0") is None
