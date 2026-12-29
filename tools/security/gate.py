"""Portable local and CI secret gate. Exit 0 PASS, 10 BLOCK, 20 ERROR."""

import argparse
import hashlib
import io
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import tomllib
import urllib.request
import zipfile
from pathlib import Path

VERSION = "8.30.1"
ASSETS = {
    "Linux": ("linux_x64.tar.gz", "551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb",
              "88f91962aa2f93ac6ab281d553b9e125f5197bbbce38f9f2437f7299c32e5509"),
    "Windows": ("windows_x64.zip", "d29144deff3a68aa93ced33dddf84b7fdc26070add4aa0f4513094c8332afc4e",
                "17157e2ee8b76fc8b1d8bee607a250e34b8a8023c8bc81822d4b5ee4d78fcb7c"),
}
RULES = {"title": "ORION Security Gate", "extend": {"useDefault": True}}
POLICY = Path(__file__).with_name("gitleaks.toml")
MAX_ARCHIVE = 64 * 1024 * 1024
MAX_EXPANDED = 128 * 1024 * 1024
MAX_FILES = 4096


class GateError(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise GateError("INVALID_ARGUMENT")


def demand(condition, reason):
    if not condition:
        raise GateError(reason)


def plain(path):
    """Check the original path before resolving it, including Windows junctions."""
    path = Path(os.path.abspath(path))
    demand(not str(path).startswith(("\\\\", "//")), "LOCAL_PATH_REQUIRED")
    for item in (path, *path.parents):
        info = item.lstat()
        demand(not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400,
               "LINK_OR_REPARSE_POINT")
    return path.resolve(strict=True)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def asset():
    system = platform.system()
    demand(system in ASSETS and platform.machine().lower() in {"amd64", "x86_64"}, "PLATFORM_UNSUPPORTED")
    return ASSETS[system]


def scanner_name():
    return "gitleaks.exe" if os.name == "nt" else "gitleaks"


def fetch_scanner(destination):
    suffix, expected_archive, expected_exe = asset()
    url = f"https://github.com/gitleaks/gitleaks/releases/download/v{VERSION}/gitleaks_{VERSION}_{suffix}"
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read(MAX_ARCHIVE + 1)
    demand(len(data) <= MAX_ARCHIVE and sha(data) == expected_archive, "SCANNER_ARCHIVE_INTEGRITY")
    if suffix.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            data = archive.read(scanner_name())
    else:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            member = archive.getmember(scanner_name())
            demand(member.isfile(), "SCANNER_ARCHIVE_INTEGRITY")
            with archive.extractfile(member) as stream:
                data = stream.read()
    demand(sha(data) == expected_exe, "SCANNER_INTEGRITY")
    with destination.open("xb") as stream:
        stream.write(data)
    destination.chmod(0o700)


def isolated_environment(git, scratch):
    env = {name: os.environ[name] for name in ("SystemRoot", "WINDIR") if name in os.environ}
    system_path = Path(env["SystemRoot"]) / "System32" if "SystemRoot" in env else Path("/usr/bin")
    env.update(PATH=os.pathsep.join((str(git.parent), str(system_path))), HOME=str(scratch),
               TEMP=str(scratch), TMP=str(scratch), TMPDIR=str(scratch), LC_ALL="C",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_ATTR_NOSYSTEM="1",
               GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0",
               GIT_TERMINAL_PROMPT="0", GIT_PROTOCOL_FROM_USER="0", GIT_CONFIG_COUNT="3",
               GIT_CONFIG_KEY_0="protocol.allow", GIT_CONFIG_VALUE_0="never",
               GIT_CONFIG_KEY_1="core.hooksPath", GIT_CONFIG_VALUE_1=os.devnull,
               GIT_CONFIG_KEY_2="core.fsmonitor", GIT_CONFIG_VALUE_2="false")
    return env


def process(args, *, env, cwd, timeout=180):
    return subprocess.run(args, env=env, cwd=cwd, capture_output=True, timeout=timeout)


def invoke_git(git, target, args, env, scratch):
    result = process([git, "--no-optional-locks", "-C", target, *args], env=env, cwd=scratch)
    demand(result.returncode == 0 and not result.stderr.strip(), "GIT_VALIDATION")
    return result.stdout.rstrip(b"\r\n")


SAFE_CONFIG = re.compile(
    r"(?:core\.(?:repositoryformatversion|bare|filemode|symlinks|ignorecase|logallrefupdates|precomposeunicode|hookspath)"
    r"|remote\..+\.(?:url|fetch|tagopt|mirror)|branch\..+\.(?:remote|merge)"
    r"|user\.(?:name|email)|commit\.gpgsign|gc\.auto|extensions\.objectformat)", re.I
)


def git_layout(target, mode):
    marker = target / ".git"
    if os.path.lexists(marker):
        gitdir = plain(marker)
        demand(gitdir.is_dir(), "GIT_LAYOUT")
    else:
        demand(mode == "history", "GIT_LAYOUT")
        gitdir = target
    config = gitdir / "config"
    demand(config.is_file() and (gitdir / "HEAD").is_file() and (gitdir / "objects").is_dir(), "GIT_LAYOUT")
    return gitdir


def raise_walk_error(error):
    raise error


def admit(git, target, gitdir, env, scratch, *, complete):
    def probe(*args):
        return invoke_git(git, target, args, env, scratch)
    config = plain(gitdir / "config")
    values = invoke_git(git, scratch, ["config", "--file", config, "--no-includes",
                                     "--null", "--name-only", "--list"], env, scratch)
    demand(all(SAFE_CONFIG.fullmatch(k) for k in values.decode("utf-8").split("\0") if k),
           "GIT_CONFIGURATION")
    for forbidden in ("shallow", "commondir", "config.worktree", "info/grafts",
                      "objects/info/alternates", "objects/info/http-alternates"):
        demand(not os.path.lexists(gitdir / forbidden), "GIT_INCOMPLETE_OR_REDIRECTED")
    demand(not any((gitdir / "objects/pack").glob("*.promisor")), "GIT_INCOMPLETE_OR_REDIRECTED")
    # Git metadata may be influenced by .git entries even if the worktree is clean.
    for parent, dirs, files in os.walk(gitdir, onerror=raise_walk_error):
        for name in dirs + files:
            entry = Path(parent) / name
            info = entry.lstat()
            demand(not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400,
                   "LINK_OR_REPARSE_POINT")
    bare = probe("rev-parse", "--is-bare-repository")
    demand(bare == (b"true" if gitdir == target else b"false"), "GIT_LAYOUT")
    demand(Path(os.fsdecode(probe("rev-parse", "--absolute-git-dir"))).resolve() == gitdir, "GIT_IDENTITY")
    if bare == b"false":
        demand(Path(os.fsdecode(probe("rev-parse", "--show-toplevel"))).resolve() == target, "GIT_IDENTITY")
    demand(not probe("for-each-ref", "--format=%(refname)", "refs/replace/"), "GIT_REPLACE_REFS")
    head = probe("rev-parse", "--verify", "HEAD^{commit}")
    if complete:
        demand(probe("rev-parse", "--is-shallow-repository") == b"false", "GIT_INCOMPLETE_OR_REDIRECTED")
        probe("fsck", "--full", "--strict", "--no-dangling", "--no-reflogs")
    return head, probe("for-each-ref", "--format=%(objectname) %(refname)"), sha(config.read_bytes())


def scanned_path(name):
    parts = name.rstrip("/").split("/")
    valid = all(part not in {"", ".", ".."} and not part.endswith((".", " "))
                and not re.search(r'[\\:<>|?*"\x00-\x1f]', part)
                and not re.fullmatch(r"(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])",
                                     part.split(".", 1)[0].rstrip(" ."), re.I)
                and part.casefold() not in {".git", ".gitleaksignore"} for part in parts)
    demand(valid, "UNSAFE_SCAN_PATH")
    return parts


def source_snapshot(git, target, env, scratch):
    gitdir = git_layout(target, "source")
    admit(git, target, gitdir, env, scratch, complete=False)
    raw = invoke_git(git, target, ["ls-files", "-z", "--cached", "--others", "--exclude-standard"], env, scratch)
    names = set(raw.decode("utf8").split("\0")) - {""}
    demand(names, "EMPTY_SOURCE")
    tree = scratch / "source"
    tree.mkdir()
    for name in sorted(names):
        relative = Path(*scanned_path(name))
        file = plain(target / relative)
        demand(file.is_relative_to(target) and file.is_file(), "SOURCE_FILE_INVALID")
        output = tree / relative
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("xb") as stream, file.open("rb") as original:
            shutil.copyfileobj(original, stream)
    return tree


def unpack(file, destination, kind):
    demand(file.stat().st_size <= MAX_ARCHIVE, "ARCHIVE_LIMIT")
    destination.mkdir()
    seen = set()
    total = 0
    with (zipfile.ZipFile(file) if kind == "wheel" else tarfile.open(file, "r:gz")) as archive:
        members = archive.infolist() if kind == "wheel" else archive
        for member in members:
            if kind == "wheel":
                name, size, directory = member.filename, member.file_size, member.is_dir()
                file_type = stat.S_IFMT(member.external_attr >> 16)
                demand((file_type in (0, stat.S_IFDIR) if directory else file_type in (0, stat.S_IFREG))
                       and not member.external_attr & 0x400, "UNSAFE_ARCHIVE_MEMBER")
            else:
                name, size, directory = member.name, member.size, member.isdir()
                demand(directory or member.isfile(), "UNSAFE_ARCHIVE_MEMBER")
            parts = scanned_path(name)
            key = "/".join(parts).casefold()
            total += size
            demand(key not in seen, "DUPLICATE_ARCHIVE_PATH")
            demand(0 <= size and total <= MAX_EXPANDED and len(seen) < MAX_FILES, "ARCHIVE_LIMIT")
            seen.add(key)
            path = destination.joinpath(*parts)
            if directory:
                path.mkdir(parents=True, exist_ok=True)
                continue
            demand(not re.search(r"\.(?:zip|whl|tgz|tar|gz|bz2|xz|7z|rar|jar)$", name, re.I),
                   "NESTED_ARCHIVE")
            path.parent.mkdir(parents=True, exist_ok=True)
            data = archive.open(member) if kind == "wheel" else archive.extractfile(member)
            with data, path.open("xb") as output:
                shutil.copyfileobj(data, output)
            demand(path.stat().st_size == size, "ARCHIVE_SIZE_MISMATCH")
    demand(any(p.is_file() for p in destination.rglob("*")), "EMPTY_ARCHIVE")


def distinct_json(pairs):
    result = {}
    for key, value in pairs:
        demand(key not in result, "REPORT_INVALID")
        result[key] = value
    return result


def read_report(report, exit_code, scope):
    demand(exit_code in (0, 10), "SCANNER_EXECUTION")
    demand(report.is_file(), "REPORT_MISSING")
    demand(report.stat().st_size <= MAX_ARCHIVE, "REPORT_LIMIT")
    try:
        raw = json.loads(report.read_text(encoding="utf8"), object_pairs_hook=distinct_json)
    except (ValueError, UnicodeError):
        raise GateError("REPORT_INVALID") from None
    demand(type(raw) is list, "REPORT_INVALID")
    demand((exit_code == 0) == (len(raw) == 0), "REPORT_INCONSISTENT")
    findings = []
    for item in raw:
        demand(type(item) is dict, "REPORT_INVALID")
        rule, line, end, commit = (item.get(k) for k in ("RuleID", "StartLine", "EndLine", "Commit"))
        demand(type(rule) is str and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,127}", rule)
               and type(line) is int and type(end) is int and 1 <= line <= end, "REPORT_INVALID")
        demand(item.get("Secret") == "REDACTED", "REPORT_UNREDACTED")
        demand(type(commit) is str, "REPORT_INVALID")
        demand(bool(re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", commit)) if scope == "history"
               else commit == "", "REPORT_INVALID")
        findings.append({"scope": scope, "rule": rule, "start_line": line, "end_line": end,
                         "commit": commit or None, "secret": "REDACTED"})
    return findings


def scan(scanner, config, target, scope, env, scratch):
    history = scope == "history"
    report = scratch / f"raw-{scope}.json"
    ignore = scratch / ".gitleaksignore"
    ignore.touch(exist_ok=True)
    args = [scanner, "git" if history else "dir", target, "--config", config,
            "--gitleaks-ignore-path", ignore, "--ignore-gitleaks-allow", "--redact=100",
            "--no-banner", "--log-level", "error", "--report-format", "json",
            "--report-path", report, "--exit-code", "10", "--timeout", "170"]
    if history:
        args.append("--log-opts=--all HEAD --full-history -m --text --no-ext-diff --no-textconv")
    result = process(args, env=env, cwd=scratch)
    demand(not result.stderr.strip() and not result.stdout.strip(), "SCANNER_DIAGNOSTIC")
    return read_report(report, result.returncode, scope)


def audit(options):
    target = plain(options.target)
    demand(target.is_dir(), "TARGET_INVALID")
    scanned_path(options.output.name)
    output = plain(options.output.parent) / options.output.name
    demand(not output.is_relative_to(target) and not os.path.lexists(output), "OUTPUT_UNSAFE")
    git_arg = options.git or shutil.which("git")
    demand(git_arg, "GIT_UNAVAILABLE")
    git = Path(git_arg).resolve(strict=True)
    demand(git.name.lower() in {"git", "git.exe"} and not git.is_relative_to(target), "GIT_EXECUTABLE")
    scanner_input = plain(options.scanner)
    demand(scanner_input.is_file() and scanner_input.stat().st_size <= MAX_ARCHIVE, "SCANNER_INTEGRITY")
    scanner_bytes = scanner_input.read_bytes()
    _, _, expected = asset()
    demand(sha(scanner_bytes) == expected, "SCANNER_INTEGRITY")
    config_bytes = plain(POLICY).read_bytes()
    demand(tomllib.loads(config_bytes.decode("utf8")) == RULES, "CONFIG_INTEGRITY")
    with tempfile.TemporaryDirectory(prefix="orion-secret-gate-") as temp:
        scratch = Path(temp).resolve()
        demand(not scratch.is_relative_to(target), "SCRATCH_OVERLAP")
        scanner = scratch / scanner_name()
        scanner.write_bytes(scanner_bytes)
        scanner.chmod(0o700)
        config = scratch / "gitleaks.toml"
        config.write_bytes(config_bytes)
        env = isolated_environment(git, scratch)
        if options.mode == "source":
            snapshot = source_snapshot(git, target, env, scratch)
            findings = scan(scanner, config, snapshot, "source", env, scratch)
        elif options.mode == "history":
            demand(not os.path.lexists(target / ".gitleaksignore"), "TARGET_IGNORE_POLICY")
            gitdir = git_layout(target, "history")
            before = admit(git, target, gitdir, env, scratch, complete=True)
            findings = scan(scanner, config, target, "history", env, scratch)
            demand(not os.path.lexists(target / ".gitleaksignore") and
                   before == admit(git, target, gitdir, env, scratch, complete=False), "GIT_CHANGED")
        else:
            files = list(target.iterdir())
            wheel = [p for p in files if p.name.endswith(".whl")]
            sdist = [p for p in files if p.name.endswith(".tar.gz")]
            demand(len(files) == 2 and len(wheel) == len(sdist) == 1, "DISTRIBUTION_SET_INVALID")
            findings = []
            for kind, path in (("wheel", wheel[0]), ("sdist", sdist[0])):
                expanded = scratch / kind
                unpack(plain(path), expanded, kind)
                findings.extend(scan(scanner, config, expanded, kind, env, scratch))
    status, code = ("BLOCK", 10) if findings else ("PASS", 0)
    payload = {"status": status, "exit_code": code, "scanner": VERSION, "mode": options.mode,
               "finding_count": len(findings), "findings": findings}
    with output.open("x", encoding="utf8", newline="\n") as stream:
        json.dump(payload, stream, indent=2)
        stream.write("\n")
    return {"status": status, "exit_code": code, "mode": options.mode, "finding_count": len(findings)}


def main():
    parser = Parser(description=__doc__)
    parser.add_argument("mode", choices=("source", "history", "dist", "fetch"))
    parser.add_argument("--scanner", type=Path, required=True)
    parser.add_argument("--target", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--git")
    try:
        options = parser.parse_args()
        if options.mode == "fetch":
            demand(options.target is None and options.output is None and options.git is None, "INVALID_ARGUMENT")
            scanned_path(options.scanner.name)
            destination = plain(options.scanner.parent) / options.scanner.name
            demand(not os.path.lexists(destination), "SCANNER_DESTINATION_EXISTS")
            fetch_scanner(destination)
            result = {"status": "PASS", "exit_code": 0, "mode": "fetch", "scanner": VERSION}
        else:
            demand(options.target is not None and options.output is not None, "INVALID_ARGUMENT")
            result = audit(options)
    except GateError as error:
        result = {"status": "ERROR", "exit_code": 20, "reason": str(error)}
    except subprocess.TimeoutExpired:
        result = {"status": "ERROR", "exit_code": 20, "reason": "SUBPROCESS_TIMEOUT"}
    except Exception:
        result = {"status": "ERROR", "exit_code": 20, "reason": "IO_OR_FORMAT_ERROR"}
    print(json.dumps(result))
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
