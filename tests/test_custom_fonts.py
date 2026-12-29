"""Regression tests for reading font options and local custom font storage."""

from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

from service.font_service import FontService
from service.preference_service import PreferenceService
from web.backend.app import create_app


def _fake_woff2(payload: bytes = b"dummy-font-bytes") -> bytes:
    return b"wOF2" + b"\x00\x01\x00\x00" + b"\x00" * 16 + payload


def test_preference_service_accepts_lxgw_wenkai_and_custom_font(tmp_path):
    service = PreferenceService(home=str(tmp_path))
    initial = service.get()
    assert initial["appearance"]["reading_font"] == "lxgw-wenkai"
    assert initial["appearance"]["custom_font_family"] == ""
    assert initial["appearance"]["custom_font_file"] == ""

    updated = service.patch(
        revision=initial["revision"],
        patch={"appearance": {"reading_font": "noto-serif"}},
        available_providers=set(),
        available_skills=set(),
    )
    assert updated["appearance"]["reading_font"] == "noto-serif"

    custom = service.patch(
        revision=updated["revision"],
        patch={
            "appearance": {
                "reading_font": "custom",
                "custom_font_family": "LXGW WenKai Mono",
                "custom_font_file": "deadbeef_demo.woff2",
            }
        },
        available_providers=set(),
        available_skills=set(),
    )
    assert custom["appearance"]["reading_font"] == "custom"
    assert custom["appearance"]["custom_font_family"] == "LXGW WenKai Mono"
    assert custom["appearance"]["custom_font_file"] == "deadbeef_demo.woff2"


def test_preference_service_migrates_legacy_jin_kai_and_rejects_new_writes(tmp_path):
    (tmp_path / "preferences.json").write_text(
        '{"schema_version": 4, "revision": 2, "appearance": {"reading_font": "jin-kai"}}',
        encoding="utf-8",
    )
    service = PreferenceService(home=str(tmp_path))
    loaded = service.get()
    assert loaded["appearance"]["reading_font"] == "lxgw-wenkai"

    with pytest.raises(ValueError, match="appearance.reading_font"):
        service.patch(
            revision=loaded["revision"],
            patch={"appearance": {"reading_font": "jin-kai"}},
            available_providers=set(),
            available_skills=set(),
        )


def test_font_service_save_list_resolve_delete_and_guards(tmp_path):
    service = FontService(home=str(tmp_path))
    assert service.list_fonts() == []

    saved = service.save_font("MyWenKai.woff2", _fake_woff2())
    assert saved["id"].endswith("_MyWenKai.woff2")
    assert saved["format"] == "woff2"
    assert saved["mime_type"] == "font/woff2"

    listed = service.list_fonts()
    assert len(listed) == 1
    assert listed[0]["id"] == saved["id"]

    path, mime = service.resolve_font_path(saved["id"])
    assert path.is_file()
    assert mime == "font/woff2"

    with pytest.raises(FileNotFoundError):
        service.resolve_font_path("../outside.woff2")
    with pytest.raises(ValueError):
        service.save_font("bad.exe", b"MZ\x90\x00" + b"\x00" * 16)
    with pytest.raises(ValueError):
        service.save_font("fake.woff2", b"NOTAFONT12345678")

    assert service.delete_font(saved["id"]) is True
    assert service.list_fonts() == []


def test_settings_font_endpoints_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path))
    app = create_app()
    client = TestClient(app)

    res = client.get("/api/settings/fonts")
    assert res.status_code == 200
    assert res.json()["fonts"] == []

    upload = client.post(
        "/api/settings/fonts",
        files={"file": ("DemoKai.woff2", _fake_woff2(b"abcdef"), "font/woff2")},
    )
    assert upload.status_code == 200
    font = upload.json()["font"]
    assert font["id"].endswith("_DemoKai.woff2")

    fetched = client.get(font["url"])
    assert fetched.status_code == 200
    assert fetched.headers["content-type"].startswith("font/woff2")
    assert fetched.content.startswith(b"wOF2")

    bad = client.post(
        "/api/settings/fonts",
        files={"file": ("broken.woff2", b"not-a-font-file-at-all", "font/woff2")},
    )
    assert bad.status_code == 422

    deleted = client.delete(f"/api/settings/fonts/{font['id']}")
    assert deleted.status_code == 200
    assert client.get(font["url"]).status_code == 404
