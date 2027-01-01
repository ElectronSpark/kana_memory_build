"""Assemble a fresh full Android project from the app checkout and new resources.

No Gradle invocation, template checkout, SDK probe, user Cookiecutter config or
replay. The caller supplies the public template archive already extracted and
sets KANA_BUILD_PYTHON to this Python when invoking Gradle. The audit reference
is out/app. The Gradle project is out/gradle.
"""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import platform
import runpy
import shutil
import sqlite3
import subprocess
import sys
import tomllib
from types import SimpleNamespace
import xml.etree.ElementTree as ET


COMMIT = "32244ad8bd608cc451f05718d07f2e3429541333"
# SHA256 over sorted UTF-8 path + NUL + binary SHA256(file), restricted
# to cookiecutter.json and its rendering tree from the upstream commit.
TREE = "23a8bcf27c1bbbf7c5e01a3681886e19b5dc1f383c42171554850525dbab1caa"
INDICES = ("question_inventory.idx", "route_readiness.idx", "initial_route.idx",
           "reviewed_examples.idx", "retirements.idx", "word_sounds.idx", "course_review.idx")
DATABASES = ("teaching_content.sqlite3", "sentence_annotations.sqlite3")
NOTICES = ("licenses/tzdata/LICENSE", "licenses/tzdata/LICENSE_APACHE")
ANDROID = "http://schemas.android.com/apk/res/android"
NS = "{" + ANDROID + "}"
MODULE = "kanamemory"


def _digest(path: Path) -> bytes:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def _regular(path: Path) -> Path:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected an ordinary input file: {path}")
    return path


def _files(root: Path, *, skip=()):
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"Expected an ordinary input directory: {root}")
    for child in sorted(root.iterdir()):
        if child.name in skip:
            continue
        if child.is_symlink():
            raise ValueError(f"Unexpected link in build inputs: {child}")
        if child.is_dir():
            yield from _files(child, skip=skip)
        else:
            yield _regular(child)


def _copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(_regular(src), dst)


def _checked_template(template: Path) -> dict:
    data = template / "cookiecutter.json"
    members = [_regular(data), *_files(template / "{{ cookiecutter.format }}")]
    h = hashlib.sha256()
    for rel, path in sorted((p.relative_to(template).as_posix(), p) for p in members):
        h.update(rel.encode() + b"\0" + _digest(path))
    if h.hexdigest() != TREE:
        raise ValueError("BeeWare template content differs from commit " + COMMIT)
    return json.loads(data.read_text("utf-8"))


def _copy_source(app: Path, identity: Path, dest: Path) -> dict:
    tool = runpy.run_path(str(app / "tools/app_build_identity.py"))
    src = app / "app"
    tool["require_demo_edition"]((src / "pyproject.toml").read_text("utf-8"))
    expected = tool["load_identity"](src, identity)
    _copy(src / "pyproject.toml", dest / "pyproject.toml")
    package = src / "src" / MODULE
    for file in _files(package, skip=("resources", "__pycache__")):
        if file.suffix == ".py" or file.relative_to(package).as_posix() in NOTICES:
            _copy(file, dest / file.relative_to(src))
    for notice in NOTICES:
        _regular(dest / "src" / MODULE / notice)
    for icon in (src / "icons").glob("kanamemory-*.png"):
        _copy(icon, dest / "icons" / icon.name)
    tool["apply_identity"](dest, identity)
    if tool["load_identity"](dest) != expected:
        raise ValueError("Staged app identity differs from the build identity")
    return expected


def _copy_resources(inputs: Path, dest: Path) -> None:
    for name in ("content.sqlite3", "bundled_library.json", *DATABASES):
        _regular(inputs / name)
    with closing(sqlite3.connect((inputs / "content.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT value FROM metadata WHERE key='audio_policy'").fetchone()
        policy = json.loads(row[0]) if row else {}
        if (policy.get("personal_audio_included") is not False or
                policy.get("contains_audio_without_public_redistribution_clearance") is not False):
            raise ValueError("Full public build requires the open audio policy")
    for file in _files(inputs):
        rel = file.relative_to(inputs)
        if (file.name in INDICES or "__pycache__" in rel.parts
                or file.name.lower().endswith((".pyc", ".pyo", ".py", "-wal", "-shm", "-journal"))
                or file.match("chinese-qieyun-*.mp3")):
            raise ValueError(f"Unexpected generated or private input: {rel}")
        _copy(file, dest / rel)


def _inventory(app: Path, out: Path) -> None:
    src = out / "app/src"
    resources = src / MODULE / "resources"
    check = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from kanamemory.content_pack import bundled_stamp, validate_pack
resources = Path(sys.argv[2])
if validate_pack(resources / "teaching_content.sqlite3").get("profile") != "personal":
    raise ValueError("Expected the full teaching pack")
if bundled_stamp(resources) is None:
    raise ValueError("Bundled library stamp is missing or inconsistent")
"""
    tmp = out / "tmp"
    tmp.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("KANAMEMORY_")}
    env.update(TMPDIR=str(tmp), TEMP=str(tmp), TMP=str(tmp))
    python = [sys.executable, "-I", "-B", "-X", "utf8"]
    subprocess.run([*python, "-c", check, src, resources], check=True, cwd=out, env=env)
    subprocess.run([*python, app / "tools/build_question_inventory.py", resources],
                   check=True, cwd=out, env=env)
    for index in INDICES:
        if not _regular(resources / index).stat().st_size:
            raise ValueError(f"Empty Android inventory: {index}")


def _manifest(path: Path) -> None:
    """Native changes in app/environment/run_app.ps1 on a fresh template."""
    ET.register_namespace("android", ANDROID)
    tree = ET.parse(path)
    application, = tree.findall("./application")
    app_class = "org.example.kanamemory.KanaApplication"
    if application.get(NS + "name") not in (None, "", app_class):
        raise ValueError("Template declares another Application")
    for key, value in {"name": app_class, "allowBackup": "false", "fullBackupContent": "false",
                       "dataExtractionRules": "@xml/kana_data_extraction_rules"}.items():
        application.set(NS + key, value)
    main, = [a for a in application.findall("activity")
             if a.get(NS + "name") == "org.beeware.android.MainActivity"]
    changes = main.get(NS + "configChanges", "").split("|")
    changes.extend(("orientation", "screenSize", "screenLayout", "keyboardHidden", "assetsPaths"))
    main.set(NS + "configChanges", "|".join(dict.fromkeys(filter(None, changes))))
    main.set(NS + "launchMode", "singleTask")
    actions = [e.get(NS + "name") for e in main.findall("intent-filter/action")]
    if (actions.count("android.intent.action.VIEW") != 4 or
            actions.count("android.intent.action.MAIN") != 1 or
            not any(e.get(NS + "name") == "android.intent.action.TTS_SERVICE"
                    for e in tree.findall("./queries/intent/action"))):
        raise ValueError("Missing launcher, library filters or TTS service query")
    share_class = "org.example.kanamemory.KanaTextShareActivity"
    if any(a.get(NS + "name") == share_class for a in application.findall("activity")):
        raise ValueError("Unexpected share activity in fresh template")
    share = ET.SubElement(application, "activity", {
        NS + "name": share_class, NS + "exported": "true",
        NS + "theme": "@android:style/Theme.NoDisplay",
        NS + "excludeFromRecents": "true", NS + "taskAffinity": "",
    })
    intent = ET.SubElement(share, "intent-filter")
    ET.SubElement(intent, "action", {NS + "name": "android.intent.action.SEND"})
    ET.SubElement(intent, "category", {NS + "name": "android.intent.category.DEFAULT"})
    ET.SubElement(intent, "data", {NS + "mimeType": "text/plain"})
    tree.write(path, encoding="utf-8", xml_declaration=True)


def _render(template: Path, defaults: dict, out: Path, ident: dict, python_version: str) -> Path:
    # Call the local renderer directly. No automatic SDK, git, hooks or home cache.
    from briefcase import __version__ as briefcase_version
    from briefcase.commands.create import write_dist_info
    from briefcase.platforms.android.gradle import safe_formal_name
    from cookiecutter.generate import generate_files

    if briefcase_version != "0.4.5":
        raise ValueError("Expected Briefcase 0.4.5")
    source = out / "app"
    project = tomllib.loads((source / "pyproject.toml").read_text("utf-8"))["tool"]["briefcase"]
    cfg = project["app"][MODULE]
    android = cfg["android"]
    if android["template_branch"] != COMMIT or cfg["sources"] != ["src/kanamemory"]:
        raise ValueError("Unexpected Android template or app source")
    # Briefcase 0.4.5 GradleCreateCommand defaults for an app without custom permissions.
    if any("permission" in section or "feature" in section for section in (project, cfg, android)):
        raise ValueError("Review new Android permissions before changing the generated manifest")
    context = {**defaults, **{k: v for k, v in android.items() if k in defaults}}
    context.update(
        format="gradle", formal_name=cfg["formal_name"], safe_formal_name=safe_formal_name(cfg["formal_name"]),
        app_name=MODULE, module_name=MODULE, bundle=project["bundle"], package_name=project["bundle"],
        bundle_identifier=ident["package_id"], version=ident["version"], version_code=str(ident["build_number"]),
        python_version=python_version, ndk={"abi_filters": android["android_abis"]},
        build_gradle_dependencies={"implementation": android["build_gradle_dependencies"]},
        permissions={"android.permission.INTERNET": {}, "android.permission.ACCESS_NETWORK_STATE": {}},
        features={},
    )
    gradle = Path(generate_files(repo_dir=template, output_dir=out, context={"cookiecutter": context},
                                 accept_hooks=False, keep_project_on_failure=True))
    if gradle != out / "gradle":
        raise ValueError("Unexpected Android project location")
    (gradle / "gradlew").chmod(0o755)
    paths = tomllib.loads((gradle / "briefcase.toml").read_text("utf-8"))["paths"]
    for variant, sizes in paths["icon"].items():
        for size, target in sizes.items():
            _copy(source / f"{cfg['icon']}-{variant}-{size}.png", gradle / target)
    # The full app has no test packages or debugger. An empty extraction list
    # and pip options match GradleBuildCommand.update_app_metadata on this app.
    requirements = [*cfg["requires"], *android["requires"]]
    (gradle / paths["app_requirements_path"]).write_text("\n".join(requirements) + "\n", "utf-8")
    (gradle / paths["app_requirement_installer_args_path"]).write_text("\n", "utf-8")
    (gradle / paths["extract_packages_path"]).write_bytes(b"")
    main = gradle / "app/src/main"
    _manifest(main / "AndroidManifest.xml")
    python = gradle / paths["app_path"]
    # Replace the pinned template's placeholder only, never a previous project.
    (python / "README").unlink()
    values = SimpleNamespace(app_name=MODULE, module_name=MODULE, formal_name=cfg["formal_name"],
                             bundle_identifier=ident["package_id"], version=ident["version"],
                             url=project["url"], author=project["author"], author_email=project["author_email"],
                             description=cfg["description"])
    write_dist_info(values, python / f"{MODULE}-{ident['version']}.dist-info")
    return gradle


def _populate(app: Path, source: Path, gradle: Path) -> None:
    main = gradle / "app/src/main"
    native = app / "app/native"
    for folder, suffix in (("java/org", ".java"), ("kotlin/org/example/kanamemory", ".kt"), ("res/xml", ".xml")):
        for file in _files(native / folder):
            if file.suffix == suffix:
                _copy(file, main / file.relative_to(native))
    _regular(main / "java/org/example/kanamemory/KanaApplication.java")
    _regular(main / "java/org/example/kanamemory/KanaTextShareActivity.java")
    _regular(main / "res/xml/kana_data_extraction_rules.xml")
    package = source / "src" / MODULE
    assets = main / "assets" / MODULE
    for file in _files(package):
        rel = file.relative_to(package)
        if rel.as_posix() not in {"resources/" + name for name in DATABASES}:
            _copy(file, main / "python" / MODULE / rel)
    hashes = {}
    for name in DATABASES:
        db = package / "resources" / name
        _copy(db, assets / name)
        digest = _digest(db)
        if _digest(assets / name) != digest:
            raise ValueError(f"Android database asset digest mismatch: {name}")
        hashes[name] = digest.hex()
    (assets / "index.json").write_text(json.dumps(hashes, separators=(",", ":")), "utf-8")


def stage(app: Path, resources: Path, identity: Path, template: Path, out: Path) -> Path:
    """Prepare out/app and return out/gradle. Pass the app repository root."""
    app, resources, identity, template = (Path(p).resolve(strict=True)
                                          for p in (app, resources, identity, template))
    if out.is_symlink():
        raise ValueError("Output must not be a link")
    out = out.resolve()
    if any(out.is_relative_to(p) or p.is_relative_to(out) for p in (app, resources, identity, template)):
        raise ValueError("Inputs and generated project must be separate")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise FileExistsError(f"Expected a fresh, empty output: {out}")
    environment = runpy.run_path(str(app / "tools/build_environment.py"))
    contract = environment["declarations"](app)
    version = platform.python_version()
    if version != contract["host"]["python"]:
        raise ValueError("Use the app's declared Python " + contract["host"]["python"])
    defaults = _checked_template(template)
    out.mkdir(parents=True, exist_ok=True)
    ident = _copy_source(app, identity, out / "app")
    gradle = _render(template, defaults, out, ident, version)
    _copy_resources(resources, out / "app/src" / MODULE / "resources")
    _inventory(app, out)
    _populate(app, out / "app", gradle)
    runpy.run_path(str(app / "tools/app_build_identity.py"))["sync_gradle"](gradle / "app/build.gradle", ident)
    errors = environment["android_errors"](gradle, contract)
    if errors:
        raise ValueError("\n".join(errors))
    return gradle
