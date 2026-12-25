"""Call one routine on an emulated MB95F636K and look at what it did.

Run `make` first, then, from the top of the checkout: python3 -m examples.call_routine
"""

from f2mc8emu import Machine
from f2mc8emu.asm import assemble

PROGRAM = assemble("""
PDR0 = 0x00                     ; port 0: its pins' levels, and their direction
DDR0 = 0x01

        .org 0x9000
; Sends the byte in A out on P01, highest bit first, with a clock pulse on P00 for each bit.
send:   MOV R0, #8
next:   ROLC A                  ; the next bit goes to C
        CLRB PDR0:1
        BNC clock
        SETB PDR0:1
clock:  SETB PDR0:0
        CLRB PDR0:0
        DEC R0
        BNE next
        RET

set_up: MOV DDR0, #0b11         ; P00 and P01 are outputs
        RET
""")


def main():
    m = Machine("mb95f636k", PROGRAM)
    m.call(PROGRAM.labels["set_up"], sp=0x0480)
    m.record_pins("P00", "P01")
    result = m.call(PROGRAM.labels["send"], a=0xA5)

    data, sent = 0, 0
    for change in m.log:
        if change.pin == "P01":
            data = change.level
        elif change.level == 1:
            sent = sent << 1 | data
    print(f"sent {sent:02x} in {result.instructions} instructions, {len(m.log)} pin changes")
    print(f"{result.cycles} cycles by the manual's tables, {result.cycles_with_extras} with extras")


if __name__ == "__main__":
    main()
