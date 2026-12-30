"""Offline render smoke test. No Gradle, SDK, git or real teaching data.

python -I -B test_stage_android.py --app APP_REPO --identity IDENTITY_JSON \
    --template EXTRACTED_TEMPLATE --scratch EMPTY_PARENT_OUTSIDE_REPOS
"""
import argparse
from contextlib import closing
import json
from pathlib import Path
import runpy
import sqlite3
import sys
import tempfile
from unittest import TestCase
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stage_android as stage


def smoke(app: Path, identity: Path, template: Path, base: Path) -> None:
    check = TestCase()
    tools = runpy.run_path(str(app / "tools/build_environment.py"))
    contract = tools["declarations"](app)
    inputs = base / "fixture"
    inputs.mkdir()
    for name in (*stage.DATABASES, "bundled_library.json"):
        (inputs / name).write_bytes(name.encode())
    policy = {"personal_audio_included": False, "contains_audio_without_public_redistribution_clearance": False}
    with closing(sqlite3.connect(inputs / "content.sqlite3")) as db:
        db.execute("CREATE TABLE metadata (key, value)")
        db.execute("INSERT INTO metadata VALUES ('audio_policy', ?)", (json.dumps(policy),))
        db.commit()
    out = base / "work"
    source = out / "app"
    defaults = stage._checked_template(template)
    ident = stage._copy_source(app, identity, source)
    with check.assertRaises(FileExistsError):
        stage.stage(app, inputs, identity, template, out)
    project = stage._render(template, defaults, out, ident, contract["host"]["python"])
    reference = source / "src/kanamemory/resources"
    stage._copy_resources(inputs, reference)
    for index in stage.INDICES:
        (reference / index).write_bytes(index.encode())
    stage._populate(app, source, project)
    check.assertEqual(tools["android_errors"](project, contract), [])
    main = project / "app/src/main"
    py = main / "python"
    manifest = ET.parse(main / "AndroidManifest.xml")
    application, = manifest.findall("./application")
    ns = stage.NS
    check.assertEqual(application.get(ns + "name"), "org.example.kanamemory.KanaApplication")
    check.assertEqual(application.get(ns + "allowBackup"), "false")
    check.assertEqual(application.find("provider").get(ns + "authorities"), ident["package_id"] + ".fileprovider")
    activities = {node.get(ns + "name"): node for node in application.findall("activity")}
    launcher = activities["org.beeware.android.MainActivity"]
    check.assertEqual(launcher.get(ns + "launchMode"), "singleTask")
    check.assertIn("assetsPaths", launcher.get(ns + "configChanges").split("|"))
    check.assertEqual(len(launcher.findall("intent-filter")), 5)
    check.assertIn("org.example.kanamemory.KanaTextShareActivity", activities)
    check.assertEqual(len(list((main / "res").rglob("*.png"))), 20)
    check.assertEqual(len(list(py.glob("*.dist-info/*"))), 4)
    check.assertFalse((py / "README").exists())
    audit = runpy.run_path(str(app / "environment/verify_distribution_apk.py"))
    for path, wanted in audit["expected_metadata"](source, ident).items():
        check.assertEqual((py / path).read_bytes().replace(b"\r\n", b"\n"), wanted)
    assets = main / "assets/kanamemory"
    index = json.loads((assets / "index.json").read_text("utf-8"))
    check.assertEqual(set(index), set(stage.DATABASES))
    for name in stage.DATABASES:
        check.assertEqual((assets / name).read_bytes(), (inputs / name).read_bytes())
        check.assertEqual(stage._digest(assets / name).hex(), index[name])
        check.assertFalse((py / "kanamemory/resources" / name).exists())
    for name in (*stage.INDICES, "content.sqlite3"):
        check.assertEqual((py / "kanamemory/resources" / name).read_bytes(), (reference / name).read_bytes())
    (inputs / stage.INDICES[0]).write_bytes(b"stale")
    with check.assertRaisesRegex(ValueError, "Unexpected generated"):
        stage._copy_resources(inputs, base / "stale")
    with closing(sqlite3.connect(inputs / "content.sqlite3")) as db:
        policy["personal_audio_included"] = True
        db.execute("UPDATE metadata SET value=?", (json.dumps(policy),))
        db.commit()
    with check.assertRaisesRegex(ValueError, "audio policy"):
        stage._copy_resources(inputs, base / "private")
    print("Offline template, metadata, native and resource placement smoke test passed",
          f"({len(list(py.rglob('*.py')))} Python modules, synthetic databases and indexes).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("app", "identity", "template", "scratch"):
        parser.add_argument("--" + key, required=True, type=Path)
    args = parser.parse_args()
    scratch = args.scratch.resolve(strict=True)
    if scratch.is_relative_to(args.app.resolve().parent):
        parser.error("Use scratch space outside source repositories")
    with tempfile.TemporaryDirectory(dir=scratch) as path:
        tempfile.tempdir = path
        smoke(args.app.resolve(), args.identity.resolve(), args.template.resolve(), Path(path))
