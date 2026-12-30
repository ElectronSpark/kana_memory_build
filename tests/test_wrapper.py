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


def test_uses_only_the_two_sibling_projects():
    manifest = json.loads((ROOT / "west.yml").read_text(encoding="utf-8"))["manifest"]
    assert manifest["self"] == {"path": "builder"}
    assert {p["name"]: p["path"] for p in manifest["projects"]} == {"app":"app", "corelib":"corelib"}
    for p in manifest["projects"]:
        assert p["url"] == "../" + p["name"] and len(p["revision"]) == 40
    assert not (ROOT / ".gitmodules").exists()


def test_no_fallback(tmp_path):
    with pytest.raises(ValueError, match="sibling"):
        wrapper.resolve_repos(tmp_path, None)
    with pytest.raises(ValueError, match="sibling"):
        wrapper.resolve_repos(None, tmp_path)


def test_external_runs(tmp_path, monkeypatch):
    monkeypatch.setenv("KM_BUILD_ROOT", str(tmp_path))
    a, b = wrapper.outputs(None, None)
    assert a.parent == b.parent and a.parent.parent == tmp_path and not a.exists() and not b.exists()
    a.mkdir()
    (a / "keep").write_text("untouched")
    for pair in [(a,b), (b,b), (b,b/"inside"), (ROOT/"resources",b)]:
        with pytest.raises(ValueError):
            wrapper.outputs(*pair)
    assert (a / "keep").read_text() == "untouched"
    monkeypatch.setenv("KM_BUILD_ROOT", str(ROOT/"build"))
    with pytest.raises(ValueError):
        wrapper.outputs(None,None)


@pytest.mark.parametrize("bad",["0","-2","0.4","abc",""])
def test_bad_edition_reports_input_and_default(bad):
    with pytest.raises(wrapper.argparse.ArgumentTypeError) as failure:
        wrapper.parse_edition(bad)
    assert repr(bad) in str(failure.value)
    assert str(wrapper.load_release_defaults()["edition"]) in str(failure.value)


def test_valid_edition():
    assert wrapper.parse_edition("2") == 2
    assert wrapper.parse_edition("000000000000002") == 2


def test_no_outputs_in_another_checkout(tmp_path, monkeypatch):
    checkout = tmp_path / "checkout"
    (checkout / ".git").mkdir(parents=True)
    monkeypatch.setenv("KM_BUILD_ROOT", str(tmp_path))
    with pytest.raises(ValueError):
        wrapper.outputs(checkout / "resources", tmp_path / "dist")
    monkeypatch.setenv("KM_BUILD_ROOT", str(checkout / "output"))
    with pytest.raises(ValueError):
        wrapper.outputs(None, None)
    assert not (checkout / "output").exists()
    assert not (checkout / "resources").exists()


def test_build_identity_file_schema_exact():
    data = json.loads(wrapper.DEFAULT_IDENTITY_FILE.read_text(encoding="utf-8"))
    assert set(data) == {"format", "profile", "bundle", "formal_name"}
    assert data["format"] == "kanamemory-build-identity-v1"
    assert data["profile"] == "personal"
    assert data["bundle"] != "org.example.demo"
