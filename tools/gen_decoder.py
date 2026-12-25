"""Turn isa/f2mc8fx.toml into the C decoder table.

Usage: gen_decoder.py isa/f2mc8fx.toml decoder.h
"""

import re
import sys
import tomllib

MOST_CYCLES = 17                 # DIVU A
LENGTHS = {
    "-": 1, "t": 1, "at": 1, "ep": 1, "reg": 1, "vector": 1,
    "d8": 2, "dir": 2, "ix": 2, "rel": 2, "dir:b": 2, "ep,d8": 2, "reg,d8": 2,
    "d16": 3, "ext": 3, "target": 3, "dir,d8": 3, "ix,d8": 3, "dir:b,rel": 3,
}
FLAGS = (("H", "HheE-"), ("N", "N-"), ("Z", "Z-"), ("V", "V0-"), ("C", "C01-"))
BITS = {"N": 8, "Z": 4, "V": 2, "C": 1}
H_RULES = {
    "H": "H_PROMISED", "h": "H_COMPUTED", "-": "H_KEPT", "e": "H_KEPT_IF_0", "E": "H_KEPT_IF_1",
}
T_RULES = {"-": "T_KEPT", "AL": "T_FROM_AL", "A": "T_FROM_A", "result": "T_RESULT"}
AH_RULES = {"-": "AH_KEPT", "word": "AH_WORD", "AL": "AH_FROM_AL"}
DATA = (
    "-", "read", "read word", "write", "write word", "modify",
    "push", "pop", "pop pop", "vector push",
)

# Each has its case in src/cpu.c, and the compiler insists on it.
OPERATIONS = (
    "nothing", "undefined", "load", "add", "subtract", "compare", "and", "or", "xor",
    "rotate_left", "rotate_right", "adjust_add", "adjust_subtract", "increment", "decrement",
    "store", "store_t", "store_d8", "load_word", "add_word", "subtract_word", "compare_word",
    "and_word", "or_word", "xor_word", "store_word", "store_word_t", "multiply", "divide",
    "a_to_sp", "a_to_ix", "a_to_ep", "a_to_ps", "pc_to_a", "sp_to_a", "ix_to_a", "ep_to_a",
    "ps_to_a", "d16_to_sp", "d16_to_ix", "d16_to_ep", "swap", "exchange_t", "exchange_pc",
    "exchange_sp", "exchange_ix", "exchange_ep", "increment_a", "decrement_a", "increment_sp",
    "decrement_sp", "increment_ix", "decrement_ix", "increment_ep", "decrement_ep", "set_bit",
    "clear_bit", "branch_bit_clear", "branch_bit_set", "set_i", "clear_i", "branch_c_clear",
    "branch_c_set", "branch_n_clear", "branch_n_set", "branch_z_clear", "branch_z_set",
    "branch_not_less", "branch_less", "jump_a", "jump", "call", "call_vector", "return",
    "return_interrupt", "push_a", "push_ix", "pop_a", "pop_ix",
)


def symbol(prefix, text):
    text = "none" if text == "-" else text
    return prefix + re.sub(r"[^a-z0-9]+", "_", text.lower()).upper()


def read_rows(text):
    """Return {opcode: row as a dict}, or raise ValueError."""
    names = ("code", "name", "form", "length", "cycles", "flags", "t", "ah", "data", "op")
    rows = {}
    for group in tomllib.loads(text)["group"]:
        pages = group.get("pages")
        if not pages or not all(isinstance(page, int) and page > 0 for page in pages):
            raise ValueError(f"group {group.get('title')!r} cites no pages")
        for values in group["rows"]:
            row = dict(zip(names, values, strict=True))
            check(row)
            if row["code"] in rows:
                raise ValueError(f"opcode {row['code']:#04x} appears twice")
            rows[row["code"]] = row
    missing = [f"{code:#04x}" for code in range(256) if code not in rows]
    if missing:
        raise ValueError(f"missing opcodes: {', '.join(missing)}")
    return rows


def check(row):
    where = f"opcode {row['code']:#04x} ({row['name']})"
    if not 0 <= row["code"] <= 255:
        raise ValueError(f"{where}: opcode out of range")
    if LENGTHS.get(row["form"]) != row["length"]:
        raise ValueError(f"{where}: form {row['form']!r} doesn't have length {row['length']}")
    if len(row["flags"]) != 5 or any(
        flag not in allowed for flag, (_, allowed) in zip(row["flags"], FLAGS)
    ):
        raise ValueError(f"{where}: bad flags {row['flags']!r}")
    for column, allowed in (("t", T_RULES), ("ah", AH_RULES), ("data", DATA), ("op", OPERATIONS)):
        if row[column] not in allowed:
            raise ValueError(f"{where}: bad {column} {row[column]!r}")
    counts = row["cycles"] if isinstance(row["cycles"], list) else [row["cycles"]]
    if len(counts) != (2 if row["form"] == "rel" else 1) or any(
        type(count) is not int or not 1 <= count <= MOST_CYCLES for count in counts
    ):
        raise ValueError(f"{where}: bad cycles {row['cycles']!r}")


def c_row(row):
    computed = ones = changed = 0
    for flag, (name, _) in zip(row["flags"][1:], FLAGS[1:]):
        if flag != "-":
            changed |= BITS[name]
        if flag == name:
            computed |= BITS[name]
        if flag == "1":
            ones |= BITS[name]
    cycles = row["cycles"] if isinstance(row["cycles"], list) else [row["cycles"]] * 2
    fields = (
        symbol("OP_", row["op"]), symbol("FORM_", row["form"]), symbol("DATA_", row["data"]),
        T_RULES[row["t"]], AH_RULES[row["ah"]], H_RULES[row["flags"][0]],
        row["length"], *cycles, changed, computed, ones,
    )
    text = ", ".join(str(field) for field in fields)
    return f"    /* {row['code']:02X} {row['name']} */ {{{text}}},"


def enum(name, members):
    return f"enum {name} {{\n" + "".join(f"    {member},\n" for member in members) + "};\n"


def generate(text):
    rows = read_rows(text)
    ordered = [rows[code] for code in range(256)]
    parts = [
        "/* Made by tools/gen_decoder.py from isa/f2mc8fx.toml. Don't edit. */\n",
        enum("op", [symbol("OP_", op) for op in OPERATIONS]),
        enum("form", [symbol("FORM_", form) for form in LENGTHS]),
        enum("data", [symbol("DATA_", data) for data in DATA]),
        enum("t_rule", T_RULES.values()),
        enum("ah_rule", AH_RULES.values()),
        enum("h_rule", H_RULES.values()),
        "struct row {\n"
        "    uint8_t op, form, data, t, ah, h, length, cycles, cycles_taken;\n"
        "    uint8_t changed, computed, ones; /* N, Z, V, C as in the CCR */\n"
        "};\n",
        "static const struct row rows[256] = {\n"
        + "\n".join(c_row(row) for row in ordered)
        + "\n};\n",
    ]
    return "\n".join(parts)


def main():
    source, target = sys.argv[1:]
    with open(source, encoding="utf-8") as file:
        output = generate(file.read())
    with open(target, "w", encoding="utf-8") as file:
        file.write(output)


if __name__ == "__main__":
    main()
