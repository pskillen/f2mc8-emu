"""A small assembler and disassembler, for test programs.

`assemble` turns text into a `Program`, which `Machine` loads as it is. `decode` and
`disassemble` turn bytes back into text that `assemble` accepts. docs/assembler.md describes
the language. Every opcode comes from isa/f2mc8fx.toml, through `_opcodes`.
"""

import re
from dataclasses import dataclass

from ._opcodes import ALIASES, NAMES
from .images import joined

__all__ = ["AssemblyError", "Instruction", "Program", "assemble", "decode", "disassemble"]

_MOST = 1 << 32  # no value in an expression gets this large
_DEEPEST = 32  # signs and parentheses inside each other

# Operands that take bytes after the opcode: lowest value, highest value, bytes. The bytes come
# in the order of the operands (002-07004 p. 230), and the high byte of 16 bits first (p. 17).
_FIELDS = {
    "#d8": (-0x80, 0xFF, 1),
    "#d16": (-0x8000, 0xFFFF, 2),
    "dir": (0, 0xFF, 1),
    "ext": (0, 0xFFFF, 2),
    "@IX+off": (-0x80, 0x7F, 1),  # 002-07004 p. 41
    "rel": (-0x80, 0x7F, 1),  # 002-07004 p. 42
}
_DATA = {".db": _FIELDS["#d8"], ".dw": _FIELDS["#d16"]}

_LABEL = re.compile(r"([A-Za-z_]\w*)\s*:", re.ASCII)
_CONSTANT = re.compile(r"([A-Za-z_]\w*)\s*=(.*)", re.ASCII)
_INDEXED = re.compile(r"@\s*IX\s*([+-].*)", re.ASCII | re.IGNORECASE)
_EXTENDED = re.compile(r"ext\s*\((.*)\)", re.ASCII | re.IGNORECASE)
# What some programs take for the end of a line, so that code after it could look like a comment.
_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]")
_TOKEN = re.compile(r"\s*(?:([0-9]\w*)|([A-Za-z_]\w*)|(<<|>>|[-+*/%&|^~()$]))", re.ASCII)


class AssemblyError(ValueError):
    """A line that can't be assembled: its number, its text, and the reason."""

    def __init__(self, line: int, text: str, reason: str):
        super().__init__(line, text, reason)
        self.line = line
        self.text = text
        self.reason = reason

    def __str__(self):
        text = _CONTROL.sub(lambda found: ascii(found[0])[1:-1], self.text)
        return f"line {self.line}: {text}: {self.reason}"


class Program(dict):
    """The assembled bytes as {address: bytes}. `labels` has the address of each label."""

    def __init__(self, pieces=(), labels=()):
        super().__init__(pieces)
        self.labels: dict[str, int] = dict(labels)


@dataclass(frozen=True)
class Instruction:
    """One instruction, or bytes that aren't one. `text` can be assembled at `addr` again."""

    addr: int
    data: bytes
    text: str
    is_data: bool  # an undefined opcode, or an instruction whose end is missing

    def __str__(self):
        return f"{self.addr:04x}  {self.data.hex(' '):<8}  {self.text}"


class _Wrong(Exception):
    """The reason why a line can't be assembled."""


class _Unknown(_Wrong):
    """A name that has no value, or none yet."""

    def __init__(self, name):
        hint = ""
        if re.fullmatch(r"[A-Fa-f][0-9A-Fa-f]*[Hh]", name):
            hint = f"; as a number it would be 0{name}"
        super().__init__(f"there is no label or constant {name}{hint}")
        self.name = name


# ---- The instructions, by what is written ----


@dataclass(frozen=True)
class _Form:
    opcode: int
    operands: tuple[str, ...]

    @property
    def fields(self):
        """The operands that take bytes, in the order of the bytes."""
        names = (operand.partition(":")[0] for operand in self.operands)
        return [name for name in names if name in _FIELDS]

    @property
    def length(self):
        return 1 + sum(_FIELDS[name][2] for name in self.fields)


def _kind(operand):
    """(what the operand looks like in a program, what tells apart those that look the same)"""
    if operand in ("dir", "ext"):
        return "address", operand
    if operand == "rel":
        return "address", None
    if operand in ("#d8", "#d16"):
        return "#", None
    if operand[0] == "#":
        return "#", int(operand[1:])
    if operand.startswith("dir:"):
        return "dir:b", int(operand[4:])
    return operand, None


def _read_table():
    """Return {opcode: form} and {(mnemonic, *kinds): {what tells them apart: form}}."""
    by_opcode, by_kinds = {}, {}
    for opcode, name in enumerate(NAMES):
        if name is None:
            continue
        mnemonic, _, operands = name.partition(" ")
        form = _Form(opcode, tuple(operands.split(",")) if operands else ())
        kinds = [_kind(operand) for operand in form.operands]
        # No instruction has two operands that need telling apart.
        choice = next((choice for _, choice in kinds if choice is not None), None)
        by_opcode[opcode] = mnemonic, form
        by_kinds.setdefault((mnemonic, *(kind for kind, _ in kinds)), {})[choice] = form
    return by_opcode, by_kinds


_BY_OPCODE, _BY_KINDS = _read_table()
_MNEMONICS = {key[0] for key in _BY_KINDS}
_FIXED = {kind for key in _BY_KINDS for kind in key[1:]} - {"address", "#", "dir:b", "@IX+off"}


def _usage(written):
    """The operands that a mnemonic takes, for an error. The name stays as it was written."""
    mnemonic = ALIASES.get(written, written)
    found = []
    for name in NAMES:
        if name and name.split()[0] == mnemonic:
            text = re.sub(r"dir:\d", "dir:b", re.sub(r"#\d$", "#0 to #7", name))
            text = re.sub(r"\bR\d", "Ri", text).replace(mnemonic, written, 1)
            if text not in found:
                found.append(text)
    return "; ".join(found)


# ---- Expressions ----


class _Expression:
    """Works out one expression."""

    LEVELS = (("|",), ("^",), ("&",), ("<<", ">>"), ("+", "-"), ("*", "/", "%"))

    def __init__(self, text, names, here):
        self.names, self.here, self.depth = names, here, 0
        self.tokens = []
        at = 0
        text = text.strip()
        while at < len(text):
            match = _TOKEN.match(text, at)
            if not match:
                raise _Wrong(f"{text[at:].strip()[0]!r} doesn't belong in an expression")
            self.tokens.append(match.group(match.lastindex))
            at = match.end()
        if not self.tokens:
            raise _Wrong("a value is missing")
        self.tokens.reverse()

    def value(self):
        value = self.binary(0)
        if self.tokens:
            raise _Wrong(f"{self.tokens[-1]!r} doesn't belong there")
        return value

    def next_is(self, *tokens):
        return bool(self.tokens) and self.tokens[-1] in tokens

    def binary(self, level):
        if level == len(self.LEVELS):
            return self.unary()
        left = self.binary(level + 1)
        while self.next_is(*self.LEVELS[level]):
            operator = self.tokens.pop()
            left = _small(self.apply(operator, left, self.binary(level + 1)))
        return left

    @staticmethod
    def apply(operator, left, right):
        if operator in ("/", "%") and right == 0:
            raise _Wrong("division by zero")
        if operator in ("<<", ">>") and not 0 <= right < 32:
            raise _Wrong(f"a shift by {right}; 0 to 31 are possible")
        match operator:
            case "|":
                return left | right
            case "^":
                return left ^ right
            case "&":
                return left & right
            case "<<":
                return left << right
            case ">>":
                return left >> right
            case "+":
                return left + right
            case "-":
                return left - right
            case "*":
                return left * right
            case "/":
                return left // right
        return left % right

    def unary(self):
        self.depth += 1
        if self.depth > _DEEPEST:
            raise _Wrong("too many signs or parentheses inside each other")
        if not self.tokens:
            raise _Wrong("a value is missing at the end")
        token = self.tokens.pop()
        if token == "-":
            value = -self.unary()
        elif token == "+":
            value = self.unary()
        elif token == "~":
            value = ~self.unary()
        elif token == "(":
            value = self.closed()
        elif token == "$":
            if self.here is None:
                raise _Wrong("$ has no value before the first .org")
            value = self.here
        elif token[0].isdigit():
            value = _number(token)
        elif self.next_is("("):
            self.tokens.pop()
            value = _half(token, self.closed())
        elif token[0].isalpha() or token[0] == "_":
            if token not in self.names:
                raise _Unknown(token)
            value = self.names[token]
        else:
            raise _Wrong(f"a value is missing before {token!r}")
        self.depth -= 1
        return value

    def closed(self):
        value = self.binary(0)
        if not self.next_is(")"):
            raise _Wrong("a ) is missing")
        self.tokens.pop()
        return value


def _small(value):
    if abs(value) >= _MOST:
        raise _Wrong("a value is too large")
    return value


def _number(token):
    for pattern, digits, base in (
        (r"0[xX][0-9A-Fa-f]+", token[2:], 16),
        (r"[0-9][0-9A-Fa-f]*[hH]", token[:-1], 16),
        (r"0[bB][01]+", token[2:], 2),
        (r"[01]+[bB]", token[:-1], 2),
        (r"[0-9]+", token, 10),
    ):
        if re.fullmatch(pattern, token):
            if len(digits) > 40:  # Python refuses to read very long ones
                raise _Wrong("a value is too large")
            return _small(int(digits, base))
    raise _Wrong(f"{token} isn't a number; write 18, 0x12, 12H, 0b10010 or 10010B")


def _half(function, value):
    if function.lower() == "ext":
        raise _Wrong("ext( ) can only go around the whole of a 16-bit address")
    if function.lower() not in ("low", "high"):
        raise _Wrong(f"there is no function {function}; there are low( ) and high( )")
    value = _fitting(value, "#d16", f"{function}( )")
    return value & 0xFF if function.lower() == "low" else value >> 8 & 0xFF


def _fitting(value, field, name=None):
    low, high, _ = _DATA.get(field) or _FIELDS[field]
    if not low <= value <= high:
        limits = f"{low:#x} to {high:#x}" if low == 0 else f"{low} to {high}"
        text = f"{value} ({value:#x})" if value > 9 else str(value)
        raise _Wrong(f"{text} doesn't fit {name or field}, which takes {limits}")
    return value


# ---- The assembler ----


def assemble(source: str) -> Program:
    """Assemble a program. Raise AssemblyError at the first line that can't be."""
    if not isinstance(source, str):
        raise TypeError(f"a program is text, not {type(source).__name__}")
    lines = source.split("\n")
    work = _Assembler()
    number = 0
    try:
        for number, text in enumerate(lines, 1):
            if odd := _CONTROL.search(text.removesuffix("\r")):
                raise _Wrong(f"{ascii(odd[0])} inside a line; lines end with LF or CR LF")
            work.read(number, text.partition(";")[0].strip())
        memory = {}
        for number, addr, make in work.statements:
            memory.update(enumerate(make(), addr))
    except _Wrong as wrong:
        text = lines[number - 1].partition(";")[0].strip()
        raise AssemblyError(number, text, str(wrong)) from None
    return Program(joined(memory), work.labels)


class _Assembler:
    """The first pass, line by line. It gives everything an address.

    `statements` then has (line, address, function that gives the bytes), to be called once all
    names are known.
    """

    def __init__(self):
        self.names = {}
        self.labels = {}
        self.statements = []
        self.here = None  # the address of the next byte
        self.line = 0
        self.defined_on = {}  # name: line
        self.used_by = {}  # address: line

    def read(self, line, text):
        self.line = line
        while label := _LABEL.match(text):
            if self.here is None:
                raise _Wrong("there is no address yet: start with .org")
            self.define(label[1], self.here)
            self.labels[label[1]] = self.here
            text = text[label.end():].lstrip()
        if constant := _CONSTANT.fullmatch(text):
            self.define(constant[1], self.known(constant[2]))
        elif text:
            word, *rest = text.split(None, 1)
            equ = rest and re.fullmatch(r"equ\s+(.+)", rest[0], re.IGNORECASE)
            is_name = word[0] != "." and ALIASES.get(word.upper(), word.upper()) not in _MNEMONICS
            if equ and is_name:
                raise _Wrong(f"there is no equ; write {word} = {equ[1]}")
            operands = [part.strip() for part in rest[0].split(",")] if rest else []
            if "" in operands:
                raise _Wrong("an operand is missing beside a comma")
            if word[0] == ".":
                self.directive(word.lower(), operands)
            else:
                self.instruction(word.upper(), operands)

    def define(self, name, value):
        if name.upper() in _FIXED:
            raise _Wrong(f"{name} is a register, so nothing else can have that name")
        if name in self.names:
            raise _Wrong(f"{name} is already defined on line {self.defined_on[name]}")
        self.names[name] = value
        self.defined_on[name] = self.line

    def value(self, text, here):
        return _Expression(text, self.names, here).value()

    def known(self, text):
        """A value that is needed at once."""
        try:
            return self.value(text, self.here)
        except _Unknown as unknown:
            raise _Wrong(f"{unknown.name} isn't defined above this line") from None

    def place(self, length, make):
        """Give the next bytes their address."""
        addr = self.here
        if addr is None:
            raise _Wrong("there is no address yet: start with .org")
        if addr + length > 0x10000:
            raise _Wrong("this runs past address 0xffff")
        for at in range(addr, addr + length):
            if at in self.used_by:
                raise _Wrong(f"address {at:#06x} is already used by line {self.used_by[at]}")
            self.used_by[at] = self.line
        self.statements.append((self.line, addr, make))
        self.here = addr + length

    def directive(self, word, operands):
        if word == ".org":
            if len(operands) != 1:
                raise _Wrong(".org takes one address")
            self.here = _fitting(self.known(operands[0]), "ext", ".org")
        elif word in _DATA:
            if not operands:
                raise _Wrong(f"{word} takes at least one value")
            here, (_, _, size) = self.here, _DATA[word]

            def make():
                values = [_fitting(self.value(text, here), word) for text in operands]
                return b"".join(_field(value, size) for value in values)

            self.place(size * len(operands), make)
        else:
            raise _Wrong(f"there is no directive {word}; there are .org, .db and .dw")

    def instruction(self, written, operands):
        mnemonic = ALIASES.get(written, written)
        if mnemonic not in _MNEMONICS:
            raise _Wrong(f"there is no instruction {written}")
        kinds, texts = [], []
        for operand in operands:
            kind, text = _read_operand(operand)
            kinds.append(kind)
            texts += text
        forms = _BY_KINDS.get((mnemonic, *kinds))
        if forms is None:
            raise _Wrong(f"{written} doesn't take that; there is {_usage(written)}")
        if "dir" in forms or "ext" in forms:
            form, texts[0] = self.choose(forms, texts[0])  # no value comes before an address
            forms = {None: form}
        length = next(iter(forms.values())).length
        here = self.here

        def make():
            values = [self.value(text, here) for text in texts]
            form = forms.get(None)
            if form is None:  # the last value, a bit or a vector, is part of the opcode
                number = values.pop(1 if "dir:b" in kinds else 0)
                if number not in forms:
                    what = "bits" if "dir:b" in kinds else "vectors"
                    raise _Wrong(f"{number} isn't one of the {what} 0 to {max(forms)}")
                form = forms[number]
            data = bytes([form.opcode])
            for field, value in zip(form.fields, values, strict=True):
                if field == "rel":
                    value = _distance(value, here + length)
                data += _field(_fitting(value, field), _FIELDS[field][2])
            return data

        self.place(length, make)

    def choose(self, forms, text):
        """The form for an address, and the address without ext( )."""
        extended = _EXTENDED.fullmatch(text)
        if extended:
            if "ext" not in forms:
                raise _Wrong("there is no form with a 16-bit address for ext( )")
            return forms["ext"], extended[1]
        if len(forms) == 1:
            return next(iter(forms.values())), text
        try:
            is_direct = 0 <= self.value(text, self.here) <= 0xFF
        except _Unknown:
            is_direct = False
        return forms["dir" if is_direct else "ext"], text


def _read_operand(text):
    """Return what kind it is, and the expressions in it."""
    plain = "".join(text.split()).upper()
    if plain in _FIXED:
        return plain, []
    if text[0] == "#":
        return "#", [text[1:]]
    if text[0] == "@":
        if indexed := _INDEXED.fullmatch(text):
            return "@IX+off", [indexed[1]]
        raise _Wrong(f"{text} isn't an operand; there are @A, @EP, @IX+5 and @IX-5")
    if ":" in text:
        return "dir:b", text.split(":", 1)
    return "address", [text]


def _distance(target, next_addr):
    """From the next instruction to the target. Addresses go round at the end of memory."""
    _fitting(target, "ext", "an address")
    distance = (target - next_addr + 0x8000 & 0xFFFF) - 0x8000
    low, high, _ = _FIELDS["rel"]
    if not low <= distance <= high:
        raise _Wrong(
            f"{target:#06x} is {distance:+} bytes from the next instruction; "
            f"a branch reaches {low} to +{high}"
        )
    return distance


def _field(value, size):
    return (value & (1 << 8 * size) - 1).to_bytes(size, "big")


# ---- The disassembler ----


def decode(data: bytes, addr: int) -> Instruction:
    """The instruction at the start of data, which is at addr. Data may go on after it.

    An undefined opcode gives one byte of data. An instruction that goes on past the end of
    data, or past address ffff, gives all bytes there are as data.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError(f"decode takes bytes, not {type(data).__name__}")
    if type(addr) is not int or not 0 <= addr <= 0xFFFF:
        raise ValueError(f"addr must be 0 to 0xffff, not {addr!r}")
    data = bytes(data[: min(3, 0x10000 - addr)])
    if not data:
        raise ValueError("there is nothing to decode")
    if data[0] not in _BY_OPCODE:
        return _as_data(addr, data[:1])
    mnemonic, form = _BY_OPCODE[data[0]]
    if len(data) < form.length:
        return _as_data(addr, data)
    data = data[: form.length]
    operands, at = [], 1
    for operand in form.operands:
        field, colon, bit = operand.partition(":")
        if field in _FIELDS:
            size = _FIELDS[field][2]
            value = int.from_bytes(data[at : at + size], "big")
            at += size
            operand = _written(field, value, addr + form.length, form.opcode) + colon + bit
        operands.append(operand)
    return Instruction(addr, data, " ".join([mnemonic, ",".join(operands)]).rstrip(), False)


def disassemble(data: bytes, addr: int) -> list[Instruction]:
    """Everything in data, whose first byte is at addr, one instruction after the other."""
    if len(data) > 0x10000 - addr:
        raise ValueError(f"{len(data)} bytes at {addr:#06x} don't fit the address space")
    found = []
    at = 0
    while at < len(data):
        found.append(decode(data[at : at + 3], addr + at))
        at += len(found[-1].data)
    return found


def _written(field, value, next_addr, opcode):
    """An operand as text."""
    signed = value - 0x100 if value > 0x7F else value
    match field:
        case "#d8":
            return f"#{value:#04x}"
        case "#d16":
            return f"#{value:#06x}"
        case "dir":
            return f"{value:#04x}"
        case "@IX+off":
            return f"@IX{'-' if signed < 0 else '+'}{abs(signed):#04x}"
        case "rel":
            return f"{next_addr + signed & 0xFFFF:#06x}"
    # A small address would be assembled as a direct one, if there is such a form.
    is_small = value <= 0xFF and opcode in _HAS_DIRECT
    return f"ext({value:#06x})" if is_small else f"{value:#06x}"


_HAS_DIRECT = {forms["ext"].opcode for forms in _BY_KINDS.values() if {"dir", "ext"} <= set(forms)}


def _as_data(addr, data):
    return Instruction(addr, data, ".db " + ", ".join(f"{byte:#04x}" for byte in data), True)
