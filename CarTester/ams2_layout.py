"""The AMS2 shared memory layout, read from Reiza's own SharedMemory.h.

The header is parsed rather than copied into code, so when a game update changes the layout the tester follows
the header the game installs (Support/SharedMemory in the AMS2 folder). A copy of the version 14 header sits
next to this file for when the game's folder can't be found.

Every field ends up as a "leaf": one value with its byte offset, its struct format, its name (arrays get
readable suffixes such as .front_left or .x) and the comment the header gives it (units, range, unset value).
"""
import ast
import glob
import os
import re
import struct

HERE = os.path.dirname(os.path.abspath(__file__))
BUNDLED_HEADER = os.path.join(HERE, "SharedMemory_AMS2.h")
HEADER_IN_GAME = os.path.join("Support", "SharedMemory", "AMS2_SharedMemoryExampleApp", "SharedMemory.h")

PRIMITIVES = {  # C type -> (struct format, size)
    "bool": ("?", 1), "char": ("c", 1), "unsigned char": ("B", 1), "signed char": ("b", 1),
    "short": ("h", 2), "unsigned short": ("H", 2), "int": ("i", 4), "unsigned int": ("I", 4),
    "long": ("i", 4), "unsigned long": ("I", 4), "float": ("f", 4), "double": ("d", 8),
}

# Where the header's own comment names the wrong enum
ENUM_FIXES = {"mPitSchedules": "Type#8", "mLaunchStage": "Type#17"}

FIELD_RE = re.compile(r"^(?:volatile\s+)?((?:unsigned|signed)\s+\w+|\w+)\s+(\w+)\s*((?:\[[^\]]+\]\s*)*);")
TYPE_TAG_RE = re.compile(r"\(Type#(\d+)\)")


class Leaf:
    __slots__ = ("name", "offset", "fmt", "size", "doc", "enum", "string", "participant", "field")

    def __init__(self, name, offset, fmt, size, doc, enum, string, participant, field):
        self.name, self.offset, self.fmt, self.size = name, offset, fmt, size
        self.doc, self.enum, self.string, self.participant, self.field = doc, enum, string, participant, field


class Layout:
    def __init__(self, path):
        self.path = path
        with open(path, encoding="utf-8", errors="replace") as f:
            self.text = f.read()
        self.constants = {}
        self.enums = {}        # "Type#5" -> {"title", "values": {int: name}, "flags": bool}
        self.enum_counts = {}  # count constant (TYRE_MAX) -> labels of its entries (front_left, ...)
        self.structs = {}      # name -> [(type, name, [dims], doc)]
        self._parse()
        self.size, self.leaves, _ = self._lay_out("SharedMemory")
        self.version = self.constants.get("SHARED_MEMORY_VERSION")
        self.by_name = {leaf.name: leaf for leaf in self.leaves}
        self._unpack = self._compile(self.leaves)

    # ------------------------------------------------------------------ parsing

    def _value(self, expr, previous):
        expr = expr.strip()
        if not expr:
            return previous + 1
        for name in sorted(self.constants, key=len, reverse=True):
            expr = re.sub(rf"\b{name}\b", str(self.constants[name]), expr)
        return _safe_eval(expr)

    def _parse(self):
        lines = self.text.splitlines()
        comments = []          # comment lines since the last declaration, for the next one's doc
        block = None           # ("enum"|"struct", tag, entries)
        for raw in lines:
            line = raw.strip()
            code, _, comment = line.partition("//")
            code, comment = code.strip(), comment.strip()
            if not code:
                if comment and not set(comment) <= set("/-* "):
                    comments.append(comment)
                elif not comment:
                    comments = comments if block else []
                continue
            if block is None:
                if re.match(r"^(typedef\s+)?enum\b", code):
                    tag = TYPE_TAG_RE.search(" ".join(comments))
                    block = ["enum", tag.group(1) if tag else None, [], " ".join(comments)]
                    comments = []
                elif re.match(r"^typedef\s+struct\b", code):
                    block = ["struct", None, [], ""]
                    comments = []
                continue
            if code.startswith("{"):
                continue
            if code.startswith("}"):
                kind, tag, entries, title = block
                name = re.sub(r"[}\s;]", "", code)
                if kind == "struct":
                    self.structs[name] = entries
                else:
                    self._finish_enum(tag, entries, title)
                block, comments = None, []
                continue
            if block[0] == "enum":
                for part in filter(None, (p.strip() for p in code.split(","))):
                    name, _, expr = part.partition("=")
                    block[2].append((name.strip(), expr.strip()))
            else:
                m = FIELD_RE.match(code)
                if m:
                    ctype, name, dims = m.groups()
                    dims = re.findall(r"\[([^\]]+)\]", dims)
                    doc = " ".join(comments + ([comment] if comment else []))
                    block[2].append((" ".join(ctype.split()), name, dims, doc))
                comments = []

    def _finish_enum(self, tag, entries, title):
        values, previous = {}, -1
        flags = True
        for name, expr in entries:
            value = self._value(expr, previous)
            self.constants[name] = value
            values[value] = name
            flags = flags and "<<" in expr
            previous = value
        names = [n for n, _ in entries]
        last = names[-1] if names else ""
        if last.endswith("MAX") and self.constants[last] == len(names) - 1 and \
                [self.constants[n] for n in names[:-1]] == list(range(len(names) - 1)):
            prefix = os.path.commonprefix(names[:-1])
            prefix = prefix[:prefix.rfind("_") + 1] if "_" in prefix else prefix
            self.enum_counts[last] = [n[len(prefix):].lower() for n in names[:-1]]
        if tag:
            self.enums[f"Type#{tag}"] = {"title": title, "flags": flags,
                                         "values": {v: n for v, n in values.items() if not n.endswith("_MAX")}}

    # ------------------------------------------------------------------ layout

    def _type_info(self, ctype):
        """(size, alignment) of a type."""
        if ctype in PRIMITIVES:
            size = PRIMITIVES[ctype][1]
            return size, size
        size, _, align = self._lay_out(ctype)
        return size, align

    def _lay_out(self, struct_name, prefix="", base=0, participant=None):
        """(size, leaves, alignment) of a struct, natural alignment as MSVC lays it out."""
        if struct_name not in self.structs:
            raise ValueError(f"{os.path.basename(self.path)} has no struct {struct_name}")
        offset, align_max, leaves = 0, 1, []
        for ctype, name, dims, doc in self.structs[struct_name]:
            elem_size, align = self._type_info(ctype)
            offset = (offset + align - 1) // align * align
            align_max = max(align_max, align)
            counts = [int(self._value(d, 0)) for d in dims]
            string = ctype == "char" and counts
            tag = TYPE_TAG_RE.search(doc)
            enum = ENUM_FIXES.get(name) or (f"Type#{tag.group(1)}" if tag else None)
            # Arrays of strings: the last dimension is the text
            index_dims = list(zip(dims, counts))[:-1] if string else list(zip(dims, counts))
            unit = elem_size * (counts[-1] if string else 1)
            for idx, suffix, part in _indices(index_dims, self.enum_counts):
                at = base + offset + sum(i * unit * _product(c for _, c in index_dims[k + 1:])
                                         for k, i in enumerate(idx))
                who = participant
                for k, (d, _) in enumerate(index_dims):
                    if d == "STORED_PARTICIPANTS_MAX":
                        who = idx[k]
                full = f"{prefix}{name}{suffix}"
                if string:
                    leaves.append(Leaf(full, at, f"{counts[-1]}s", counts[-1], doc, None, True, who, name))
                elif ctype in PRIMITIVES:
                    fmt, size = PRIMITIVES[ctype]
                    leaves.append(Leaf(full, at, fmt, size, doc, enum, False, who, name))
                else:
                    _, inner, _ = self._lay_out(ctype, f"{full}.", at, who)
                    leaves.extend(inner)
            offset += elem_size * _product(counts)
        size = (offset + align_max - 1) // align_max * align_max
        return size, leaves, align_max

    @staticmethod
    def _compile(leaves):
        """One struct.Struct that unpacks every leaf in a single call."""
        fmt, pos, order = ["<"], 0, sorted(range(len(leaves)), key=lambda i: leaves[i].offset)
        for i in order:
            leaf = leaves[i]
            if leaf.offset > pos:
                fmt.append(f"{leaf.offset - pos}x")
            fmt.append(leaf.fmt)
            pos = leaf.offset + leaf.size
        return struct.Struct("".join(fmt)), order

    # ------------------------------------------------------------------ reading

    def unpack(self, raw, wanted=None):
        """{leaf name: value} for one copy of the shared memory. Strings are decoded, bools stay bools."""
        packer, order = self._unpack
        values = packer.unpack_from(raw)
        out = {}
        for i, value in zip(order, values):
            leaf = self.leaves[i]
            if isinstance(value, bytes):
                value = value.split(b"\0", 1)[0].decode("utf-8", errors="replace").strip()
            out[leaf.name] = value
        return out

    def enum_name(self, enum, value):
        info = self.enums.get(enum)
        if not info:
            return None
        if info["flags"]:
            names = [n for v, n in info["values"].items() if v and value & v]
            return "|".join(names) if names else "NONE"
        return info["values"].get(value)

    def enums_for_report(self):
        return {key: {"title": info["title"], "bit_flags": info["flags"],
                      "values": {str(v): n for v, n in sorted(info["values"].items())}}
                for key, info in sorted(self.enums.items(), key=lambda kv: int(kv[0].split("#")[1]))}


def _safe_eval(expr):
    node = ast.parse(expr, mode="eval").body

    def ev(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd, ast.Invert)):
            v = ev(n.operand)
            return -v if isinstance(n.op, ast.USub) else (~v if isinstance(n.op, ast.Invert) else v)
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left), ev(n.right)
            ops = {ast.LShift: lambda: a << b, ast.RShift: lambda: a >> b, ast.BitOr: lambda: a | b,
                   ast.BitAnd: lambda: a & b, ast.Add: lambda: a + b, ast.Sub: lambda: a - b,
                   ast.Mult: lambda: a * b}
            if type(n.op) in ops:
                return ops[type(n.op)]()
        raise ValueError(f"Can't work out {expr!r}")
    return int(ev(node))


def _product(values):
    out = 1
    for v in values:
        out *= v
    return out


def _indices(dims, labels):
    """[(index tuple, name suffix, parts)] for every element of an array (one empty entry for a scalar)."""
    out = [((), "", ())]
    for dim, count in dims:
        names = labels.get(dim) if dim in labels and len(labels[dim]) == count else None
        nxt = []
        for idx, suffix, parts in out:
            for i in range(count):
                tag = f".{names[i]}" if names else f"[{i}]"
                nxt.append((idx + (i,), suffix + tag, parts + (i,)))
        out = nxt
    return out


def steam_libraries():
    roots = []
    for base in (os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), os.environ.get("ProgramFiles", "")):
        vdf = os.path.join(base, "Steam", "steamapps", "libraryfolders.vdf")
        if os.path.isfile(vdf):
            with open(vdf, encoding="utf-8", errors="replace") as f:
                roots += [p.replace("\\\\", "\\") for p in re.findall(r'"path"\s+"([^"]+)"', f.read())]
    for drive in "CDEFGH":
        roots += glob.glob(f"{drive}:\\SteamLibrary") + glob.glob(f"{drive}:\\Steam")
    seen, out = set(), []
    for r in roots:
        key = os.path.normcase(os.path.normpath(r))
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


def find_game_header():
    for lib in steam_libraries():
        path = os.path.join(lib, "steamapps", "common", "Automobilista 2", HEADER_IN_GAME)
        if os.path.isfile(path):
            return path
    return None


def load():
    """The layout from the game's header, or the bundled copy. Returns (Layout, note)."""
    game = find_game_header()
    if game:
        try:
            return Layout(game), "read from the header the game installs"
        except Exception as e:  # a header the parser can't follow: fall back, and say so
            return Layout(BUNDLED_HEADER), f"the game's header could not be read ({e}); used the bundled v14 copy"
    return Layout(BUNDLED_HEADER), "AMS2 folder not found; used the bundled v14 copy"
