"""One command that checks the three sibling repositories together.

  python -B -X utf8 verify.py                  daily check: structure and all product tests
  python -B -X utf8 verify.py --full           plus the offline core build and deep validation
  python -B -X utf8 verify.py --release        --full, and requires clean trees at the west.yml commits

Writes one new verify-* directory below the build root and deletes only the packages it built there itself, after
they pass. Never signs, installs or publishes.
Exit code 0 means every requested step passed.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BUILDER = Path(__file__).resolve().parent
ROOTS = {"app": BUILDER.parent / "app", "builder": BUILDER, "corelib": BUILDER.parent / "corelib"}
BASELINE = BUILDER / "config" / "verify-baseline.json"
PY = [sys.executable, "-B", "-X", "utf8"]
DELETE = "import os,shutil,sys; shutil.rmtree(sys.argv[1], onexc=lambda f,p,e: (os.chmod(p, 0o600), f(p)))"


def environment():
    kept = {key: value for key, value in os.environ.items() if key not in ("PYTHONPATH", "PYTHONHOME")}
    backend = {} if os.name == "nt" else {"TOGA_BACKEND": "toga_dummy"}
    return {**backend, **kept, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1"}


def git(repo, *args):
    done = subprocess.run(["git", "--no-optional-locks", "-C", str(ROOTS[repo]), *args],
                          capture_output=True, text=True, encoding="utf-8", timeout=300)
    if done.returncode:
        raise RuntimeError(done.stderr.strip() or f"git failed in {repo}")
    return done.stdout.strip()


def layout(allowed):
    """Top-level names that do not belong in a repository, and ignored leftovers Git would never mention."""
    wrong, hidden = [], []
    for repo, root in ROOTS.items():
        known = set(allowed[repo])
        visible = git(repo, "-c", "core.quotepath=false", "ls-files", "--cached", "--others", "--exclude-standard")
        names = {line.split("/", 1)[0] for line in visible.splitlines()}
        wrong += [f"{repo}/{name}" for name in sorted(names - known)]
        present = {item.name for item in root.iterdir()} - {".git", "__pycache__", ".pytest_cache", ".ruff_cache"}
        hidden += [f"{repo}/{name}" for name in sorted(present - known - names)]
    return wrong, hidden


def sources():
    """Record what is being checked, and every reason it could not be released as is."""
    pins = {p["name"]: p["revision"] for p in
            json.loads((BUILDER / "west.yml").read_text(encoding="utf-8"))["manifest"]["projects"]}
    heads, reasons = {}, []
    for repo in ROOTS:
        heads[repo] = git(repo, "rev-parse", "HEAD")
        if repo in pins and heads[repo] != pins[repo]:
            reasons.append(f"{repo} 在 {heads[repo][:9]}，west.yml 锁定 {pins[repo][:9]}")
        if git(repo, "status", "--porcelain"):
            reasons.append(f"{repo} 有未提交改动")
    return heads, reasons


def run(name, command, cwd, log_dir, timeout, floor=None):
    log, started = log_dir / f"{name}.log", time.monotonic()
    try:
        with log.open("w", encoding="utf-8") as out:
            code = subprocess.run(command, cwd=cwd, stdout=out, stderr=subprocess.STDOUT,
                                  env=environment(), timeout=timeout).returncode
        detail = f"退出码 {code}" if code else ""
    except subprocess.TimeoutExpired:
        code, detail = 1, f"超过 {timeout} 秒"
    if floor is not None and code == 0:
        text = log.read_text(encoding="utf-8", errors="replace")
        found = re.search(r"(\d+) passed", text)
        count = int(found.group(1)) if found else 0
        detail = f"{count} 个测试"
        if count < floor:
            code, detail = 1, f"只运行了 {count} 个测试，下限 {floor}。测试被删除，或没有被发现"
    return {"step": name, "status": "FAIL" if code else "PASS", "detail": detail,
            "seconds": round(time.monotonic() - started, 1), "log": str(log)}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--release", action="store_true")
    parser.add_argument("--log-dir", type=Path, help="new or empty directory outside the repositories")
    args = parser.parse_args()
    for repo, root in ROOTS.items():
        if not root.is_dir():
            parser.error(f"缺少同级仓库 {repo}：{root}")
    base = Path(os.environ.get("KM_BUILD_ROOT") or BUILDER.parent.parent / "KanaMemory-Build").resolve()
    if any(path.resolve().is_relative_to(root.resolve()) for path in (base, args.log_dir or base) for root in ROOTS.values()):
        parser.error("KM_BUILD_ROOT 和 --log-dir 必须在三个仓库之外")
    base.mkdir(parents=True, exist_ok=True)
    own = Path(tempfile.mkdtemp(prefix=time.strftime("verify-%Y%m%d-%H%M%S-"), dir=base))
    log_dir = (args.log_dir or own).resolve()
    log_dir.mkdir(parents=True, exist_ok=True)
    if any(log_dir.iterdir()):
        parser.error("--log-dir 必须是空目录")
    (own / "tmp").mkdir()
    os.environ.update(dict.fromkeys(("TEMP", "TMP", "TMPDIR"), str(own / "tmp")))   # nothing lands in the system folder

    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    floors = baseline["minimum_tests"]
    heads, reasons = sources()
    wrong, hidden = layout(baseline["top_level"])
    results = [{"step": "layout", "status": "FAIL" if wrong else "PASS", "seconds": 0, "log": "",
                "detail": "不该出现在仓库根目录：" + "、".join(wrong) if wrong else ""}]
    if args.release:
        results.append({"step": "release-sources", "status": "FAIL" if reasons else "PASS",
                        "detail": "；".join(reasons), "seconds": 0, "log": ""})

    pytest = [*PY, "-m", "pytest", "-q", "-p", "no:cacheprovider"]  # also collects unittest classes
    steps = [
        ("app-architecture", [*PY, "tools/check_architecture.py"], "app", 120, None),
        ("app-tests", [*pytest, "tests"], "app", 900, floors["app"]),
        ("corelib-tests", [*pytest, "tests"], "corelib", 300, floors["corelib"]),
        ("builder-tests", [*pytest, "tests"], "builder", 300, floors["builder"]),
        ("builder-hygiene", [*PY, "build.py", "check-repo"], "builder", 120, None),
    ]
    if args.full or args.release:
        steps.append(("core-build", [*PY, "build.py", "verify", "--resources-out", str(own / "core" / "resources"),
                                     "--dist-out", str(own / "core" / "dist")], "builder", 3600, None))
    for name, command, repo, timeout, floor in steps:
        results.append(run(name, command, ROOTS[repo], log_dir, timeout, floor))

    for repo, root in ROOTS.items():
        print(f"检查对象  {repo:<8} {heads[repo][:9]}  {root}")
    for item in results:
        print(f"{item['status']:4}  {item['step']:<18} {item['seconds']:>7}s  {item['detail']}")
        if item["status"] == "FAIL" and item["log"]:
            print(f"      日志：{item['log']}")
    if hidden:
        print("注意：这些内容被 Git 忽略，清理时会丢失。要留就移走，不要就删掉：" + "、".join(hidden))
    if reasons and not args.release:
        print("注意：当前源码不能作为发布候选。" + "；".join(reasons))
    passed = all(item["status"] == "PASS" for item in results)
    print("结果：" + ("PASS" if passed else "NOT PASSED") + "。不代表 Android 打包、真机或教学内容已验收。")
    (log_dir / "summary.json").write_text(json.dumps(
        {"passed": passed, "release_mode": args.release, "heads": heads, "release_blockers": reasons,
         "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    if passed:
        for part in ("core", "tmp"):   # Git objects are read-only on Windows; anything left is moved away by tidy
            subprocess.run([*PY, "-c", DELETE, str(own / part)], stderr=subprocess.DEVNULL)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
