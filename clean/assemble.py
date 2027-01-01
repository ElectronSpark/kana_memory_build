"""Build the content, then the application. Only a disposable Linux directory is writable."""
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import os
import runpy
import subprocess
import sys

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from stage_android import stage, INDICES

ROOT=Path.cwd()
APP=ROOT/"src/app"
BUILDER=ROOT/"src/builder"
IDENTITY=BUILDER/"config/build_identity.json"
TOOLS=ROOT/"sdk/build-tools/36.0.0"
RESULT=ROOT/"result"
PY=[sys.executable,"-I","-B","-X","utf8"]

def log(message):
    print(datetime.now(timezone.utc).isoformat(timespec="seconds"),message,flush=True)

def digest(file):
    with file.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()

def run(*args, **kwargs):
    subprocess.run(args,check=True,**kwargs)

def core():
    if (ROOT/"out").exists():
        raise FileExistsError("old content not permitted")
    log("rebuilding teaching, lexicon, annotations and core library from source")
    with (RESULT/"verified.json").open("xb") as report:
        run(*PY, BUILDER/"build.py","verify",stdout=report)
    v=json.loads((RESULT/"verified.json").read_bytes())
    if v["status"]!="VERIFIED" or v["distribution_authorized"] or digest(Path(v["pack_path"]))!=v["pack_sha256"]:
        raise RuntimeError("invalid core library")
    log("verified core "+v["version"]+" "+v["pack_sha256"])
    return v

def gradle(project, targets):
    args=(project/"app/requirements.txt").read_text().splitlines()
    locked=(APP/"environment/android-runtime.lock.txt").read_text().splitlines()
    if sorted(args)!=sorted(t for t in locked if t and not t.startswith("#")):
        raise ValueError("Android requirements do not match the lock")
    (project/"app/pip-options.txt").write_text("--no-index\n--no-cache-dir\n--find-links="+str(ROOT/"public/wheels")+"\n")
    if Path(os.environ["GRADLE_USER_HOME"]).exists() or (project/"app/build").exists():
        raise ValueError("Gradle must start clean")
    log("offline Gradle, empty user home, original published Maven artifacts")
    run(ROOT/"gradle/bin/gradle","--offline","--no-daemon","--no-build-cache","--rerun-tasks",
        "--max-workers=3","-Pkotlin.compiler.execution.strategy=in-process",
        "-Dorg.gradle.jvmargs=-Xmx4096m -Dfile.encoding=UTF-8 -XX:ActiveProcessorCount=3",
        "-I", HERE/"repositories.gradle","-p",project,*targets)

def verify(apk, v, staged):
    log("checking APK identity, source, database assets, alignment, signature and study dates")
    run(TOOLS/"zipalign","-c","-P","16","4",apk)
    run(TOOLS/"apksigner","verify",apk)
    run(*PY,APP/"tools/app_build_identity.py","verify-apk", APP/"app", "--apk",apk,"--aapt",TOOLS/"aapt",
        "--identity-file",IDENTITY,"--native-ui")
    with (ROOT/"tmp"/"source-check.log").open("wb") as out:
        run(*PY,APP/"environment/verify_distribution_apk.py","--profile","personal","--app-source",staged/"app",
            "--apk",apk,"--aapt",TOOLS/"aapt","--identity-file",IDENTITY,"--report",RESULT/"audit.json",stdout=out)
    audit=json.loads((RESULT/"audit.json").read_bytes())
    if not audit["passed"] or not audit["complete_application_inventory_checked"] or audit["apk_sha256"]!=digest(apk):
        raise RuntimeError("source / APK mismatch")
    run(*PY, APP/"tools/release_checks.py",apk)
    run(*PY, APP/"tests/check_apk_zones.py",apk,"--study-day")
    check_pair=runpy.run_path(str(APP/"tools/release_checks.py"))["check_pair"]
    algo=runpy.run_path(str(APP/"app/src/kanamemory/route_mix/params.py"))["ALGORITHM_VERSION"]
    pair=check_pair(audit,Path(v["pack_path"]),staged/"app/src/kanamemory/resources",
                    version=v["version"],build=v["build_number"],route_algorithm=algo)
    if pair["core_sha256"]!=v["pack_sha256"]:
        raise ValueError("core bytes changed")
    (RESULT/"pair.json").write_text(json.dumps(pair,indent=2)+"\n")
    log("matched APK and core: "+json.dumps(pair))
    dist=Path(v["dist_out"])
    for path in (apk,Path(v["pack_path"]),dist/"NOTICE.txt",dist/"chinese-audio-cantonese-ekho-source.zip"):
        to=RESULT/(v["apk_target_name"] if path==apk else path.name)
        if to.parent!=RESULT or to.exists() or not path.is_file():
            raise ValueError(path.name)
        # Keep the signed bytes, never the temporary signing key.
        os.link(path,to)
    with (RESULT/"SHA256SUMS").open("x") as sums:
        for path in sorted(RESULT.iterdir()):
            if path.name!="SHA256SUMS":
                print(digest(path)+"  "+path.name,file=sums)

def main():
    if HERE!=BUILDER/"clean" or sys.platform!="linux":
        raise ValueError("Run clean.sh inside a new extraction root")
    v=core()
    resources=Path(v["content_root"])
    staged=ROOT/"android"
    log("generating Android project, native bridge and study indexes")
    project=stage(APP,resources,IDENTITY,ROOT/"template",staged)
    inputs=staged/"app/src/kanamemory/resources"
    dbs=sorted(inputs.glob("*.sqlite3"))
    if len(dbs)!=6 or len(INDICES)!=7:
        raise ValueError("unexpected generated resources")
    files={p.name:digest(p) for p in dbs+[inputs/i for i in INDICES]}
    (RESULT/"resources.json").write_text(json.dumps(files,indent=2)+"\n")
    gradle(project,[":app:assembleDebug"])
    verify(project/"app/build/outputs/apk/debug/app-debug.apk",v,staged)
    log("clean build and offline verification complete")

if __name__=="__main__":
    main()
