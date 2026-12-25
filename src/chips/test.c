/*
 * A chip that nobody makes, for this project's own tests: a port, interrupt levels and
 * two of src/blocks/test.c, which hold the same request with their second lines.
 */
#include "../blocks/blocks.h"

enum { UNMODELLED, INTERRUPTS, PORT, TEST_A, TEST_B };

static const struct use uses[] = {
    [UNMODELLED] = {&f2mc8_unmodelled, {NO_LINE, NO_LINE}},
    [INTERRUPTS] = {&f2mc8_interrupts, {NO_LINE, NO_LINE}},
    [PORT] = {&f2mc8_port, {NO_LINE, NO_LINE}},
    [TEST_A] = {&f2mc8_test, {2, 9}},
    [TEST_B] = {&f2mc8_test, {5, 9}},
};

#define R(addr, name, reset, use, reg) [SLOT(addr)] = {name, reset, 0x00, 0x00, use, reg}
#define TEST(addr, name, use) \
    R(addr, "DLYH" name, 0x00, use, TEST_DELAY_HIGH), \
    R(addr + 1, "DLYL" name, 0x00, use, TEST_DELAY_LOW), \
    R(addr + 2, "SLOT0" name, 0x00, use, TEST_SLOT_0), \
    R(addr + 3, "SLOT1" name, 0x00, use, TEST_SLOT_0 + 1), \
    R(addr + 4, "SLOT2" name, 0x00, use, TEST_SLOT_0 + 2), \
    R(addr + 5, "SLOT3" name, 0x00, use, TEST_SLOT_0 + 3), \
    R(addr + 6, "LINES" name, 0x00, use, TEST_LINES), \
    R(addr + 7, "COUNT" name, 0x00, use, TEST_COUNT), \
    R(addr + 8, "CMD" name, 0x00, use, TEST_COMMAND)

static const struct io_register registers[REGISTERS] = {
    R(0x0000, "PDR0", 0x00, PORT, PORT_DATA),
    R(0x0001, "DDR0", 0x00, PORT, PORT_DIRECTION),
    TEST(0x0010, "A", TEST_A),
    TEST(0x0020, "B", TEST_B),
    R(0x0078, "", 0x00, UNMODELLED, 0),
    R(0x0079, "ILR0", 0xFF, INTERRUPTS, 0),
    R(0x007A, "ILR1", 0xFF, INTERRUPTS, 1),
    R(0x007B, "ILR2", 0xFF, INTERRUPTS, 2),
    R(0x007C, "ILR3", 0xFF, INTERRUPTS, 3),
    R(0x007D, "ILR4", 0xFF, INTERRUPTS, 4),
    R(0x007E, "ILR5", 0xFF, INTERRUPTS, 5),
};

static const struct port ports[PORTS] = {
    {'0', 0xFF, 0x00},
    {'A', 0x0F, 0x00},
    {'B', 0x0F, 0x00},
};

static uint8_t own_pins(uint32_t port, uint8_t sysc)
{
    (void)sysc;
    return port == 0 ? 0xFF : 0x00;
}

const struct chip f2mc8_test_chip = {
    "test", {0x0090, 0x048F}, {{0x1000, 0x1FFF}, {0x8000, 0xFFFF}},
    registers, uses, sizeof uses / sizeof uses[0], ports, own_pins,
};
