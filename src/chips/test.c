/*
 * A chip that nobody makes, for this project's own tests: a port, interrupt levels and
 * two of src/blocks/test.c, which hold the same request with their second lines. Both
 * can claim P07, and the second listens to a pin that the first one's events move. PB3 is
 * an open-drain pin. The pins of port 0 have analogue inputs, which a reset leaves switched
 * off on the real chips and on here.
 */
#include "../blocks/blocks.h"

enum { UNMODELLED, INTERRUPTS, PORT, TEST_A, TEST_B };
enum { PORT_0, PORT_A, PORT_B };

static const uint8_t pins_a[TEST_ROLES] = {
    PIN(PORT_A, 0), PIN(PORT_A, 1), PIN(PORT_A, 2), PIN(PORT_A, 3),
    [TEST_PIN_OUT] = PIN(PORT_0, 7), [TEST_PIN_IN] = PIN(PORT_0, 6),
};
static const uint8_t pins_b[TEST_ROLES] = {
    PIN(PORT_B, 0), PIN(PORT_B, 1), PIN(PORT_B, 2), PIN(PORT_B, 3),
    [TEST_PIN_OUT] = PIN(PORT_0, 7), [TEST_PIN_IN] = PIN(PORT_A, 0),
};

static const struct use uses[] = {
    [UNMODELLED] = {&f2mc8_unmodelled, {NO_LINE, NO_LINE}, NULL},
    [INTERRUPTS] = {&f2mc8_interrupts, {NO_LINE, NO_LINE}, NULL},
    [PORT] = {&f2mc8_port, {NO_LINE, NO_LINE}, NULL},
    [TEST_A] = {&f2mc8_test, {2, 9}, pins_a},
    [TEST_B] = {&f2mc8_test, {5, 9}, pins_b},
};

#define R(addr, name, reset, use, reg) [SLOT(addr)] = {name, reset, 0x00, 0x00, use, reg}
#define TEST(addr, port_addr, name, use) \
    R(addr, "DLYH" name, 0x00, use, TEST_DELAY_HIGH), \
    R(addr + 1, "DLYL" name, 0x00, use, TEST_DELAY_LOW), \
    R(addr + 2, "SLOT0" name, 0x00, use, TEST_SLOT_0), \
    R(addr + 3, "SLOT1" name, 0x00, use, TEST_SLOT_0 + 1), \
    R(addr + 4, "SLOT2" name, 0x00, use, TEST_SLOT_0 + 2), \
    R(addr + 5, "SLOT3" name, 0x00, use, TEST_SLOT_0 + 3), \
    R(addr + 6, "LINES" name, 0x00, use, TEST_LINES), \
    R(addr + 7, "COUNT" name, 0x00, use, TEST_COUNT), \
    R(addr + 8, "CMD" name, 0x00, use, TEST_COMMAND), \
    R(addr + 9, "OUT" name, 0x00, use, TEST_OUT), \
    R(addr + 10, "IN" name, 0x00, use, TEST_IN), \
    R(addr + 11, "LEVEL" name, 0x00, use, TEST_LEVEL), \
    R(addr + 12, "CHANGES" name, 0x00, use, TEST_CHANGES), \
    R(addr + 13, "SAMPLES" name, 0x00, use, TEST_SAMPLES), \
    R(addr + 14, "PULL" name, 0x00, use, TEST_PULL), \
    R(addr + 15, "HEARD" name, 0x00, use, TEST_HEARD), \
    R(port_addr, "PDR" name, 0x00, use, TEST_DATA), \
    R(port_addr + 1, "DDR" name, 0x00, use, TEST_DIRECTION)

static const struct io_register registers[REGISTERS] = {
    R(0x0000, "PDR0", 0x00, PORT, PORT_DATA),
    R(0x0001, "DDR0", 0x00, PORT, PORT_DIRECTION),
    R(0x0002, "PUL0", 0x00, PORT, PORT_PULL_UP),
    R(0x0003, "AIDRL", 0xFF, PORT, PORT_AIDRL),
    TEST(0x0010, 0x0030, "A", TEST_A),
    TEST(0x0020, 0x0032, "B", TEST_B),
    R(0x0078, "", 0x00, UNMODELLED, 0),
    R(0x0079, "ILR0", 0xFF, INTERRUPTS, 0),
    R(0x007A, "ILR1", 0xFF, INTERRUPTS, 1),
    R(0x007B, "ILR2", 0xFF, INTERRUPTS, 2),
    R(0x007C, "ILR3", 0xFF, INTERRUPTS, 3),
    R(0x007D, "ILR4", 0xFF, INTERRUPTS, 4),
    R(0x007E, "ILR5", 0xFF, INTERRUPTS, 5),
};

static const struct port ports[PORTS] = {
    [PORT_0] = {'0', 0xFF, 0x00, 0xFF, .analogue = 0xFF},
    [PORT_A] = {'A', 0x0F, 0x00, 0x0F},
    [PORT_B] = {'B', 0x0F, 0x08, 0x07},
};

static uint8_t own_pins(uint32_t port, uint8_t sysc)
{
    (void)port;
    (void)sysc;
    return 0xFF;
}

const struct chip f2mc8_test_chip = {
    "test", {0x0090, 0x048F}, {{0x1000, 0x1FFF}, {0x8000, 0xFFFF}},
    registers, uses, sizeof uses / sizeof uses[0], ports, own_pins, 0xFF,
};
