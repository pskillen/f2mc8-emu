"""Call one routine on an emulated MB95F636K and look at what it did.

Run `make` first, then, from the top of the checkout: python3 -m examples.call_routine
"""

from f2mc8emu import Machine

# Sends the byte in A out on P01, highest bit first, with a clock pulse on P00 for each bit.
SEND = bytes([
    0x88, 0x08,        #        MOV R0,#8       eight bits
    0x02,              # next:  ROLC A          the next bit goes to C
    0xA1, 0x00,        #        CLRB PDR0:1
    0xF8, 0x02,        #        BNC clock
    0xA9, 0x00,        #        SETB PDR0:1
    0xA8, 0x00,        # clock: SETB PDR0:0
    0xA0, 0x00,        #        CLRB PDR0:0
    0xD8,              #        DEC R0
    0xFC, 0xF2,        #        BNE next
    0x20,              #        RET
])  # fmt: skip
SET_UP = bytes([0x85, 0x01, 0x03, 0x20])  # MOV DDR0,#3 ; RET: P00 and P01 are outputs


def main():
    m = Machine("mb95f636k", {0x9000: SEND, 0x9100: SET_UP})
    m.call(0x9100, sp=0x0480)
    m.record_pins("P00", "P01")
    result = m.call(0x9000, a=0xA5)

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
