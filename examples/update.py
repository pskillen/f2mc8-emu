"""A loader that takes a new program over a serial port, and a search for the moment that breaks it.

The loader sits in the upper bank of flash and is never erased. The lower bank has two slots of 2 KB
for programs: the loader starts the newest that is whole, and writes a new one over the other. So
one of them is whole at any time, whenever the power goes. Run `make` first, then, from the top of
the checkout: python3 -m examples.update
"""

from f2mc8emu import Answer, Expect, Machine, Peer, Send
from f2mc8emu.asm import assemble
from f2mc8emu.sweep import sweep

RATE = 19_200  # a byte takes 521 us, and writing one to flash at most 272
SLOTS = {b"A": 0x1000, b"B": 0x1800}
OLD, NEW = b"old\n", b"new\n"
MS = 10**9

# A slot has a number, which goes up with each update, a count, a CRC of that and the program, and
# the program. Pages of MN702-00009: commands 539, FSR 566, SWRE0 569, UART/SIO 462.
LOADER = """
PLLC  = 0x06
SYCC  = 0x07
SMC10 = 0x56
SMC20 = 0x57
SSR0  = 0x58
TDR0  = 0x59
RDR0  = 0x5A
FSR   = 0x72
SWRE0 = 0x73
PSSR0 = 0x0FBE
BRSR0 = 0x0FBF

VALUE = 0x90
CRC   = 0x92                    ; and 93
WAIT  = 0x94                    ; and 95
LEFT  = 0x96
SLOT  = 0x98                    ; and 99: of the program to start, or 0
NEXT  = 0x9A                    ; and 9B: of the one to write
NUMBER = 0x9C

ASCII_A = 0x41
ASCII_B = 0x42
ASCII_K = 0x4B
ASCII_U = 0x55

        .org 0xFFBC
        .db 0x14, 0x10, 0xA5, 0x96
        .org 0xFFFD
        .db 0
        .dw start

        .org 0x8000
        JMP send                ; for the programs in the slots
start:  MOVW SP, #0x0480
        MOV PLLC, #0x60         ; the main CR clock times 4
        MOV SYCC, #0x1C
clock:  MOV A, SYCC
        AND A, #0xE0
        CMP A, #0xE0
        BNE clock
        MOV A, #208
        MOV BRSR0, A            ; 16 MHz / 208 / 4 is 19,231
        MOV A, #0x04
        MOV PSSR0, A
        MOV SMC10, #0x0C        ; 8 bits, no parity, 1 stop bit
        MOV SMC20, #0x78        ; both directions, no interrupts
        MOV FSR, #0x02          ; flash can be written,
        MOV SWRE0, #0x03        ; but only the two slots

again:  CALL choose
        MOVW A, #20000
        CALL listen             ; about 20 ms for a "U"
        BC run
        CMP A, #ASCII_U
        BEQ update
run:    MOVW A, SLOT
        BEQ again
        MOVW IX, A
        MOVW A, IX
        MOVW A, #4
        CLRC
        ADDCW A
        JMP @A

update: MOVW A, NEXT
        MOVW IX, A
        CALL erase
        MOV A, #ASCII_A
        MOV VALUE, A
        MOV A, NEXT             ; 10 or 18
        CMP A, #0x10
        BEQ ask
        MOV VALUE, #ASCII_B
ask:    MOVW A, IX
        MOVW EP, A
        MOV A, VALUE
        CALL send
        MOV A, NUMBER
        CALL write              ; +0
        CALL take               ; +1: the count
        BC again
        MOV A, VALUE
        MOV LEFT, A
        INCW EP
        INCW EP
body:   CALL take               ; from +4 on
        BC again
        MOV A, LEFT
        DECW A
        MOV LEFT, A
        CMP A, #0
        BNE body
        MOVW A, IX
        MOVW EP, A
        INCW EP
        INCW EP
        CALL take               ; +2 and +3, last of all: only now the slot is whole
        BC again
        CALL take
        BC again
        CALL whole
        BC again                ; it is asked for again by another "U"
        MOV A, #ASCII_K
        CALL send
        JMP again

; Puts the next byte that comes at EP, and moves EP on. C: none came.
take:   MOVW A, #0xFFFF
        CALL listen
        BC taken
        CALL write
        CLRC
taken:  RET

; Returns the next byte from the other side in A. C: none came in time, or a bad one.
listen: MOVW WAIT, A
idle:   MOV A, SSR0
        AND A, #0x38
        BNE bad
        BBS SSR0:2, got
        MOVW A, WAIT
        DECW A
        MOVW WAIT, A
        BNE idle
        SETC
        RET
bad:    MOV SMC20, #0x58        ; clears the errors
        MOV A, RDR0
        SETC
        RET
got:    MOV A, RDR0
        CLRC
        RET

; Sends A.
send:   BBC SSR0:0, send
        MOV TDR0, A
        RET

; Writes A to flash at EP, and moves EP on.
write:  MOV VALUE, A
        CALL unlock
        MOV A, #0xA0
        MOV 0x1AAA, A
        MOV A, VALUE
        MOV @EP, A
        INCW EP
        JMP ready

; Erases the slot at IX.
erase:  CALL unlock
        MOV A, #0x80
        MOV 0x1AAA, A
        CALL unlock2
        MOV A, #0x30
        MOV @IX+0, A
ready:  BBC FSR:5, ready
        MOV FSR, #0x02
        RET

unlock: MOV A, #0xF0
        MOV 0x1000, A
unlock2:
        MOV A, #0xAA
        MOV 0x1AAA, A
        MOV A, #0x55
        MOV 0x1554, A
        RET

; Sets SLOT to the newest one that is whole, NEXT to the other, and NUMBER to the next number.
choose: MOVW A, #0
        MOVW SLOT, A
        MOVW A, #0x1000
        MOVW NEXT, A
        MOV NUMBER, #1
        MOVW IX, #0x1000
        CALL whole
        BC other
        MOVW A, #0x1000
        MOVW SLOT, A
        MOVW A, #0x1800
        MOVW NEXT, A
        MOV A, @IX+0
        INCW A
        MOV NUMBER, A
other:  MOVW IX, #0x1800
        CALL whole
        BC chosen
        MOVW A, SLOT
        BEQ second
        MOV A, @IX+0            ; is it one more than the first?
        CMP A, NUMBER
        BNE chosen
second: MOVW A, #0x1800
        MOVW SLOT, A
        MOVW A, #0x1000
        MOVW NEXT, A
        MOV A, @IX+0
        INCW A
        MOV NUMBER, A
chosen: RET

; Whether the slot at IX has a whole program. C: it hasn't.
whole:
"""

CHECK = """
        MOVW A, #0xFFFF
        MOVW CRC, A
        MOV A, @IX+1
        CMP A, #0
        BEQ broken
        MOV LEFT, A
        CALL add
        MOVW A, IX
        MOVW A, #4
        CLRC
        ADDCW A
        MOVW EP, A
sum:    MOV A, @EP
        CALL add
        INCW EP
        MOV A, LEFT
        DECW A
        MOV LEFT, A
        CMP A, #0
        BNE sum
        MOVW A, @IX+2
        MOVW A, CRC
        CMPW A
        BNE broken
        CLRC
        RET
broken: SETC
        RET

add:    XOR A, CRC
        MOV CRC, A
        MOV R0, #8
bit:    CLRC
        MOV A, CRC + 1
        ROLC A
        MOV CRC + 1, A
        MOV A, CRC
        ROLC A
        MOV CRC, A
        BNC none
        XOR A, #0x10
        MOV CRC, A
        MOV A, CRC + 1
        XOR A, #0x21
        MOV CRC + 1, A
none:   DEC R0
        BNE bit
        RET
"""

# The mistake: a slot with a count is taken for whole, whether the rest has come or not.
NO_CHECK = """
        MOV A, @IX+1
        CMP A, #0xFF
        BEQ broken
        CLRC
        RET
broken: SETC
        RET
"""

PROGRAM = """
        .org {slot} + 4
        MOVW IX, #text
next:   MOV A, @IX+0
        CMP A, #0
        BEQ stop
        CALL 0x8000             ; the loader's send
        INCW IX
        JMP next
stop:   JMP stop
text:   .db {text}, 0
"""


def crc16(data):
    """CRC-16 with the polynomial 1021, begun with FFFF."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = crc << 1 ^ (0x11021 if crc & 0x8000 else 0)
    return crc


def package(slot, text):
    """What the other side sends for a slot: the count, the program made for it, and the CRC."""
    pieces = assemble(PROGRAM.format(slot=slot, text=", ".join(map(str, text))))
    program = bytes([sum(map(len, pieces.values()))]) + b"".join(pieces.values())
    return program + crc16(program).to_bytes(2)


def chip(checks=True, **settings):
    """A chip with the loader and the old program in its first slot."""
    count, *program, high, low = package(SLOTS[b"A"], OLD)
    slot = bytes([1, count, high, low, *program])
    loader = assemble(LOADER + (CHECK if checks else NO_CHECK))
    # strict: stop at what a chip may refuse, so that a test of the loader hears of it
    machine = Machine(image={**loader, SLOTS[b"A"]: slot}, **{"strict": True, **settings})
    machine.serial("sio")
    return machine


def sender():
    """The other side: it offers an update, sends what the loader asks for, and hears the result."""
    packages = {name: package(slot, NEW) for name, slot in SLOTS.items()}
    return Peer("sio", [
        Send(b"U", after_ms=2), Answer(1, packages.get), Expect(b"K"), Expect(NEW),
    ], RATE)


def starts_a_program(machine, programs=(OLD, NEW)):
    """After a cut the chip has to start one of these programs, and take an update."""
    machine.run_for(ms=60)
    said = machine.serial("sio").sent(RATE, since=machine.reset_ps)
    if said not in programs:
        raise AssertionError(f"the chip says {said}")
    machine.reset("pin")
    again = sender()
    again.attach(machine)
    again.finish(machine)


def try_it(checks=True, points=40, cause="power-on", slot=b"B", **settings):
    """Cut or reset the chip at so many points of an update. Returns what the sweep has found.

    slot: the one that the update goes to. For A the chip gets another before it, which goes to B:
    then both hold the new program, and the old one must not come back.
    """
    machine = chip(checks)
    programs = (OLD, NEW)
    if slot == b"A":
        before = sender()
        before.attach(machine)
        before.finish(machine)
        machine.reset("pin")
        programs = (NEW,)
    peer = sender()
    peer.attach(machine)

    def cut(machine, unknown):
        peer.stop(machine)  # as if both had lost their power
        machine.reset(cause, unknown=unknown)

    return sweep(machine, done=lambda machine: peer.done, cut=cut, points=points,
                 check=lambda machine: starts_a_program(machine, programs), **settings)


def main():
    for slot in SLOTS:
        print(f"With a CRC, into slot {slot.decode()}:", try_it(slot=slot))
    print("Without:", try_it(checks=False))


if __name__ == "__main__":
    main()
