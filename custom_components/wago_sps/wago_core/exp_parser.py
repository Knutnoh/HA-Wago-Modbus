"""Parser for CODESYS 2.3 / WAGO-I/O-PRO export files (.EXP).

Port of the parts of NetDeck's TypeScript parser (server/src/plc/libraries/exp.ts) that the
Home Assistant integration needs:

* splitting the export into objects by their pragma headers
  ``(* @NESTEDCOMMENTS := 'Yes' *)``, ``(* @GLOBAL_VARIABLE_LIST := 'name' *)``, ``(* @PATH := '…' *)`` …
* global variable lists (GVL) with ``AT %MX/%MW/%MD/%MB/%IX/%QX…`` addresses, types and comments
* POUs (PROGRAM / FUNCTION_BLOCK / FUNCTION) with declaration and body (ST/IL text or the internal
  CFC format ``_CFC_BODY … _ELEMENT …``)
* the PLC configuration (``PLC_CONFIGURATION`` … ``_CHANNEL`` with ``_SYMBOLIC_NAME`` / ``_IECADR``)

Visualisations, libraries and the task configuration are skipped. No Home Assistant imports here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re

PRAGMA_RE = re.compile(r"^\s*\(\*\s*@([A-Z_]+)\s*:=\s*'((?:[^']|'')*)'\s*\*\)\s*$")
OBJECT_END_RE = re.compile(r"^\s*(END_(PROGRAM|FUNCTION_BLOCK|FUNCTION|TYPE)\b|\(\*\s*@OBJECT_END\b)", re.I)
OBJECT_START_RE = re.compile(r"^\s*(PROGRAM|FUNCTION_BLOCK|FUNCTION|TYPE)\b", re.I)
INNER_PRAGMAS = {"END_DECLARATION", "OBJECT_END"}

# Top-level blocks of a project export that are not IEC objects: (kind, start, end)
FOREIGN_BLOCKS = [
    ("VISU", re.compile(r"^VISUALI[SZ]ATION\b"), re.compile(r"^END_VISUALI[SZ]ATION\b")),
    ("LIBRARY", re.compile(r"^LIBRARY\s*$"), re.compile(r"^END_LIBRARY\b")),
    ("RESOURCE", re.compile(r"^RESOURCE\s*$"), re.compile(r"^END_RESOURCE\b")),
    ("PLC_CONFIGURATION", re.compile(r"^PLC_CONFIGURATION\s*$"), re.compile(r"^(PLC_END|END_PLC_CONFIGURATION)\b")),
    ("OTHER", re.compile(r"^_ALARMCONFIG\s*$"), re.compile(r"^_END_ALARMCONFIG\b")),
    ("OTHER", re.compile(r"^_WORKSPACE\s*$"), re.compile(r"^_END_WORKSPACE\b")),
    ("OTHER", re.compile(r"^TASKCONFIGURATION\s*$"), re.compile(r"^END_TASKCONFIGURATION\b")),
]

ADDRESS_RE = re.compile(r"^%([IQM])([XBWD])(\d+)(?:\.(\d+))?$", re.I)


@dataclass
class Variable:
    """A declared variable (from a GVL or a named channel of the PLC configuration)."""

    name: str
    type: str
    address: str | None = None
    comments: list[str] = field(default_factory=list)
    gvl: str = ""
    constant: bool = False
    init: str | None = None
    module: str | None = None  # PLC configuration: I/O module name
    line: int = 0


@dataclass
class Pou:
    name: str
    kind: str  # PROGRAM | FUNCTION_BLOCK | FUNCTION
    declaration: str
    body: str
    path: str = ""
    line: int = 0

    @property
    def is_cfc(self) -> bool:
        return strip_comments(self.body).lstrip().startswith("_CFC_BODY")


@dataclass
class ExpProject:
    gvls: dict[str, list[Variable]]
    pous: dict[str, Pou]  # upper-case name -> POU
    io_channels: list[Variable]
    skipped: int = 0

    @property
    def variables(self) -> list[Variable]:
        out: list[Variable] = []
        for vs in self.gvls.values():
            out.extend(vs)
        return out


def decode_bytes(data: bytes) -> str:
    """EXP files are written in the Windows code page (Latin-1/CP1252); accept UTF-8 too."""
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def decode_path(raw: str) -> str:
    """"\\/OSCAT\\/Gebaeude" -> "OSCAT / Gebaeude"."""
    parts = raw.replace("''", "'").replace("\\/", "/").split("/")
    return " / ".join(p.strip() for p in parts if p.strip())


def strip_comments(src: str) -> str:
    """Removes nested (* … *) comments and // comments (newlines are kept)."""
    out: list[str] = []
    depth = 0
    i = 0
    n = len(src)
    while i < n:
        c = src[i]
        nx = src[i + 1] if i + 1 < n else ""
        if c == "(" and nx == "*":
            depth += 1
            i += 2
            continue
        if depth > 0:
            if c == "*" and nx == ")":
                depth -= 1
                i += 2
                continue
            if c == "\n":
                out.append("\n")
            i += 1
            continue
        if c == "/" and nx == "/":
            while i < n and src[i] != "\n":
                i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _comment_depth_after(line: str, depth: int) -> int:
    i = 0
    n = len(line)
    while i < n:
        c = line[i]
        nx = line[i + 1] if i + 1 < n else ""
        if depth == 0 and c in "'\"":
            end = line.find(c, i + 1)
            if end < 0:
                break
            i = end + 1
            continue
        if depth == 0 and c == "/" and nx == "/":
            break
        if c == "(" and nx == "*":
            depth += 1
            i += 2
            continue
        if depth > 0 and c == "*" and nx == ")":
            depth -= 1
            i += 2
            continue
        i += 1
    return depth


def _first_word(src: str) -> str:
    m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)", strip_comments(src))
    return m.group(1).upper() if m else ""


def _trim_blank(lines: list[str]) -> list[str]:
    a, b = 0, len(lines)
    while a < b and not lines[a].strip():
        a += 1
    while b > a and not lines[b - 1].strip():
        b -= 1
    return lines[a:b]


def _unquote(v: str) -> str:
    t = v.strip()
    if len(t) >= 2 and t[0] == "'" and t[-1] == "'":
        return re.sub(r"\$(.)", lambda m: " " if m.group(1) in "Nn" else m.group(1), t[1:-1])
    return t


def _parse_plc_configuration(block: list[str]) -> list[Variable]:
    out: list[Variable] = []
    module = ""
    ch: dict[str, str] | None = None
    for k, raw in enumerate(block):
        t = raw.strip()
        kv = re.match(r"^(_[A-Z_]+)\s*:\s*(.*)$", t)
        if t == "_CHANNEL":
            ch = {}
        elif t == "_END_CHANNEL":
            if ch is not None:
                name = _unquote(ch.get("_SYMBOLIC_NAME", ""))
                address = ch.get("_IECADR", "").strip().upper()
                if name and re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name) and ADDRESS_RE.match(address):
                    section = _unquote(ch.get("_SECTION_NAME", "")).upper()
                    size = address[2]
                    m = re.match(r"^(BOOL|BYTE|WORD|DWORD|SINT|INT|DINT|USINT|UINT|UDINT|REAL)", section)
                    dtype = m.group(1) if m else {"X": "BOOL", "B": "BYTE", "W": "WORD"}.get(size, "DWORD")
                    comment = _unquote(ch.get("_COMMENT", ""))
                    out.append(
                        Variable(
                            name=name,
                            type=dtype,
                            address=address,
                            comments=[comment] if comment else [],
                            gvl="Steuerungskonfiguration",
                            module=module or None,
                            line=k,
                        )
                    )
            ch = None
        elif kv and ch is not None:
            ch[kv.group(1)] = kv.group(2)
        elif kv and kv.group(1) == "_MODULE_NAME":
            module = _unquote(kv.group(2))
    return out


_DECL_RE = re.compile(
    r"^\s*([A-Za-z_][A-Za-z0-9_]*(?:\s*,\s*[A-Za-z_][A-Za-z0-9_]*)*)\s*"
    r"(?:AT\s+(%[IQM][XBWD][0-9.]+)\s*)?"
    r":\s*([^;]+?)\s*;(.*)$",
    re.I,
)
_COMMENT_RE = re.compile(r"\(\*(.*?)\*\)", re.S)


def parse_var_block(text: str, gvl: str = "", base_line: int = 0) -> list[Variable]:
    """Declarations between VAR_GLOBAL/VAR… and END_VAR: name(s) [AT %addr] : TYPE [:= init]; (*comment*)…"""
    out: list[Variable] = []
    constant = False
    in_var = False
    depth = 0
    for k, line in enumerate(text.split("\n")):
        if depth > 0:
            depth = _comment_depth_after(line, depth)
            continue
        code = strip_comments(line).strip()
        up = code.upper()
        if re.match(r"^VAR(_GLOBAL|_INPUT|_OUTPUT|_IN_OUT)?\b", up):
            in_var = True
            constant = "CONSTANT" in up.split()
            depth = _comment_depth_after(line, 0)
            continue
        if up.startswith("END_VAR"):
            in_var = False
            continue
        if not in_var:
            depth = _comment_depth_after(line, 0)
            continue
        m = _DECL_RE.match(line)
        if m and not line.lstrip().startswith("(*"):
            names, address, typ, rest = m.group(1), m.group(2), m.group(3), m.group(4)
            init = None
            if ":=" in typ:
                typ, init = (s.strip() for s in typ.split(":=", 1))
            # a comment between type and ';' (rare) is removed from the type
            typ = strip_comments(typ).strip()
            comments = [c.strip() for c in _COMMENT_RE.findall(rest) if c.strip()]
            for nm in names.split(","):
                out.append(
                    Variable(
                        name=nm.strip(),
                        type=typ.upper() if re.match(r"^[A-Za-z_]+$", typ) else typ,
                        address=address.upper() if address else None,
                        comments=comments,
                        gvl=gvl,
                        constant=constant,
                        init=init,
                        line=base_line + k,
                    )
                )
            depth = _comment_depth_after(rest, 0)
        else:
            depth = _comment_depth_after(line, 0)
    return out


def parse_exp(text: str) -> ExpProject:
    """Parses a CODESYS 2.3 export (whole project or single objects)."""
    text = text.lstrip("﻿")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    chunks: list[dict] = []
    cur: dict | None = None
    in_header = False
    depth = 0
    after_object_end = True
    open_object = False
    io_channels: list[Variable] = []
    skipped = 0
    k = 0
    while k < len(lines):
        line = lines[k]
        if not open_object and depth == 0:
            fb = next((b for b in FOREIGN_BLOCKS if b[1].match(line)), None)
            if fb:
                e = k + 1
                while e < len(lines) and not fb[2].match(lines[e]):
                    e += 1
                block = lines[k : min(e + 1, len(lines))]
                if fb[0] == "PLC_CONFIGURATION":
                    io_channels.extend(_parse_plc_configuration(block))
                else:
                    skipped += 1
                if in_header and cur is not None and not cur["lines"]:
                    chunks.pop()
                cur = None
                in_header = False
                after_object_end = True
                k = e + 1
                continue
        if depth > 0 and after_object_end and PRAGMA_RE.match(line):
            depth = 0
        m = PRAGMA_RE.match(line) if depth == 0 else None
        if not m:
            depth = _comment_depth_after(line, depth)
        if line.strip():
            after_object_end = bool(OBJECT_END_RE.match(line))
        if after_object_end:
            open_object = False
        elif not m and not open_object and OBJECT_START_RE.match(line):
            open_object = True
        if m and m.group(1).upper() == "GLOBAL_VARIABLE_LIST":
            open_object = True
        if m and m.group(1).upper() not in INNER_PRAGMAS:
            if not in_header:
                cur = {"attrs": {}, "lines": [], "line": k + 1}
                chunks.append(cur)
                in_header = True
            cur["attrs"][m.group(1).upper()] = m.group(2)
            k += 1
            continue
        in_header = False
        if cur is None:
            cur = {"attrs": {}, "lines": [], "line": k + 1}
            chunks.append(cur)
        cur["lines"].append(line)
        k += 1

    gvls: dict[str, list[Variable]] = {}
    pous: dict[str, Pou] = {}
    for ch in chunks:
        path = decode_path(ch["attrs"].get("PATH", ""))
        content = _trim_blank(ch["lines"])
        if not content:
            continue
        gvl = ch["attrs"].get("GLOBAL_VARIABLE_LIST")
        if gvl is not None:
            end = next((i for i, l in enumerate(content) if re.match(r"^\s*\(\*\s*@OBJECT_END\b", l, re.I)), -1)
            body = content[:end] if end >= 0 else content
            name = gvl.replace("''", "'")
            gvls[name] = parse_var_block("\n".join(body), name, ch["line"])
            continue
        joined = "\n".join(content)
        if not strip_comments(joined).strip():
            continue
        word = _first_word(joined)
        if word in ("PROGRAM", "FUNCTION_BLOCK", "FUNCTION"):
            mm = re.search(r"\b(PROGRAM|FUNCTION_BLOCK|FUNCTION)\s+([A-Za-z_][A-Za-z0-9_]*)", strip_comments(joined), re.I)
            name = mm.group(2) if mm else "UNBENANNT"
            end_decl = next((i for i, l in enumerate(content) if re.match(r"^\s*\(\*\s*@END_DECLARATION\b", l, re.I)), -1)
            if end_decl >= 0:
                decl, body = content[:end_decl], content[end_decl + 1 :]
            else:
                last = max((i for i, l in enumerate(content) if re.match(r"^\s*END_VAR\b", l, re.I)), default=0)
                decl, body = content[: last + 1], content[last + 1 :]
            body = _trim_blank(body)
            if body and re.match(rf"^\s*END_{word}\s*;?\s*$", body[-1], re.I):
                body = body[:-1]
            pous[name.upper()] = Pou(name, word, "\n".join(_trim_blank(decl)), "\n".join(body), path, ch["line"])
        elif word != "TYPE":
            skipped += 1
    return ExpProject(gvls=gvls, pous=pous, io_channels=io_channels, skipped=skipped)


# ---------------------------------------------------------------------------------------------- CFC


@dataclass
class CfcElement:
    id: int
    type: str  # _BOX | _INPUT | _OUTPUT | _COMMENT | …
    text: str = ""
    typename: str = ""
    instance: str = ""
    inputs: list[tuple[int, int]] = field(default_factory=list)  # (source element id, source output index)


def parse_cfc(body: str) -> dict[int, CfcElement]:
    """Elements of a CFC body in CODESYS' export format (``_ELEMENT … _ID: n … _TYPE: _BOX …``)."""
    out: dict[int, CfcElement] = {}
    cur: CfcElement | None = None
    pending_id: int | None = None
    for raw in body.split("\n"):
        t = raw.strip()
        if t == "_ELEMENT":
            cur = None
            pending_id = None
            continue
        kv = re.match(r"^(_[A-Z]+):\s?(.*)$", t)
        if not kv:
            continue
        key, val = kv.group(1), kv.group(2).strip()
        if key == "_ID" and cur is None:
            try:
                cur = CfcElement(id=int(val), type="")
            except ValueError:
                continue
            out[cur.id] = cur
        elif cur is None:
            continue
        elif key == "_TYPE" and not cur.type:
            cur.type = val
        elif key == "_TEXT":
            cur.text = val
        elif key == "_TYPENAME":
            cur.typename = val
        elif key == "_INSTANCENAME":
            cur.instance = val
        elif key == "_INPUTID":
            try:
                pending_id = int(val)
            except ValueError:
                pending_id = None
        elif key == "_INPUTIDX" and pending_id is not None:
            try:
                cur.inputs.append((pending_id, int(val)))
            except ValueError:
                cur.inputs.append((pending_id, 0))
            pending_id = None
    return out


def pou_pins(pou: Pou) -> tuple[list[str], list[str]]:
    """VAR_INPUT and VAR_OUTPUT names of a function block in declaration order (CFC pin order)."""
    ins: list[str] = []
    outs: list[str] = []
    section = ""
    depth = 0
    for line in pou.declaration.split("\n"):
        if depth > 0:
            depth = _comment_depth_after(line, depth)
            continue
        code = strip_comments(line).strip()
        up = code.upper()
        if up.startswith("VAR_INPUT"):
            section = "in"
        elif up.startswith("VAR_OUTPUT"):
            section = "out"
        elif up.startswith("VAR_IN_OUT") or re.match(r"^VAR\b", up):
            section = "other"
        elif up.startswith("END_VAR"):
            section = ""
        else:
            m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*(?:\s*,\s*[A-Za-z_][A-Za-z0-9_]*)*)\s*:", code)
            if m and section in ("in", "out"):
                for n in m.group(1).split(","):
                    (ins if section == "in" else outs).append(n.strip())
        depth = _comment_depth_after(line, 0)
    return ins, outs
