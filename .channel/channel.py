"""Build in a clean, disposable clone. Only the publish job can update GitHub."""

import json
import re
import subprocess
import sys
from pathlib import Path

DEFAULT = "master"
STACK = {
    "feat/conversation-prompt-warmup": None,
    "house/device-context": "feat/conversation-prompt-warmup",
}
OUTPUTS = {"combined"}


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def remote(branch):
    ref = f"refs/remotes/origin/{branch}"
    found = git("for-each-ref", "--format=%(refname) %(objectname)", ref)
    return dict(line.split() for line in found.splitlines()).get(ref, "")


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def package_version(old, previous):
    manifest = Path("custom_components/local_openai/manifest.json")
    metadata = json.loads(manifest.read_text())
    base = metadata["version"]
    require(re.fullmatch(r"\d+\.\d+\.\d+", base), "Review upstream version format")
    prefix, _, serial = old.get("version", base + ".0").rpartition(".")
    # The installed manifest has a fourth component added by this publisher.
    # Skip documentation, tests and builder edits that ship identical code.
    if previous and prefix == base:
        prior = json.loads(git("show", f"{previous}:{manifest}"))
        require(prior["version"] == old["version"], "Previous manifest and lock disagree")
        prior["version"] = base
        changed = git("diff", "--name-only", previous, "HEAD", "--", str(manifest.parent))
        if prior == metadata and changed in ("", str(manifest)):
            return None

    # A withdrawn release can still have a tag. Never reuse its number.
    number = int(serial) + 1 if base == prefix else 1
    tags = set(git("tag", "--list", f"v{base}.*").splitlines())
    while f"v{base}.{number}" in tags:
        number += 1
    version = f"{base}.{number}"
    require(
        tuple(map(int, version.split("."))) > tuple(map(int, (prefix + "." + serial).split("."))),
        "Refusing version downgrade",
    )
    metadata["version"] = version
    manifest.write_text(json.dumps(metadata, indent=2) + "\n")
    git("add", str(manifest))
    return version


def package(heads, version, out):
    git(
        "archive",
        "--format=zip",
        "--output=" + str(out / "local_openai.zip"),
        heads["combined"] + ":custom_components/local_openai",
    )


def build(out):
    out.mkdir(parents=True, exist_ok=True)
    base = git("rev-parse", f"refs/remotes/vendor/{DEFAULT}")
    previous = remote("combined")
    old = {}
    if previous:
        old = json.loads(git("show", previous + ":.channel-lock.json"))
        require(
            git("show", "-s", "--format=%s", previous) == "Local OpenAI LLM " + old["version"],
            "Unexpected edit to generated combined branch",
        )
        git("merge-base", "--is-ancestor", old["base"], base)
    original = {name: remote(name) for name in STACK}
    require(all(original.values()), "Missing a managed feature branch")
    tooling = git("rev-parse", f"origin/{DEFAULT}:.channel/channel.py")
    inputs = dict(base=base, heads=original, tooling=tooling)
    if all(old.get(k) == v for k, v in inputs.items()):
        print("Already current")
        return
    heads = {}
    for name, parent in STACK.items():
        target = heads[parent] if parent else base
        start = original[name]
        # For stacked changes, exclude the previous parent even when it was amended.
        fork = git("merge-base", start, original[parent] if parent else base)
        if parent and parent in old.get("heads", {}):
            prior = old["heads"][parent]
            if git("merge-base", prior, start) == prior and git("merge-base", prior, fork) == fork:
                fork = prior
        git("switch", "-q", "--detach", start)
        if fork != target:
            git("rebase", "--onto", target, fork)
        heads[name] = git("rev-parse", "HEAD")
        require(heads[name] != target, f"{name} already upstream or empty. Review and retire it.")
    git("switch", "-q", "--detach", base)
    for name, sha in heads.items():
        git("merge", "--no-ff", "-m", "Include " + name, sha)

    version = package_version(old, previous)
    if version is None:
        print("Integration files unchanged")
        return
    state = dict(base=base, heads=heads, tooling=tooling, version=version)
    Path(".channel-lock.json").write_text(json.dumps(state, indent=2) + "\n")
    git("add", ".channel-lock.json")
    git("commit", "-m", "Local OpenAI LLM " + version)
    heads["combined"] = git("rev-parse", "HEAD")
    package(heads, version, out)
    plan = {}
    refs = []
    for name, sha in heads.items():
        before = remote(name)
        if sha != before:
            ref = "refs/heads/candidate/" + name
            git("update-ref", ref, sha)
            refs.append(ref)
            plan[name] = [before, sha]
    git("bundle", "create", str(out / "changes.bundle"), *refs)
    (out / "plan.json").write_text(json.dumps(plan, indent=2))
    print("Candidate", version, heads["combined"])


def publish(out):
    plan = json.loads((out / "plan.json").read_text())
    require(set(plan) <= set(STACK) | OUTPUTS and OUTPUTS <= set(plan), "Unexpected branches")
    git(
        "fetch",
        "--no-tags",
        str(out / "changes.bundle"),
        "refs/heads/candidate/*:refs/candidates/*",
    )
    leases, refs = [], []
    for name, (before, sha) in plan.items():
        require(
            re.fullmatch("[0-9a-f]{40}", sha)
            and (not before or re.fullmatch("[0-9a-f]{40}", before)),
            "Invalid object ID",
        )
        require(git("rev-parse", "refs/candidates/" + name) == sha, "Bundle differs from plan")
        if name == "ha" and before:
            git("merge-base", "--is-ancestor", before, sha)
        ref = "refs/heads/" + name
        leases.append(f"--force-with-lease={ref}:{before}")
        refs.append(sha + ":" + ref)
    git("push", "--atomic", *leases, "origin", *refs)


if __name__ == "__main__":
    {"build": build, "publish": publish}[sys.argv[1]](Path(sys.argv[2]).resolve())
