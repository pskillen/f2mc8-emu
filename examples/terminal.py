"""A whole small program: a keypad, a serial port, a tick and a watchdog, at 16 MHz.

A pressed key is sent as its character, and each letter that comes in is sent back as a capital
or, if it was one, as a small letter. Run `make` first, then, from the top of the checkout:
python3 -m examples.terminal
"""

from examples.keypad import Keypad
from f2mc8emu import Expect, Machine, Peer, Send
from f2mc8emu.asm import assemble

LABELS = ("123", "456", "789", "*0#")
ROWS = ("P62", "P63", "P64", "P65")
COLUMNS = ("P05", "P06", "P07")
RATES = {"sio": 38_400, "lin": 9_600}

START = """
PDR0  = 0x00
PLLC  = 0x06
SYCC  = 0x07
TBTC  = 0x0A
WDTC  = 0x0C
PDR6  = 0x16
DDR6  = 0x17
PUL0  = 0x2C
ILR1  = 0x7A
ILR4  = 0x7D
AIDRL = 0x0FC3

TICKS = 0x90                    ; 1: a tick has come
KEY   = 0x91                    ; the number of the key that was down at the last tick, or FF
LINES = 0x92

        .org 0xFFBE
        .db 0xA5, 0x96          ; the program starts the watchdog, not the hardware
        .org 0xFFD4
        .dw tick                ; IRQ19, the time-base timer
        .org 0xFFFD
        .db 0
        .dw start

        .org 0x9000
start:  MOVW SP, #0x0480
        MOV PLLC, #0x60         ; the main CR clock times 4,
        MOV SYCC, #0x1C         ; without a divider
clock:  MOV A, SYCC
        AND A, #0xE0
        CMP A, #0xE0
        BNE clock               ; until it runs

        MOV A, #0xFF
        MOV AIDRL, A
        MOV PUL0, A
        MOV PDR6, #0
        MOV TICKS, #0
        MOV KEY, #0xFF
        MOV ILR1, #0x7D         ; the serial ports before the tick
        MOV ILR4, #0xBF
"""

MAIN = """
        MOV TBTC, #0x46         ; a tick each 2^16 cycles, 4.096 ms
        MOV WDTC, #0x25         ; the watchdog, on the sub-CR clock
        SETI

main:   BBC TICKS:0, polled
        MOV TICKS, #0
        MOV WDTC, #0x25
        CALL scan
        CMP A, KEY
        BEQ polled
        MOV KEY, A
        CMP A, #0xFF
        BEQ polled
        MOVW A, #0
        MOV A, KEY
        MOVW A, #keys
        CLRC
        ADDCW A
        MOVW IX, A
        MOV A, @IX+0
{send_all}
polled:
{answer_all}
        JMP main

tick:   MOV TBTC, #0x46         ; clears the flag
        MOV TICKS, #1
        RETI

; Returns the number of the pressed key in A. FF: none.
scan:   MOV R0, #0
        MOV R1, #0b00000100     ; the row, the only output of port 6
next:   MOV A, R1
        MOV DDR6, A
        MOV A, PDR0
        AND A, #0xE0
        CMP A, #0xE0
        BNE found
        INC R0
        INC R0
        INC R0
        MOV A, R1
        CLRC
        ROLC A
        MOV R1, A
        CMP A, #0b01000000
        BNE next
        MOV R0, #0xFF
        JMP done
found:  MOV LINES, A
        BBC LINES:5, done
        INC R0
        BBC LINES:6, done
        INC R0
done:   MOV DDR6, #0
        MOV A, R0
        RET

keys:   .db {keys}
"""

# What differs between the ports: addresses, bits and the set-up. MN702-00009 p. 215-257, 474-491
PORTS = {
    "sio": {
        "code": 0xA000, "vector": 0xFFF2, "status": 0x58, "sent": 0, "errors": 0x38, "ring": 0x0120,
        "read": 0x5A, "write": 0x59, "at": 0x94,
        "set_up": """
        MOV 0x56, #0x0C         ; SMC10: 8 bits, no parity, 1 stop bit
        MOV A, #104
        MOV 0x0FBF, A           ; BRSR0: 16 MHz / 104 / 4 is 38,462
        MOV A, #0x04
        MOV 0x0FBE, A           ; PSSR0
        MOV 0x57, #0x7C         ; SMC20: both directions, and a request for each byte
""",
        "clear": "MOV 0x57, #0x5C",
    },
    "lin": {
        "code": 0xA400, "vector": 0xFFEC, "status": 0x52, "sent": 3, "errors": 0xE0, "ring": 0x0110,
        "read": 0x53, "write": 0x53, "at": 0x98,
        "set_up": """
        MOVW A, #1666
        MOVW 0x0FBC, A          ; BGR1 and BGR0: 16 MHz / 1667 is 9,598
        MOV 0x51, #0x05         ; SMR: asynchronous, reset, and the output on its pin
        MOV 0x50, #0x17         ; SCR: 8 bits, no parity, 1 stop bit, both directions
        MOV 0x52, #0x02         ; SSR: a request for each byte
""",
        # RXE goes to 0 and back, or a line that stays low would be the next start bit: p. 260
        "clear": "MOV 0x50, #0x15\n        MOV 0x50, #0x17",
    },
}

# A byte goes from the interrupt to the main program through a ring of 16.
PORT = """
{p}_in  = {at}                  ; the addresses at which the ring is filled and emptied
{p}_out = {at} + 2

        .org {vector}
        .dw {p}_rx
        .org {code}
{p}_rx: PUSHW A
        XCHW A, T
        PUSHW A
        MOVW A, IX
        PUSHW A
        MOV A, {status}
        AND A, #{errors}
        BNE {p}_bad
        MOVW A, {p}_in
        MOVW IX, A
        MOV A, {read}
        MOV @IX+0, A
        MOV A, {p}_in + 1
        INCW A
        AND A, #0x0F
        OR A, #low({ring})
        MOV {p}_in + 1, A
        JMP {p}_end
{p}_bad:
        {clear}
        MOV A, {read}
{p}_end:
        POPW A
        MOVW IX, A
        POPW A
        XCHW A, T
        POPW A
        RETI

{p}_send:
        BBC {status}:{sent}, {p}_send
        MOV {write}, A
        RET

{p}_answer:
        MOV A, {p}_out + 1
        CMP A, {p}_in + 1
        BEQ {p}_none
        MOVW A, {p}_out
        MOVW IX, A
        MOV A, @IX+0
        XOR A, #0x20
        CALL {p}_send
        MOV A, {p}_out + 1
        INCW A
        AND A, #0x0F
        OR A, #low({ring})
        MOV {p}_out + 1, A
{p}_none:
        RET

{p}_set_up:
        MOVW A, #{ring}
        MOVW {p}_in, A
        MOVW {p}_out, A
{set_up}
        RET
"""


def program(ports):
    """The program for these serial ports, "sio", "lin" or both."""
    def call_all(what):
        return "\n".join(f"        CALL {port}_{what}" for port in ports)

    return assemble(
        START + call_all("set_up")
        + MAIN.format(send_all=call_all("send"), answer_all=call_all("answer"),
                      keys=", ".join(str(ord(label)) for label in "".join(LABELS)))
        + "".join(PORT.format(p=port, **PORTS[port]) for port in ports)
    )


def main():
    m = Machine("mb95f636k", program(["sio"]))
    keypad = Keypad(LABELS, COLUMNS, ROWS)
    keypad.attach(m)
    peer = Peer("sio", [Expect(b"5"), Send(b"Hello"), Expect(b"hELLO")], RATES["sio"])
    peer.attach(m)
    m.at(m.time_ps + 20 * 10**9, lambda machine: keypad.press(machine, "5"))
    peer.finish(m)
    print(f"the chip sent {m.serial('sio').sent(RATES['sio']).decode()}")


if __name__ == "__main__":
    main()
