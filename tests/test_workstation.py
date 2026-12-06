"""Verify the workstation's bounded public surface without a Node build."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from machinarch.config import ResourceLimits
from machinarch.streaming.api import create_app
from machinarch.streaming.registry import Registry
from machinarch.streaming.workstation import Workstation

FILE = "index-A1B2C3D4.js"


def build(root: Path) -> Path:
    folder = root / "web"
    (folder / "assets").mkdir(parents=True)
    (folder / "index.html").write_text("<main>Workstation</main>", encoding="utf-8")
    (folder / "manifest.json").write_text(json.dumps([FILE]), encoding="utf-8")
    (folder / "assets" / FILE).write_text("export {};", encoding="utf-8")
    (folder / "assets/private.txt").write_text("private fixture", encoding="utf-8")
    return folder


@pytest.mark.parametrize("bad", ["../escape.js", "nested/index-A1B2C3D4.js", "unhashed.js"])
def test_workstation_rejects_noncanonical_manifest(tmp_path: Path, bad: str) -> None:
    folder = build(tmp_path)
    (folder / "manifest.json").write_text(json.dumps([bad]), encoding="utf-8")
    with pytest.raises(ValueError, match="inventory"):
        Workstation.load(folder)


def test_workstation_routes_preserve_host_origin_and_api_auth(tmp_path: Path) -> None:
    static = Workstation.load(build(tmp_path))
    assert static is not None
    assert not static.public("/workstation-assets/private.txt")
    limits = ResourceLimits(max_batch_rows=128, max_memory_mib=64, max_workers=1)
    token = "isolated-test-token"
    app = create_app(Registry(tmp_path, tmp_path, tmp_path), limits, token, workstation=static)

    async def check() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8765"
        ) as client:
            shell = await client.get("/operations")
            assert shell.status_code == 200
            assert token not in shell.text
            oversized = await client.request("GET", "/operations", content=b"x" * 8193)
            assert oversized.status_code == 413
            assert shell.headers["cache-control"] == "no-store"
            assert "frame-ancestors 'none'" in shell.headers["content-security-policy"]
            assert "unsafe-eval" not in shell.headers["content-security-policy"]
            asset = await client.get("/workstation-assets/" + FILE)
            assert asset.headers["content-type"].startswith("text/javascript")
            assert "immutable" in asset.headers["cache-control"]
            assert (await client.get("/workstation-assets/private.txt")).status_code == 404
            traversal = await client.get("/workstation-assets/%2e%2e%2fassets%2fprivate.txt")
            assert traversal.status_code == 404
            wrong_host = await client.get("/operations", headers={"host": "example.test"})
            wrong_origin = await client.get(
                "/operations", headers={"origin": "http://example.test"}
            )
            assert wrong_host.status_code == 421 and wrong_origin.status_code == 403
            assert (await client.get("/api/v1/info")).status_code == 401
            assert (await client.get("/api/v1/replay/sessions")).status_code == 401
            auth = {"authorization": "Bearer " + token}
            reply = await client.get("/api/v1/info", headers=auth)
            assert reply.json()["api_version"] == "1.0"
            assert len(reply.json()["channels"]) == 15
            bypass = await client.post("/operations", json={}, headers=auth)
            assert bypass.status_code == 403

    try:
        asyncio.run(check())
    finally:
        app.state.replay.worker.shutdown()
