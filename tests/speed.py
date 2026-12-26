"""Measures how fast the C library runs.

    python3 -m tests.speed                  all programs
    python3 -m tests.speed --at-least 1     fail if one of them is slower than that

Each program runs 32 million cycles in one call, which is two seconds on a chip at 16 MHz.
The result is how many such seconds pass in a second of processor time: the best of three
runs, since other work on the computer can only slow it down.

"serial" is examples/terminal.py while bytes come in and go out all the time, at 38,400 baud.
"pair" is two of them, each of which sends back what the other has sent. A second of a pair is one
of both chips, so it can be half as fast at best, and --at-least leaves it out.
"""

import argparse
import sys
import time

from examples.terminal import program
from f2mc8emu import Machine
from f2mc8emu.asm import assemble
from f2mc8emu.pair import Pair

HERTZ = 16_000_000
SECONDS = 2
START = """
        .org 0xfffd
        .db 0
        .dw start
"""

PROGRAMS = {
    "memory": """
        .org 0x9000
start:  MOVW SP,#0x0480
        MOVW A,#0
        MOVW 0x90,A
loop:   CALL add
        JMP loop
add:    MOVW A,0x90
        INCW A
        MOVW 0x90,A
        MOV A,0x91
        MOV 0x0200,A
        RET
""",
    "port": """
        .org 0x9000
start:  MOV 0x01,#0xFF          ; port 0 is output
loop:   SETB 0x00:5
        CLRB 0x00:5
        MOV 0x00,#0x5A
        JMP loop
""",
    "scan": """
        .org 0x9000
start:  MOV A,#0xFF
        MOV 0x0FC3,A            ; AIDRL: port 0 can be read
loop:   MOV 0x01,#0x10          ; one column low after the other
        MOV A,0x00
        MOV 0x01,#0x20
        MOV A,0x00
        JMP loop
""",
    "mixed": """
        .org 0x9000
start:  MOVW SP,#0x0480
again:  MOVW IX,#0x9000         ; add up this program, a byte at a time
        MOV R0,#64
        MOVW A,#0
        MOVW 0x90,A
next:   MOV A,@IX+0
        CLRC
        ADDC A,0x91
        MOV 0x91,A
        BNC even
        INC R1
even:   INCW IX
        PUSHW A
        MOV A,#7
        MULU A
        CMP A,#0x40
        BLO small
        XOR A,#0x55
small:  MOV 0x92,A
        POPW A
        DEC R0
        BNZ next
        JMP again
""",
}


def speed(source):
    """Emulated seconds per second."""
    m = Machine(image=assemble(source + START))
    if source is PROGRAMS["mixed"]:
        m.ram[0x0100:0x0108] = bytes(8)
    if source is PROGRAMS["scan"]:
        for bit in range(8):
            m.pin(f"P0{bit}").pull(1)  # pins with something on the board are followed
    began = time.process_time()
    m.run_for(cycles=HERTZ * SECONDS)
    return SECONDS / (time.process_time() - began)


def serial_speed():
    m = Machine(image=program(["sio"]))
    port = m.serial("sio")
    m.run_for(ms=20)
    port.rx(b"a" * 7000, 38_400)
    began = time.process_time()
    m.run_for(ms=1000 * SECONDS)
    took = time.process_time() - began
    assert len(port.sent(38_400)) == 7000
    return SECONDS / took


def pair_speed():
    chips = [Machine(image=program(["sio"])) for _ in range(2)]
    for m in chips:
        m.serial("sio")
    pair = Pair(*chips, to_second={"P15": "P16"}, to_first={"P15": "P16"})
    pair.run_for(20)
    chips[0].serial("sio").rx(b"a", 38_400)
    began = time.process_time()
    pair.run_for(1000 * SECONDS)
    took = time.process_time() - began
    assert len(chips[1].serial("sio").sent(38_400)) > 1000
    return SECONDS / took


def main():
    parser = argparse.ArgumentParser(prog="python3 -m tests.speed")
    parser.add_argument("--at-least", type=float, default=0, metavar="N")
    options = parser.parse_args()

    slow = []
    measured = {name: lambda source=source: speed(source) for name, source in PROGRAMS.items()}
    for name, measure in {**measured, "serial": serial_speed, "pair": pair_speed}.items():
        best = max(measure() for _ in range(3))
        print(f"{name:<10} {best:6.2f} emulated seconds per second", flush=True)
        if best < options.at_least and name != "pair":
            slow.append(name)
    if slow:
        sys.exit(f"slower than {options.at_least}: {', '.join(slow)}")


if __name__ == "__main__":
    main()
