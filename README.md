# Nota plugin registry

The list of open-source plugins that [Nota](https://github.com/nota-daw/nota) can download and install
from **Preferences → Get Plug-ins**. Each plugin is one JSON manifest in [`plugins/`](plugins). CI turns them
into two index files, published on GitHub Pages:

    https://nota-daw.github.io/nota-plugins-registry/index.json      VST3 only (schema 1)
    https://nota-daw.github.io/nota-plugins-registry/index-2.json    all formats (schema 2)

Nota up to 0.64 reads `index.json` and installs everything in it into its VST3 folder, so CLAP, LV2 and VST2
plugins are published only in `index-2.json`.

Nota downloads only this file, not the GitHub API, so there are no rate limits. It then fetches the
chosen release asset straight from the plugin's own GitHub release and checks its size and sha256
against the manifest before unpacking it.

## What gets in

- **Open source.** An OSI-approved license (see `LICENSES` in [`scripts/registry.py`](scripts/registry.py)) and a public GitHub repository.
- **VST3, CLAP, LV2 or VST2.** Nota hosts all four on every platform (AU on macOS comes from the system, not from
  here). A manifest installs one format. When a project ships several, take VST3, then the one that covers the
  most platforms.
- **Loadable in Nota.** An audio output is required, so MIDI-only plugins stay out, and an LV2 may only require
  the features Nota offers (see [`scripts/lv2.py`](scripts/lv2.py)). The plugin must not need extra files next to
  its bundle, because only the bundles are installed.
- **An archive, not an installer.** Nota unpacks `.zip`, `.tar.*`, `.dmg`, `.pkg` (macOS, payload only via
  `pkgutil --expand-full`, so install scripts never run) and `.deb`. It never runs `.exe`/`.msi` installers. A
  platform that only ships an installer is left out of that plugin's `assets`.
- **Pinned.** Every asset has its exact `size` and `sha256`. A re-uploaded asset fails verification until the
  manifest is updated.
- **Stable release tags.** Pre-releases and rolling "Nightly" or "latest" releases, whose assets get replaced, are not accepted.
- **Useful on its own.** No templates, examples or games, no editors for one specific hardware unit, and nothing that needs an external server, app or API key to make sound.

## Manifest

```jsonc
{
  "id": "dexed",                         // = file name; lowercase, digits, dashes
  "name": "Dexed",
  "developer": "Digital Suburban",
  "description": "…",                    // ≤ 200 chars, shown in Nota
  "homepage": "https://…",               // optional
  "repo": "https://github.com/asb2m10/dexed",   // source code
  "releases": "owner/repo",              // optional: repo that publishes the binaries, if different
  "license": "GPL-3.0",                  // SPDX id
  "kind": "instrument",                  // instrument | effect | midi | bundle
  "tags": ["synth", "fm"],
  "notes": "…",                          // optional caveat shown in Nota (≤ 200 chars)
  "provides": [                          // plugin names exactly as Nota's plugin scan reports them;
    { "format": "VST3", "name": "Dexed" } //   used to offer the install when a project needs one.
                                         //   CLAP and LV2 also need "id": the CLAP id or the LV2 URI
  ],
  "versions": [                          // newest first; Nota installs versions[0]
    {
      "version": "1.0.1",
      "assets": {                        // macos-universal | macos-arm64 | macos-x64 |
        "macos-universal": {             // windows-x64 | windows-arm64 | linux-x64 | linux-arm64
          "url": "https://github.com/asb2m10/dexed/releases/download/v1.0.1/Dexed-1.0.1-macOS.zip",
          "sha256": "…",
          "size": 16939688,
          "archive": "zip",              // optional; inferred from the URL's extension
          "inner": "Foo.pkg",            // optional: nested archive to unpack too (a .pkg inside a .dmg)
          "bundles": ["Dexed.vst3"]      // paths inside the (inner) archive: .vst3, .clap or .lv2;
                                         //   for VST2 .vst (macOS), .dll (Windows), .so (Linux)
        }
      }
    }
  ]
}
```

## Adding a plugin or a version

The quick way: `add.py` drafts the manifest from the repo's latest stable release, or prepends a new version
to an existing manifest. It needs a GitHub token, from `GITHUB_TOKEN` or a logged-in `gh`.

```sh
python3 scripts/add.py owner/repo [owner/repo …] --worker /path/to/nota-scanworker
python3 scripts/add.py --from-file repos.txt --jobs 6 --report report.jsonl
```

For each OS it picks the best-looking archive from the file names. It downloads and unpacks it, follows a
nested `.pkg`/`.dmg`/`.zip`, and then reads the bundles themselves:

- The **platform key** comes from the binaries: Mach-O slices, `Contents/<arch>-win|linux` folders, or the PE
  header. File names are not trusted.
- The **plugin names** and **instrument or effect** come from `Contents/Resources/moduleinfo.json`. When a
  bundle has none, `add.py` loads it in the scan worker (macOS).

It skips repos without an OSI license, stable release or VST3 archive, and assets over `--max-size` MB (300).
Descriptions are copied from the repo, so give them an edit before the PR. Keep them short, plain and in
sentence case, with no format lists and no "free!". Repos that were checked and left out, and why, are in
[CANDIDATES.md](CANDIDATES.md).

**CLAP, LV2 and VST2.** `add_format.py` does the same for the other formats, without running any plugin code:

```sh
python3 scripts/add_format.py LV2 owner/repo
python3 scripts/add_format.py CLAP owner/repo --plugin "Foo=com.example.foo" --kind instrument
python3 scripts/add_format.py VST2 owner/repo --plugin "Foo" --kind effect
```

LV2 names and URIs come from the bundle's own metadata. CLAP and VST2 keep theirs in the binary, so look them up in
the plugin's source and pass them with `--plugin`; the script checks that the binaries contain them. To update a
listed plugin, run it again without `--plugin`.

**No duplicates.** One plugin has one manifest. `add.py` updates the existing manifest when the repo is already
listed, as `repo` or as `releases`, also under its old name after a rename or transfer. It skips a fork of a listed
repo, and a repo whose scanned VST3 names another manifest already provides (a mirror, or a second implementation
under the same name), since Nota offers to install a missing plugin by that name. VST3 names must stay unique.

**Several plugins in one repository.** When a release ships separate archives for each plugin,
create one manifest per plugin. Give every manifest sharing that repository a distinct
`assetPattern`, a case-sensitive filename glob such as `"*-envtool.zip"`. Each current archive
must match exactly its own manifest. The pattern is only used by registry tools and is omitted
from the published index. Set `provides` from the scanner when creating a manifest and check it
on updates. The updater preserves those names because bundle filenames can differ.

Update one entry with `python3 scripts/add.py klknn/kdr --id kdr-envtool`. Omitting the ID
skips a shared repository. If filenames change, update the pattern and assets together.

**From Open Audio Stack.** `import_oas.py` lists the GitHub repos in the
[Open Audio Stack registry](https://github.com/open-audio-stack/open-audio-stack-registry) that are not here yet,
nor in CANDIDATES.md, and that have a VST3 file. `add.py` then checks them as usual:

```sh
python3 scripts/import_oas.py > oas-repos.txt
python3 scripts/add.py --from-file oas-repos.txt --jobs 6 --report oas-report.jsonl
```

By hand: `inspect` downloads an asset and prints its size, sha256 and the `.vst3` bundles inside. If it finds
none, it lists nested archives to retry with `--inner`. For another format add `--format CLAP`, `LV2` or `VST2`:

```sh
python3 scripts/registry.py inspect https://github.com/…/releases/download/v1.0/Foo-macOS.dmg
python3 scripts/registry.py inspect https://github.com/…/Foo-macOS.dmg --inner Foo.pkg
```

Write the manifest, then:

```sh
python3 scripts/registry.py validate      # static checks
python3 scripts/registry.py verify foo    # download, hash, unpack, check the bundles (macOS for .dmg/.pkg)
```

To get the exact `provides` names, load the bundle in Nota, or run Nota's scan worker on it:
`nota-scanworker VST3 /path/to/Foo.vst3` prints `<PLUGIN name="…">`.

Open a PR. CI validates everything and verifies the plugins you touched. Merging to `main` republishes
`index.json`. A weekly job re-verifies every asset and reports plugins with a newer upstream release
(`python3 scripts/registry.py outdated`).

## Testing Nota against a local index

```sh
python3 scripts/registry.py build --out dist
NOTA_PLUGIN_REGISTRY="$PWD/dist/index.json" <run Nota>
```
