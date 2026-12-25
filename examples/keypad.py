"""A matrix keypad on an emulated MB95F636K, and a program that scans it.

Run `make` first, then, from the top of the checkout: python3 -m examples.keypad
"""

from f2mc8emu import Device, Machine
from f2mc8emu.asm import assemble


class Keypad(Device):
    """Keys at the crossings of columns and rows: a pressed key connects its two wires.

    `labels` has a string or a list for each row, with a label for each column. It makes no
    difference which of the two sides the program drives, and pressed keys connect as many
    wires as they would on the board: three corners of a rectangle also make the fourth.

    A line has the level that the chip drives onto a connected one, and none if the chip drives
    none of them; so the inputs need pull-ups, or whatever the board has there. If the chip
    drives two connected lines against each other, the run stops with `pin-conflict`: that is
    what the short would be on the board. Resistors don't act through a key here: a line with one
    doesn't lift a connected line without.
    """

    def __init__(self, labels, columns, rows):
        self.columns, self.rows = tuple(columns), tuple(rows)
        self.crossings = {
            label: (column, row)
            for row, line in zip(rows, labels, strict=True)
            for column, label in zip(columns, line, strict=True)
        }
        if len(self.crossings) != len(self.columns) * len(self.rows):
            raise ValueError("two keys have the same label")
        self.pressed = set()

    def attach(self, machine):
        machine.attach(self, *self.columns, *self.rows)
        self.connect(machine)

    def press(self, machine, label):
        self.crossings[label]  # a KeyError for a key that isn't there
        self.pressed.add(label)
        self.connect(machine)

    def release(self, machine, label):
        self.pressed.remove(label)
        self.connect(machine)

    def on_pin(self, machine, change):
        self.connect(machine)

    def connect(self, machine):
        """Give each line what the lines connected to it have."""
        for group in self.groups():
            pins = [machine.pin(name) for name in group]
            outputs = {pin.output for pin in pins} - {None}
            # Two outputs that differ: low wins on the other pins, and at the high one both show.
            level = min(outputs, default=None)
            for pin in pins:
                if level is None or pin.output == level or len(group) == 1:
                    pin.release()
                else:
                    pin.drive(level)

    def groups(self):
        """The lines, in lists of those that pressed keys connect."""
        groups = {name: [name] for name in (*self.columns, *self.rows)}
        for label in sorted(self.pressed):
            one, other = (groups[name] for name in self.crossings[label])
            if one is not other:
                one.extend(other)
                groups.update(dict.fromkeys(other, one))
        return list({id(group): group for group in groups.values()}.values())


PROGRAM = assemble("""
PDR0  = 0x00                    ; P00 to P03 are the rows, P04 to P07 the columns
DDR0  = 0x01
PUL0  = 0x2C
AIDRL = 0x0FC3

        .org 0x9000
set_up: MOV A, #0xFF
        MOV PUL0, A             ; a line that nothing connects to ground is high
        MOV AIDRL, A            ; these are analogue pins, which can't be read after a reset
        MOV PDR0, #0
        RET

; Returns the number of the pressed key in A: 0 to 3 in the first row, and so on. FF: none.
scan:   MOV R0, #0              ; the number
        MOV R1, #0b00010000     ; the column, the only output: with two keys in a row, two
next:   MOV A, R1               ; outputs would work against each other
        MOV DDR0, A             ; low
        MOV A, PDR0             ; the answer is there already
        AND A, #0x0F
        CMP A, #0x0F
        BNE found
        INC R0
        MOV A, R1
        CLRC
        ROLC A
        MOV R1, A
        BNC next                ; after P07 the bit falls out
        MOV R0, #0xFF
        JMP done
row:    INC R0                  ; the next row has numbers higher by four
        INC R0
        INC R0
        INC R0
found:  RORC A                  ; its bit, the lowest first
        BC row
done:   MOV DDR0, #0
        MOV A, R0
        RET
""")

LABELS = ("123A", "456B", "789C", "*0#D")
ROWS = ("P00", "P01", "P02", "P03")
COLUMNS = ("P04", "P05", "P06", "P07")


def main():
    m = Machine("mb95f636k", PROGRAM)
    keypad = Keypad(LABELS, COLUMNS, ROWS)
    keypad.attach(m)
    m.call(PROGRAM.labels["set_up"], sp=0x0480)
    for label in "2580":
        keypad.press(m, label)
        number = m.call(PROGRAM.labels["scan"]).a & 0xFF
        keypad.release(m, label)
        print(f"pressed {label}, the program read {''.join(LABELS)[number]}")
    print(f"nothing pressed: {m.call(PROGRAM.labels['scan']).a & 0xFF:02x}")


if __name__ == "__main__":
    main()
