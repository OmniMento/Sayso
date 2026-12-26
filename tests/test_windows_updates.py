from hashlib import sha256
import json
from threading import Event
from types import SimpleNamespace

import httpx
import pytest

pytest.importorskip("velopack")
pytest.importorskip("cryptography")

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from voice_input import windows_updates as updates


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
