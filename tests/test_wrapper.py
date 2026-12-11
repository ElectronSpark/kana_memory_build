"""Self-checks for kana_memory_build wrapper configuration, hygiene, and identity contracts."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import build as wrapper  # noqa: E402


def test_release_defaults_are_valid():
    defaults = wrapper.load_release_defaults()
    assert isinstance(defaults["library_version"], str)
    assert len(defaults["library_version"].split(".")) == 2
    assert defaults["edition"] >= 1


def test_default_build_identity_passes_upstream_contract():
    app_repo, _corelib_repo = wrapper.resolve_repos()
    ident = wrapper._load_app_identity(app_repo, wrapper.DEFAULT_IDENTITY_FILE)
    assert ident["package_id"] == "org.kanamemory.full.kanamemory"
    assert ident["apk_name"].startswith("KanaMemory-")
    assert ident["apk_name"].endswith(".debug.apk")


def test_check_repo_passes_cleanly():
    result = wrapper.check_repo()
    assert result["status"] == "OK"
    assert result["checked_files"] >= 10
    assert result["identity_bundle"] == "org.kanamemory.full"


def test_ensure_outside_app_repo_rejects_internal_paths(tmp_path):
    fake_app = tmp_path / "Kana_memory"
    fake_app.mkdir()
    inside = fake_app / "config/id.json"
    outside = tmp_path / "outside/id.json"
    with pytest.raises(ValueError, match="outside"):
        wrapper._ensure_outside_app_repo(inside, fake_app, "IdentityFile")
    wrapper._ensure_outside_app_repo(outside, fake_app, "IdentityFile")


def test_sha256_sidecar_validation(tmp_path):
    sample = tmp_path / "sample.bin"
    sample.write_bytes(b"kanamemory-test-payload")
    digest = wrapper.sha256_file(sample)
    sidecar = tmp_path / "sample.bin.sha256.txt"
    sidecar.write_text(f"{digest}  sample.bin\n", encoding="utf-8")
    assert wrapper._verify_sha256_sidecar(sample) == digest

    sidecar.write_text("0" * 64 + "  sample.bin\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        wrapper._verify_sha256_sidecar(sample)


def test_gitmodules_uses_only_public_https_urls():
    gitmodules = (ROOT / ".gitmodules").read_text(encoding="utf-8")
    assert "https://github.com/ElectronSpark/Kana_memory.git" in gitmodules
    assert "https://github.com/ElectronSpark/kana_memory_corelib.git" in gitmodules
    assert "file://" not in gitmodules


def test_build_identity_file_schema_exact():
    data = json.loads(wrapper.DEFAULT_IDENTITY_FILE.read_text(encoding="utf-8"))
    assert set(data) == {"format", "profile", "bundle", "formal_name"}
    assert data["format"] == "kanamemory-build-identity-v1"
    assert data["profile"] == "personal"
    assert data["bundle"] != "org.example.demo"
