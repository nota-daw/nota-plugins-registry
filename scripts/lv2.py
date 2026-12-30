"""Reads LV2 bundle metadata (Turtle) without loading any plugin code (stdlib only).

plugins(bundle) lists the bundle's plugins and says whether Nota can host each one. The
rules mirror lv2model::hostable in Nota's engine (modules/lv2shared/Lv2/Lv2Model.h).
"""

from __future__ import annotations

import re
from pathlib import Path

RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
CORE = "http://lv2plug.in/ns/lv2core#"
ATOM = "http://lv2plug.in/ns/ext/atom#"
MIDI = "http://lv2plug.in/ns/ext/midi#MidiEvent"
NAME = "http://usefulinc.com/ns/doap#name"
SUPPORTED = {
    "http://lv2plug.in/ns/ext/urid#map", "http://lv2plug.in/ns/ext/urid#unmap",
    "http://lv2plug.in/ns/ext/options#options", "http://lv2plug.in/ns/ext/buf-size#boundedBlockLength",
    "http://lv2plug.in/ns/ext/worker#schedule", "http://lv2plug.in/ns/ext/state#loadDefaultState",
    "http://lv2plug.in/ns/ext/state#threadSafeRestore", CORE + "isLive", CORE + "inPlaceBroken",
}

TOKEN = re.compile(r'''
    (?P<skip>\s+|\#[^\n]*)
  | (?P<long>"""(?:[^"\\]|\\.|"(?!""))*"""|\'\'\'(?:[^'\\]|\\.|'(?!''))*\'\'\')
  | (?P<str>"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*')
  | (?P<iri><[^<>"{}|^`\\\s]*>)
  | (?P<lang>@[A-Za-z]+(?:-[A-Za-z0-9]+)*)
  | (?P<dt>\^\^)
  | (?P<num>[+-]?(?:\d+\.\d+|\.\d+|\d+)(?:[eE][+-]?\d+)?(?![\w:]))
  | (?P<punct>[;,.\[\]()])
  | (?P<name>(?:[^\s;,\[\]()<>"'#.]|\.(?=[^\s;,\[\]()<>"'#]))+)
''', re.X | re.S)


class Parser:
    """The Turtle subset LV2 bundles use, into {subject: [(predicate, object)]}."""

    def __init__(self, text: str, graph: dict, scope: str) -> None:
        self.toks, pos = [], 0
        while pos < len(text):
            m = TOKEN.match(text, pos)
            if not m:
                raise ValueError(f"bad Turtle at {text[pos:pos + 30]!r}")
            pos = m.end()
            if m.lastgroup != "skip":
                self.toks.append((m.lastgroup, m.group()))
        self.i, self.graph, self.scope = 0, graph, scope
        self.prefixes: dict[str, str] = {}
        self.blanks = 0

    def peek(self) -> str:
        return self.toks[self.i][1] if self.i < len(self.toks) else ""

    def take(self, expected: str | None = None) -> tuple[str, str]:
        if self.i >= len(self.toks):
            raise ValueError("unexpected end of Turtle")
        tok = self.toks[self.i]
        if expected and tok[1] != expected:
            raise ValueError(f"expected {expected!r}, got {tok[1]!r}")
        self.i += 1
        return tok

    def parse(self) -> None:
        while self.i < len(self.toks):
            word = self.peek().lower()
            if word in ("@prefix", "prefix"):
                self.take()
                name = self.take()[1]
                self.prefixes[name.rstrip(":")] = self.take()[1][1:-1]
            elif word in ("@base", "base"):
                self.take()
                self.take()
            else:
                self.statements(self.term())
            if self.peek() == ".":
                self.take()

    def blank(self) -> str:
        self.blanks += 1
        return f"_:{self.scope}#{self.blanks}"

    def term(self):
        kind, t = self.take()
        if kind == "iri":
            return t[1:-1]
        if kind in ("str", "long"):
            n = 3 if kind == "long" else 1
            if self.i < len(self.toks) and self.toks[self.i][0] == "lang":
                self.take()
            elif self.peek() == "^^":
                self.take()
                self.term()
            return ("literal", re.sub(r"\\(.)", r"\1", t[n:-n]))
        if t == "[":
            node = self.blank()
            self.statements(node, "]")
            self.take("]")
            return node
        if t == "(":
            node = self.blank()
            while self.peek() != ")":
                self.graph.setdefault(node, []).append(("member", self.term()))
            self.take(")")
            return node
        if kind == "name":
            if t == "a":
                return RDF_TYPE
            if ":" in t and not t.startswith("_:"):
                prefix, local = t.split(":", 1)
                return self.prefixes.get(prefix, prefix + ":") + local
            return f"{t}@{self.scope}" if t.startswith("_:") else ("literal", t)
        return ("literal", t)

    def statements(self, subject, end: str = ".") -> None:
        while self.peek() not in (end, ""):
            if self.peek() == ";":
                self.take()
                continue
            predicate = self.term()
            while True:
                self.graph.setdefault(subject, []).append((predicate, self.term()))
                if self.peek() != ",":
                    break
                self.take()


def plugins(bundle: Path) -> list[dict]:
    """[{uri, name, instrument, problem}] for each plugin; problem is None when Nota can host it."""
    graph: dict = {}
    for ttl in sorted(bundle.rglob("*.ttl")):
        try:
            Parser(ttl.read_text(encoding="utf-8-sig", errors="replace"), graph, ttl.name).parse()
        except ValueError:
            if ttl.name == "manifest.ttl":
                raise

    def values(subject, predicate: str) -> list:
        return [o for p, o in graph.get(subject, []) if p == predicate]

    out = []
    for uri in list(graph):
        types = values(uri, RDF_TYPE)
        if CORE + "Plugin" not in types:
            continue
        names = [o[1] for o in values(uri, NAME) if isinstance(o, tuple)]
        audio_in = audio_out = 0
        midi_in, problem = False, None
        for port in values(uri, CORE + "port"):
            kinds = values(port, RDF_TYPE)
            is_in = CORE + "InputPort" in kinds
            if CORE + "AudioPort" in kinds:
                audio_in, audio_out = audio_in + is_in, audio_out + (not is_in)
            elif ATOM + "AtomPort" in kinds:
                midi_in |= is_in and MIDI in values(port, ATOM + "supports")
            elif not {CORE + "ControlPort", CORE + "CVPort"} & set(kinds) \
                    and CORE + "connectionOptional" not in values(port, CORE + "portProperty"):
                problem = "unknown port type"
        unsupported = [f for f in values(uri, CORE + "requiredFeature") if f not in SUPPORTED]
        instrument = CORE + "InstrumentPlugin" in types or (midi_in and not audio_in)
        if unsupported:
            problem = "requires " + ", ".join(map(str, unsupported))
        elif not audio_out:
            problem = "no audio output"
        elif instrument and not midi_in:
            problem = "instrument without a MIDI input"
        elif not instrument and not audio_in:
            problem = "effect without an audio input"
        elif not names:
            problem = "no doap:name"
        out.append({"uri": uri, "name": names[0].strip() if names else "", "instrument": instrument, "problem": problem})
    return out
