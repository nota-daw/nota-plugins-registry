#!/usr/bin/env python3
"""Draft (or update) a CLAP, LV2 or VST2 manifest from a GitHub release.

  python3 scripts/add_format.py LV2 owner/repo
  python3 scripts/add_format.py CLAP owner/repo --plugin "Foo=com.example.foo" --kind instrument
  python3 scripts/add_format.py VST2 owner/repo --plugin "Foo"

The CLAP / LV2 / VST2 sibling of add.py (which does VST3). No plugin code is run: the
platform comes from the binaries' headers. LV2 names, URIs and instrument/effect come from
the bundle's Turtle files, and plugins Nota can't host are refused. CLAP and VST2 keep their
names inside the binary, so pass them with --plugin; each one must occur in every binary set.
On an update the names already in the manifest are used. Needs a GitHub token, like add.py.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import add  # noqa: E402
import lv2  # noqa: E402
import registry as reg  # noqa: E402

ELF = {62: "x64", 183: "arm64"}
# Builds for other hardware, and x86-64-v3 builds that crash on older CPUs.
SPECIAL = re.compile(r"dwarf|modduo|(?<![a-z])mpc(?![a-z])|(?<![a-z])duo(?![a-z])|rpi|x64v3|-v3-|armv7|armhf|i686|i386|win32|linux32|wine|osx32"
                     r"|(^|[^a-z])(src|source|debug|app|standalone)([^a-z]|$)", re.I)


def binary_arch(path: Path) -> tuple[str, set[str]] | None:
    """(os, archs) from a file's own header; None when it is no 64-bit plugin binary."""
    with path.open("rb") as f:
        head = f.read(20)
    if head[:4] == b"\x7fELF" and len(head) == 20:
        arch = ELF.get(struct.unpack("<H", head[18:20])[0])
        return ("linux", {arch}) if arch and head[4] == 2 else None
    if head[:2] == b"MZ":
        archs = add.pe_arch(path) - {"?"}
        return ("windows", archs) if archs else None
    archs = add.macho_archs(path) - {"?"}
    return ("macos", archs) if archs else None


def binaries(bundle: Path) -> list[Path]:
    if bundle.is_file():
        return [bundle]
    macos = bundle / "Contents" / "MacOS"
    return [p for p in (macos if macos.is_dir() else bundle).rglob("*") if p.is_file() and p.stat().st_size > 64]


def contains(bundle: Path, text: str) -> bool:
    needle = text.encode()
    return any(needle in p.read_bytes() for p in binaries(bundle))


# What Nota looks up in the binary; tells a VST2 .so or .dll from a LADSPA one or a helper.
# Older Linux builds export the VST2 entry point only under its first name, "main".
ENTRY = {"CLAP": ("clap_entry",), "VST2": ("VSTPluginMain", "\0main\0")}


def by_platform(root: Path, fmt: str) -> dict[str, list[str]]:
    """{platform key: bundle paths} for every bundle under root."""
    found: dict[str, dict[str, set[str]]] = {}  # os -> bundle -> archs
    for rel in reg.find_bundles(root, fmt):
        if fmt in ENTRY and not any(contains(root / rel, name) for name in ENTRY[fmt]):
            continue
        for p in binaries(root / rel):
            hit = binary_arch(p)
            if hit and rel.endswith(reg.bundle_suffixes(fmt, hit[0])):
                found.setdefault(hit[0], {}).setdefault(rel, set()).update(hit[1])
    out: dict[str, list[str]] = {}
    for os_, bundles in found.items():
        everywhere = set.intersection(*bundles.values())
        if os_ == "macos" and {"x64", "arm64"} <= everywhere:
            out["macos-universal"] = sorted(bundles)
            continue
        for arch in set.union(*bundles.values()):
            out[f"{os_}-{arch}"] = add.dedupe_bundles([b for b, a in bundles.items() if arch in a])
    return out


def rank(name: str, fmt: str) -> int:
    """Files named after the wanted format first, then unlabelled ones, then the other formats'."""
    n = name.lower()
    tokens = set(re.split(r"[^a-z0-9]+", n))
    others = {f.lower() for f in reg.FORMATS} - {fmt.lower()} | {"au", "aax", "ladspa"}
    # "Foo.lv2-clap-…": the format closest to the end names the build, the first the project.
    named = [t for t in re.split(r"[^a-z0-9]+", n) if t in others | {fmt.lower()}]
    if named:
        return 2 if named[-1] == fmt.lower() else 0 if fmt.lower() not in tokens else 1
    return 1


def draft(repo: str, fmt: str, *, pid: str | None = None, pattern: str | None = None,
          named: list[tuple[str, str]] = (), kind: str | None = None, name: str | None = None,
          description: str | None = None, tags: list[str] | None = None, notes: str | None = None,
          tag: str | None = None, max_size: int = 300 << 20) -> dict:
    meta = add.gh(f"repos/{repo}")
    repo = meta["full_name"]
    lic = (meta.get("license") or {}).get("spdx_id")
    if lic not in reg.LICENSES:
        raise add.Skip(f"license {lic}")
    listed = pid if pid and (reg.PLUGINS / f"{pid}.json").exists() else None if pattern else add.existing_id(repo)
    old = json.loads((reg.PLUGINS / f"{listed}.json").read_text(encoding="utf-8")) if listed else None
    if old and reg.manifest_format(old) != fmt:
        raise add.Skip(f"listed as {listed} ({reg.manifest_format(old)}); one manifest installs one format")
    if old:
        pattern = pattern or old.get("assetPattern")
        named = named or [(p["name"], p.get("id", "")) for p in old["provides"]]
    rel = add.pick_release(repo, tag)
    version = add.release_version(rel)
    if old and old["versions"][0]["version"] == version:
        return {"repo": repo, "id": listed, "status": "same", "version": version}

    cands = [a for a in rel["assets"] if reg.archive_kind_of(a["name"]) and not SPECIAL.search(a["name"])
             and a["size"] <= max_size and (not pattern or fnmatch.fnmatchcase(a["name"], pattern))]
    cands.sort(key=lambda a: (-rank(a["name"], fmt), reg.archive_kind_of(a["name"]) == "deb", a["size"]))
    assets: dict[str, dict] = {}
    seen: dict[str, dict] = {}
    refused: dict[str, str] = {}
    problems: list[str] = []
    for a in cands:
        if rank(a["name"], fmt) == 0:
            continue
        os_ = add.asset_os(a["name"])
        done = {k.split("-")[0] for k in assets}
        if os_ in done and add.asset_arch_hint(a["name"]) == "any":
            continue
        with tempfile.TemporaryDirectory(prefix="nota-add-", ignore_cleanup_errors=True) as tmp:
            try:
                path = reg.download(a["browser_download_url"])
                root = Path(tmp) / "outer"
                reg.unpack(path, reg.archive_kind_of(a["name"]), root)
            except Exception as e:  # noqa: BLE001 — another archive may do
                problems.append(f"{a['name']}: {type(e).__name__}: {e}")
                continue
            for key, bundles in by_platform(root, fmt).items():
                if key in assets or key.startswith("macos") and "macos-universal" in assets:
                    continue
                if fmt == "LV2":
                    good = []
                    for b in bundles:
                        found = lv2.plugins(root / b)
                        bad = [p for p in found if p["problem"]]
                        refused.update({p["uri"]: p["problem"] for p in bad})
                        if len(bad) < len(found):
                            good.append(b)
                        seen.update({p["uri"]: p for p in found if not p["problem"]})
                    bundles = good
                else:
                    for n, i in named:
                        for text in filter(None, (n, i)):
                            if bundles and not any(contains(root / b, text) for b in bundles):
                                problems.append(f"{key}: '{text}' is not in the binaries")
                if bundles:
                    assets[key] = {"url": a["browser_download_url"], "sha256": reg.sha256(path),
                                   "size": path.stat().st_size, "bundles": bundles}
    if not assets:
        raise add.Skip(f"no {fmt} build Nota can use {refused or ''} {problems or ''}")

    if fmt == "LV2":
        provides = [{"format": fmt, "name": p["name"], "id": p["uri"]}
                    for p in sorted(seen.values(), key=lambda p: (p["name"].lower(), p["uri"]))]
        guess = "instrument" if any(p["instrument"] for p in seen.values()) else "effect"
    else:
        if not named:
            raise add.Skip(f"pass the plugin names with --plugin; bundles: {assets}")
        provides = [{"format": fmt, "name": n, **({"id": i} if i else {})} for n, i in named]
        guess = "effect"
    entry = {"version": version, "assets": dict(sorted(assets.items()))}
    if old:
        m, pid, status = old, listed, "updated"
        m["versions"].insert(0, entry)
        m["provides"] = provides
    else:
        pid, status = pid or add.free_slug(meta), "added"
        owner = add.gh(f"users/{meta['owner']['login']}")
        m = {"id": pid, "name": name or (provides[0]["name"] if len(provides) == 1 else meta["name"]),
             "developer": owner.get("name") or owner["login"],
             "description": description or (meta.get("description") or f"{meta['name']} audio plugin.")[:200]}
        if (meta.get("homepage") or "").startswith("https://"):
            m["homepage"] = meta["homepage"]
        m.update({"repo": meta["html_url"], "license": lic,
                  "kind": kind or ("bundle" if len(provides) >= 4 else guess),
                  "tags": tags if tags is not None else
                  [t for t in meta.get("topics", []) if t not in add.NOISE_TOPICS][:6]})
        if notes:
            m["notes"] = notes
        elif meta.get("archived"):
            m["notes"] = "The project is archived upstream; this is its last release."
        m.update({"provides": provides, "versions": [entry]})
        if pattern:
            m["assetPattern"] = pattern
    path = reg.PLUGINS / f"{pid}.json"
    errs = reg.validate_manifest(path, m)
    if errs:
        raise add.Skip("manifest invalid: " + "; ".join(errs))
    if fmt != "LV2" and any("is not in the binaries" in p for p in problems):
        raise add.Skip("; ".join(problems))
    path.write_text(json.dumps(m, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return {"repo": repo, "id": pid, "status": status, "version": version, "kind": m["kind"],
            "platforms": sorted(assets), "provides": [p["name"] for p in provides], "refused": refused, "notes": problems}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("format", choices=[f for f in reg.FORMATS if f != "VST3"])
    ap.add_argument("repo")
    ap.add_argument("--id")
    ap.add_argument("--tag")
    ap.add_argument("--plugin", action="append", default=[], help="NAME (VST2) or NAME=CLAP-ID; repeat for more")
    ap.add_argument("--kind", choices=sorted(reg.KINDS))
    ap.add_argument("--pattern", help="assetPattern, for one of several plugins in a repository")
    args = ap.parse_args()
    add.TOKEN = add._token()
    named = [tuple(p.split("=", 1)) if "=" in p else (p, "") for p in args.plugin]
    try:
        r = draft(args.repo, args.format, pid=args.id, pattern=args.pattern,
                  named=named, kind=args.kind, tag=args.tag)
    except add.Skip as e:
        print(json.dumps({"repo": args.repo, "status": "skipped", "reason": str(e)}, ensure_ascii=False))
        return 1
    print(json.dumps(r, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
