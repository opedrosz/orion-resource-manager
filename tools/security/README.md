# Secret detection pipeline

The workflow runs three independent checks with Gitleaks 8.30.1 and its
native rules. The portable runner follows the ORION Security Gate RC3 exit
contract and uses Python's standard library. It has no product runtime
dependencies.

| Check | Scope |
| --- | --- |
| Source | The current tracked files and non-ignored untracked files copied into a scan directory. Use a clean checkout for release qualification. |
| History | Every locally available ref and HEAD in a complete bare or conventional Git repository. Checkout uses `fetch-depth: 0`. Shallow, incomplete and redirected Git stores are rejected. |
| Distribution | Exactly one wheel and one sdist. Each is inspected and extracted as bounded regular files into its own temporary directory before scanning. |

Exit `0` is a completed check with no findings. Exit `10` is a completed
check with findings and blocks its check. Exit `20` means coverage or
execution could not be established and also blocks the check. The result
file records only the scope, rule, lines, commit for history and a redaction
marker. Keep findings and their investigation private. Reports published
by the workflow contain no raw scanner output, locations, match strings,
author metadata or credential values.

## Windows PowerShell

Use Python 3.11 or later, a trusted Git installation and a new private
directory for outputs. The scanner can be provisioned into that directory
or supplied from an already verified installation. The same binary hash
check applies in either case.

```powershell
$lab = Join-Path ([IO.Path]::GetTempPath()) ("orion-gate-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $lab | Out-Null
python -I -B tools/security/gate.py fetch --scanner "$lab/gitleaks.exe"
python -I -B tools/security/gate.py source --scanner "$lab/gitleaks.exe" --target . --output "$lab/source.json"
python -I -B tools/security/gate.py history --scanner "$lab/gitleaks.exe" --target . --output "$lab/history.json"
python -I -B tools/security/gate.py dist --scanner "$lab/gitleaks.exe" --target <directory-with-wheel-and-sdist> --output "$lab/dist.json"
python -I -B tools/security/test_gate.py "$lab/gitleaks.exe"
```

Check `$LASTEXITCODE` after each invocation when scripting these commands.
If the download is unavailable, provision the official executable through
your existing approved local tool store.

## Linux shell

```sh
lab=$(mktemp -d)
python -I -B tools/security/gate.py fetch --scanner "$lab/gitleaks"
python -I -B tools/security/gate.py source --scanner "$lab/gitleaks" --target . --output "$lab/source.json"
python -I -B tools/security/gate.py history --scanner "$lab/gitleaks" --target . --output "$lab/history.json"
python -I -B tools/security/gate.py dist --scanner "$lab/gitleaks" --target /path/to/your/distributions --output "$lab/dist.json"
python -I -B tools/security/test_gate.py "$lab/gitleaks"
```

Treat a nonzero exit as a block in automation. To build with the same
backend as CI, use a separate directory with the hash-locked wheel and an
approved local Python package index or wheel cache. The commands below
build into fresh paths outside the checkout.

```sh
python -I -m pip --isolated --disable-pip-version-check install --require-hashes --only-binary=:all: --no-deps --target "$lab/builder" -r tools/security/build-requirements.txt
python -I -B tools/security/build_dist.py --backend "$lab/builder" --output "$lab/dist"
```

## Findings and optional pre-commit

Record the rule, scope, commit and line in a restricted incident record.
Verify provenance with the owner using approved records. If a real
credential is confirmed, revoke or rotate it through the approved response
process and qualify the subsequent remediation. Escalate scanner errors
with the sanitized diagnostic code and reproduce in an isolated checkout.

For an optional local pre-commit check, run the source command manually
before committing or wire it into a locally maintained hook with a trusted
scanner path and a fresh result path per invocation. Check that staged
content matches the working files before relying on this check. Hook
setup is opt-in, and required repository checks depend on repository
governance.

## Limits

History covers objects reachable from local refs and HEAD, with no lazy
fetch, replace refs, grafts, alternates or partial clones. Hosted checkout
proves the refs it fetched, with separate custody required for hidden
provider refs, forks and external assets. This profile accepts conventional
Git roots and bare repositories. Stage a separate complete clone when using
a linked worktree. The gate rejects target ignore files that could suppress
findings. Archives are bounded and nested archives by recognized filename
extension are rejected. Scanner rules still have inherent coverage limits.
Use a trusted Git, host and private temp parent, and keep the input stable
through a scan. The runner is not an OS sandbox or a universal proof that
source and history contain no secrets.
