#!/bin/bash
# Run from an empty disposable root containing only src/ and public/.
set -euo pipefail
umask 077
test "$PWD" != "/" && test -x "$JAVA_HOME/bin/javac"
case "$PWD" in *" "*) echo 'Use a path without spaces'; exit 1;; esac
test -f src/builder/clean/public.lock.json
test -f public/python.tgz
for item in gradle home gradle-home tmp out sdk template python android result; do
  test ! -e "$item" && test ! -L "$item" || { echo "Refusing previous workspace: $item"; exit 1; }
done
mkdir home tmp result
export HOME="$PWD/home" TMPDIR="$PWD/tmp" GRADLE_USER_HOME="$PWD/gradle-home" KM_BUILD_ROOT="$PWD/out"
export ANDROID_HOME="$PWD/sdk" ANDROID_SDK_ROOT="$PWD/sdk" ANDROID_USER_HOME="$HOME/.android"
export KANA_BUILD_PYTHON="$PWD/python/bin/python3" KM_MAVEN="$PWD/public/maven"
export PATH="$JAVA_HOME/bin:$PWD/python/bin:$PWD/gradle/bin:/usr/bin:/bin"
export LANG=C.UTF-8 LC_ALL=C.UTF-8 PYTHONNOUSERSITE=1 PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
export USER=builder LOGNAME=builder GIT_PYTHON_REFRESH=quiet PIP_CONFIG_FILE=/dev/null PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_INDEX=1 PIP_NO_CACHE_DIR=1
export JAVA_TOOL_OPTIONS="-Duser.home=$HOME -Djava.io.tmpdir=$TMPDIR -XX:ActiveProcessorCount=3"
unset GRADLE_OPTS JAVA_OPTS PYTHONPATH PYTHONHOME
# Checked before starting the new interpreter.
echo "f326b7a386bf22def82e55dc3b95d2bef8b7c938b4c98ec32dd65433e7720b50  public/python.tgz" | sha256sum -c -
tar -xzf public/python.tgz
PY=("$KANA_BUILD_PYTHON" -I -B -X utf8)
"${PY[@]}" src/builder/clean/public_inputs.py --verify public
"${PY[@]}" src/builder/clean/install_tools.py public
"${PY[@]}" -m pip --isolated install --disable-pip-version-check --no-cache-dir --no-index --find-links="$PWD/public/wheels" briefcase fsrs cookiecutter pillow jsonschema cryptography tzdata >tmp/packages.log
"${PY[@]}" -m pip --disable-pip-version-check check
java -version
"${PY[@]}" src/builder/clean/assemble.py
du -sk .
