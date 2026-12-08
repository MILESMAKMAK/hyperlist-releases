"""Release-side orchestration. Private subprocess output never reaches the Actions log."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib

REPO = "MILESMAKMAK/hyperlist-releases"
REMOTE = "https://github.com/MILESMAKMAK/agent-matrix.git"
VERSION = r"[0-9]+\.[0-9]+\.[0-9]+"
BRANCH = rf"(?:main|release-{VERSION})"
SHA = r"[0-9a-f]{40}"
BASE = Path(os.environ["RUNNER_TEMP"]) / "hyperlist-release"
SOURCE = BASE / "source"
DIST = SOURCE / "dist"
PYTHON = sys.executable
QA = BASE / "acceptance"
QA_COMMIT = "a2bf1897839902273a5d5a456babcafc39a31bf0"
UI_STAGES = ("guide_defaults", "guide_review", "source_deferral", "tencent_qr", "account_switch", "installed_ui")


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def mask(value):
    escaped = value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print("::add-mask::" + escaped, flush=True)


def report_unit_failures(output):
    # unittest formats these headings for failures/errors. Only emit a fixed result and a test code.
    for heading in re.finditer(rb"^(FAIL|ERROR): ([^\r\n]+)$", output.replace(b"\r\n", b"\n"), re.MULTILINE):
        case_id = hashlib.sha256(heading[2]).hexdigest()[:16]
        print("Unit check", case_id, "FAIL" if heading[1] == b"FAIL" else "ERROR", flush=True)


def run(label, argv, *, cwd=None, extra=None, capture=False, ui_receipt=False, unit_receipt=False):
    # Child processes get neither Actions workflow command files nor credentials for other stages.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("ACTIONS_", "GITHUB_", "GH_", "GIT_TRACE", "GIT_CONFIG_"))
           and k not in {"SOURCE_READ_TOKEN", "HYPERLIST_GOOGLE_DESKTOP_CLIENT_JSON", "HYPERLIST_GOOGLE_DESKTOP_CLIENT_FILE"}}
    env.update(PIP_NO_CACHE_DIR="1", GIT_TERMINAL_PROMPT="0")
    env.update(extra or {})
    proc = subprocess.run(argv, cwd=cwd or SOURCE, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE if capture or ui_receipt else subprocess.DEVNULL, stderr=subprocess.PIPE if unit_receipt else subprocess.DEVNULL)
    if unit_receipt and proc.returncode:
        report_unit_failures(proc.stderr)
    if ui_receipt:
        lines = proc.stdout.decode("utf-8", errors="replace").splitlines()
        for stage in UI_STAGES:
            passed = lines.count(stage + " PASS") == 1
            print(stage, "PASS" if passed else "UNVERIFIED", flush=True)
        if proc.returncode:
            for line in lines:
                diagnostic = r"QR state links=[01]{4} dom=(?:absent|collapsed|form|panel) polls=[0-9]{1,3} reply=(?:none|unreadable|error|busy|authenticated|ended) url=(?:absent|other|official)"
                if re.fullmatch(r"UI check [a-f0-9]{16} FAIL", line) or re.fullmatch(diagnostic, line):
                    print(line, flush=True)
        require(lines == [stage + " PASS" for stage in UI_STAGES], "Installed UI acceptance incomplete.")
    require(proc.returncode == 0, f"{label} failed (exit {proc.returncode}).")
    return proc.stdout.decode("utf-8-sig").strip() if capture else None


def resolve(ref, refs):
    require(re.fullmatch(SHA, ref) or re.fullmatch(BRANCH, ref),
            "Use main, a numbered release branch, or its full commit SHA.")
    for line in refs.splitlines():
        commit, _, head = line.partition("\t")
        name = head.removeprefix("refs/heads/")
        if (head.startswith("refs/heads/") and re.fullmatch(BRANCH, name)
                and re.fullmatch(SHA, commit) and ref in (commit, name)):
            return commit
    raise SystemExit("Source ref is not the current tip of an allowed branch.")


def fetch():
    token = os.environ.get("SOURCE_READ_TOKEN", "")
    require(token, "Set SOURCE_READ_TOKEN in the windows-release environment.")
    encoded = base64.b64encode(("x-access-token:" + token).encode()).decode()
    mask(encoded)
    auth = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
            "GIT_CONFIG_VALUE_0": "Authorization: Basic " + encoded}
    SOURCE.mkdir(parents=True)
    refs = run("Read release refs", ["git", "ls-remote", "--heads", REMOTE, "main", "release-*"],
               extra=auth, capture=True)
    commit = resolve(os.environ["SOURCE_REF"], refs)
    run("Initialize source", ["git", "init", "--quiet"])
    run("Fetch release", ["git", "fetch", "--no-tags", "--depth=1", REMOTE, commit], extra=auth)
    run("Check out release", ["git", "-c", "advice.detachedHead=false", "checkout", "--quiet", "--detach", "FETCH_HEAD"])
    require(run("Read HEAD", ["git", "rev-parse", "HEAD"], capture=True) == commit, "Source SHA differs.")
    # Use a separately pinned private QA checkout. It is never copied into the installer.
    run("Fetch acceptance suite", ["git", "fetch", "--no-tags", "--depth=1", REMOTE, QA_COMMIT], extra=auth)
    run("Isolate acceptance suite", ["git", "worktree", "add", "--detach", QA, QA_COMMIT])
    require(run("Check acceptance identity", ["git", "rev-parse", "HEAD"], cwd=QA, capture=True) == QA_COMMIT,
            "Unexpected acceptance revision.")
    (BASE / "sha").write_text(commit, encoding="ascii")
    print("Verified source", commit)


def unit():
    suite = BASE / "unit-source"
    venv = BASE / "unit-env"
    run("Isolate unit checkout", ["git", "worktree", "add", "--detach", suite, "HEAD"])
    run("Create unit environment", [PYTHON, "-m", "venv", venv])
    scripts = venv / "Scripts"
    python = scripts / "python.exe"
    env = {"PATH": str(scripts) + os.pathsep + os.environ["PATH"], "VIRTUAL_ENV": str(venv)}
    run("Install unit dependencies", [python, "-m", "pip", "install", "-e", ".[windows]"], cwd=suite, extra=env)
    run("Python unit suite", [python, "-m", "unittest", "discover", "-s", "tests"], cwd=suite, extra=env, unit_receipt=True)


def powershell(label, script, *args, extra=None):
    run(label, ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(SOURCE / script), *args], extra=extra)


def build():
    raw = os.environ.get("HYPERLIST_GOOGLE_DESKTOP_CLIENT_JSON", "")
    require(raw, "Set HYPERLIST_GOOGLE_DESKTOP_CLIENT_JSON in the windows-release environment.")
    try:
        fields = json.loads(raw)["installed"]
        allowed = {k: fields[k] for k in ("client_id", "client_secret")}
        require(all(isinstance(v, str) and v.strip() for v in allowed.values()), "Invalid desktop registration.")
    except (TypeError, ValueError, KeyError):
        raise SystemExit("Invalid Google desktop registration.") from None
    for value in allowed.values():
        mask(value)
    with tempfile.TemporaryDirectory(dir=BASE) as tmp:
        registration = Path(tmp) / "registration.json"
        registration.write_text(json.dumps({"installed": allowed}), encoding="utf-8")
        powershell("Build and protect installer", "windows/build.ps1",
                   extra={"HYPERLIST_GOOGLE_DESKTOP_CLIENT_FILE": str(registration)})


def sha256(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def release_id():
    with (SOURCE / "pyproject.toml").open("rb") as f:
        version = tomllib.load(f)["project"]["version"]
    commit = (BASE / "sha").read_text(encoding="ascii")
    require(re.fullmatch(VERSION, version) and re.fullmatch(SHA, commit), "Invalid release identity.")
    return version, commit


def verify():
    version, commit = release_id()
    exe = DIST / f"Xinxiang-Setup-{version}.exe"
    require(exe.is_file() and not exe.is_symlink(), "Expected one versioned Windows installer.")
    digest = sha256(exe)
    powershell("Clean-data startup smoke", "windows/smoke.ps1")
    run("Silent install", [exe, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-",
                           "/MERGETASKS=!desktopicon,!autostart"])
    app = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Xinxiang"
    stamp = json.loads((app / "BUILD.json").read_text(encoding="utf-8-sig"))
    require((stamp.get("version"), stamp.get("commit"), stamp.get("arch")) == (version, commit, "x64"),
            "Installed BUILD.json identity differs.")
    # Same installed runtime and smoke gates as the source workflow. Stop the first-launch helper first.
    run("Stop installed background", ["pwsh", "-NoProfile", "-NonInteractive", "-Command",
        "$p = Join-Path $env:LOCALAPPDATA 'Programs/Xinxiang/python'; Get-CimInstance Win32_Process | "
        "Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($p + [IO.Path]::DirectorySeparatorChar, "
        "[StringComparison]::OrdinalIgnoreCase) -and $_.CommandLine -like '*agent_matrix*' } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"])
    run("Installed package protection", [app / "python/python.exe", "-I", "-X", "utf8", "tools/protect.py", "check", app])
    run("Installed runtime repair", [PYTHON, "windows/runtime_check_test.py", app])
    powershell("Installed startup and isolated login smoke", "windows/smoke.ps1", "-App", str(app))
    require(sha256(exe) == digest, "Installer changed after its validation.")
    out = BASE / "out"
    out.mkdir()
    asset = out / f"Xinxiang-Setup-{version}-x64.exe"
    shutil.copyfile(exe, asset)
    require(sha256(asset) == digest, "Staged installer digest differs.")
    asset.with_suffix(".exe.sha256").write_text(f"{digest}  {asset.name}\n", encoding="ascii")
    print("Verified installed version", version, "x64", commit, "bytes", asset.stat().st_size, "SHA-256", digest)


def installed_ui():
    _, commit = release_id()
    run("Prepare isolated UI dependencies", [PYTHON, "-m", "pip", "install", "./cloud",
        "playwright", "tzdata", "pillow", "zxing-cpp", "PyYAML"])
    run("Installed UI", [PYTHON, "-I", QA / "windows/installed_ui_receipt.py"], cwd=QA,
        extra={"GITHUB_SHA": commit}, ui_receipt=True)


def draft():
    version, commit = release_id()
    out = BASE / "out"
    asset = out / f"Xinxiang-Setup-{version}-x64.exe"
    checksum = asset.with_suffix(".exe.sha256")
    digest = sha256(asset)
    require(checksum.read_text(encoding="ascii").strip() == f"{digest}  {asset.name}", "Checksum differs.")
    auth = {"GH_TOKEN": os.environ["GH_TOKEN"]}
    tag = f"windows-{version}-{commit[:12]}-{os.environ['GITHUB_RUN_ID']}"
    # The tag belongs to the PUBLIC repository. Never push Git objects from the private source.
    run("Create new draft", ["gh", "release", "create", tag, str(asset), str(checksum),
        "--repo", REPO, "--draft", "--latest=false", "--target", os.environ["GITHUB_SHA"],
        "--title", f"Windows {version} x64", "--notes", f"Source commit {commit}. SHA-256 {digest}."],
        cwd=out, extra=auth)
    receipt = json.loads(run("Read draft assets", ["gh", "release", "view", tag, "-R", REPO,
        "--json", "isDraft,assets,url"], cwd=out, extra=auth, capture=True))
    wanted = {a.name: (a.stat().st_size, "sha256:" + sha256(a)) for a in (asset, checksum)}
    got = {a["name"]: (a["size"], a["digest"]) for a in receipt["assets"] if a["state"] == "uploaded"}
    require(receipt["isDraft"] and len(receipt["assets"]) == 2 and got == wanted, "Draft asset verification failed.")
    print("Verified draft:", receipt["url"])


if __name__ == "__main__":
    try:
        {"fetch": fetch, "unit": unit, "build": build, "verify": verify, "ui": installed_ui, "draft": draft}[sys.argv[1]]()
    except Exception:
        # Private file contents, external tool messages and tracebacks must not enter a public log.
        raise SystemExit("Release step could not finish. Inspect this stage in a private environment.") from None
