import json
import struct
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import add_format
import lv2
import registry as reg


def manifest(fmt="LV2", bundle="Foo.lv2", platform="linux-x64", **provides):
    return {
        "id": "foo", "name": "Foo", "developer": "Dev", "description": "A test.", "license": "MIT",
        "repo": "https://github.com/org/foo", "kind": "effect",
        "provides": [{"format": fmt, "name": "Foo", **provides}],
        "versions": [{"version": "1.0", "assets": {platform: {
            "url": "https://github.com/org/foo/releases/download/v1/foo.zip",
            "sha256": "0" * 64, "size": 1, "bundles": [bundle]}}}],
    }


def errors(m):
    return reg.validate_manifest(Path("foo.json"), m)


TTL = """@prefix lv2: <http://lv2plug.in/ns/lv2core#> .
@prefix doap: <http://usefulinc.com/ns/doap#> .
@prefix atom: <http://lv2plug.in/ns/ext/atom#> .
<urn:foo> a lv2:Plugin, lv2:%s ; # comment
  doap:name "Foo \\"Bar\\""@en ; lv2:requiredFeature <%s> ;
  lv2:port [ a lv2:InputPort , atom:AtomPort ; atom:supports <http://lv2plug.in/ns/ext/midi#MidiEvent> ; lv2:index 0 ] %s .
"""
AUDIO_OUT = ", [ a lv2:AudioPort, lv2:OutputPort ; lv2:default 0.5 ]"
URID = "http://lv2plug.in/ns/ext/urid#map"


class FormatTests(unittest.TestCase):
    def test_validation_per_format(self):
        self.assertEqual(errors(manifest(id="urn:foo")), [])
        self.assertTrue(errors(manifest()))  # an LV2 needs its URI
        self.assertTrue(errors(manifest("CLAP", "Foo.clap")))
        self.assertTrue(errors(manifest("CLAP", "Foo.vst3", id="org.foo")))
        self.assertEqual(errors(manifest("VST3", "Foo.vst3")), [])
        for platform, name in (("linux-x64", "Foo.so"), ("windows-x64", "Foo.dll"), ("macos-x64", "Foo.vst")):
            self.assertEqual(errors(manifest("VST2", name, platform)), [])
        self.assertTrue(errors(manifest("VST2", "Foo.dll", "linux-x64")))

    def test_only_vst3_reaches_the_index_released_versions_read(self):
        vst3 = {**manifest("VST3", "Bar.vst3"), "id": "bar", "name": "Bar", "repo": "https://github.com/org/bar"}
        listed = [(Path("bar.json"), vst3), (Path("foo.json"), manifest(id="urn:foo"))]
        with tempfile.TemporaryDirectory() as tmp, patch.object(reg, "load_manifests", return_value=listed):
            self.assertEqual(reg.cmd_build(types.SimpleNamespace(out=tmp)), 0)
            old, new = (json.loads((Path(tmp) / n).read_text(encoding="utf-8")) for n in ("index.json", "index-2.json"))
        self.assertEqual((old["schema"], [p["id"] for p in old["plugins"]]), (1, ["bar"]))
        self.assertEqual((new["schema"], [p["id"] for p in new["plugins"]]), (2, ["bar", "foo"]))

    def test_vst2_search_skips_libraries_and_other_bundles(self):
        elf = b"\x7fELF\x02" + b"\0" * 13 + struct.pack("<H", 62) + b"\0" * 80
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Foo.lv2").mkdir()
            (root / "Foo.lv2" / "Foo.so").write_bytes(elf + b"VSTPluginMain")
            (root / "foo-vst.so").write_bytes(elf + b"VSTPluginMain")
            (root / "old-vst.so").write_bytes(elf + b"\0main\0")
            (root / "foo-ladspa.so").write_bytes(elf + b"ladspa_descriptor")
            self.assertEqual(add_format.by_platform(root, "VST2"), {"linux-x64": ["foo-vst.so", "old-vst.so"]})

    def test_lv2_metadata_and_host_rules(self):
        cases = (("InstrumentPlugin", URID, AUDIO_OUT, None), ("InstrumentPlugin", URID, "", "no audio output"),
                 ("InstrumentPlugin", "urn:odd", AUDIO_OUT, "requires urn:odd"))
        for kind, feature, port, problem in cases:
            with tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / "manifest.ttl").write_text(TTL % (kind, feature, port), encoding="utf-8")
                self.assertEqual(lv2.plugins(Path(tmp)),
                                 [{"uri": "urn:foo", "name": 'Foo "Bar"', "instrument": True, "problem": problem}])

    def test_asset_choice_by_name(self):
        rank = add_format.rank
        self.assertGreater(rank("Foo.lv2-v1-win64.zip", "LV2"), rank("Foo.lv2-clap-v1-win64.zip", "LV2"))
        self.assertGreater(rank("foo-win64.zip", "VST2"), rank("foo-win64-vst3.zip", "VST2"))
        for name in ("foo-moddwarf.tar.gz", "foo_x64v3.zip", "foo-win32.zip", "foo-mpc-aarch64.zip", "foo-src.zip"):
            self.assertTrue(add_format.SPECIAL.search(name), name)


if __name__ == "__main__":
    unittest.main()
