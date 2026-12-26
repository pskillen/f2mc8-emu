/*
 * The MB95630H series.
 *
 * Memory areas: 002-04627 p. 20. Register addresses, names and reset values:
 * 002-04627 p. 24-29, checked against the chapters of MN702-00009, whose pages
 * are given here. Pins: 002-04627 p. 8-11; port bits: p. 37, 45, 49, 52 and 54.
 *
 * Only MB95F636K has been used so far. The others differ in memory size and in
 * the reset pin.
 */
#include <string.h>

#include "../blocks/blocks.h"

/* An address without a row has no register, and mustn't be used: 002-04627 p. 30. */
#define ROW(addr, name, reset, unknown, kept, use, reg) \
    [SLOT(addr)] = {name, reset, unknown, kept, use, reg}
#define B(addr, name, reset, use, reg) ROW(addr, name, reset, 0x00, 0x00, use, reg)
#define R(addr, name, reset) B(addr, name, reset, UNMODELLED, 0)
#define OPEN(addr, name, reset, unknown) ROW(addr, name, reset, unknown, 0x00, UNMODELLED, 0)

/*
 * The uses of blocks. Between events of the same moment the first use goes first. The
 * order is this list's own: no document gives one.
 */
enum {
    UNMODELLED, INTERRUPTS, PORT, CLOCK, RESET, TBT, WDT, NVR, CTIMER_0, CTIMER_1, LINUART, UARTSIO,
    FLASH
};

enum { PORT_0, PORT_1, PORT_6, PORT_F, PORT_G };

/* TO00 and TO01, TO10 and TO11, SIN and SOT, UI0 and UO0. */
static const uint8_t timer_0_pins[] = {PIN(PORT_0, 5), PIN(PORT_0, 6)};
static const uint8_t timer_1_pins[] = {PIN(PORT_6, 2), PIN(PORT_6, 3)};
static const uint8_t linuart_pins[] = {PIN(PORT_0, 4), PIN(PORT_0, 3)};
static const uint8_t uartsio_pins[] = {PIN(PORT_1, 6), PIN(PORT_1, 5)};

/* Request numbers: 002-04627 p. 56. Pins: p. 8-11. */
static const struct use uses[] = {
    [UNMODELLED] = {&f2mc8_unmodelled, {NO_LINE, NO_LINE}, NULL},
    [INTERRUPTS] = {&f2mc8_interrupts, {NO_LINE, NO_LINE}, NULL},
    [PORT] = {&f2mc8_port, {NO_LINE, NO_LINE}, NULL},
    [CLOCK] = {&f2mc8_clock, {NO_LINE, NO_LINE}, NULL},
    [RESET] = {&f2mc8_reset_source, {NO_LINE, NO_LINE}, NULL},
    [TBT] = {&f2mc8_tbt, {19, NO_LINE}, NULL},
    [WDT] = {&f2mc8_wdt, {NO_LINE, NO_LINE}, NULL},
    [NVR] = {&f2mc8_nvr, {NO_LINE, NO_LINE}, NULL},
    [CTIMER_0] = {&f2mc8_ctimer, {[CTIMER_LOWER] = 5, [CTIMER_UPPER] = 6}, timer_0_pins},
    [CTIMER_1] = {&f2mc8_ctimer, {[CTIMER_LOWER] = 22, [CTIMER_UPPER] = 14}, timer_1_pins},
    [LINUART] = {&f2mc8_linuart, {[LINUART_RECEPTION] = 7, [LINUART_TRANSMISSION] = 8},
                 linuart_pins},
    [UARTSIO] = {&f2mc8_uartsio, {4, NO_LINE}, uartsio_pins},
    [FLASH] = {&f2mc8_flash, {23, NO_LINE}, NULL},
};

#define PORT_ROWS(addr, name, n) \
    B(addr, "PDR" name, 0x00, PORT, PORT_DATA + 2 * n), \
    B(addr + 1, "DDR" name, 0x00, PORT, PORT_DIRECTION + 2 * n)
#define PULL_UPS(addr, name, n) B(addr, name, 0x00, PORT, PORT_PULL_UP + n)

static const struct io_register registers[REGISTERS] = {
    /* RP and DP, p. 6: no block, but kept in the processor. It has no name of its own. */
    R(0x0078, "", 0x00),

    /* Ports, p. 82-85 */
    PORT_ROWS(0x0000, "0", PORT_0),
    PORT_ROWS(0x0002, "1", PORT_1),
    PORT_ROWS(0x0016, "6", PORT_6),
    PORT_ROWS(0x0028, "F", PORT_F),
    PORT_ROWS(0x002A, "G", PORT_G),
    PULL_UPS(0x002C, "PUL0", PORT_0), PULL_UPS(0x002D, "PUL1", PORT_1),
    PULL_UPS(0x0033, "PUL6", PORT_6), PULL_UPS(0x0035, "PULG", PORT_G),
    B(0x0FC3, "AIDRL", 0x00, PORT, PORT_AIDRL),

    /* Clocks and standby, p. 28-36. Only a power-on resets WATR, p. 70. */
    ROW(0x0005, "WATR", 0xFF, 0x00, 0xFF, CLOCK, CLOCK_WATR),
    ROW(0x0006, "PLLC", 0x00, 0x10, 0x00, CLOCK, CLOCK_PLLC),
    ROW(0x0007, "SYCC", 0x1B, 0xE0, 0x00, CLOCK, CLOCK_SYCC),
    ROW(0x000D, "SYCC2", 0x03, 0xF0, 0x00, CLOCK, CLOCK_SYCC2),
    B(0x0008, "STBC", 0x00, CLOCK, CLOCK_STBC), B(0x000E, "STBC2", 0x00, CLOCK, CLOCK_STBC2),

    /* Reset source, p. 67 */
    ROW(0x0009, "RSRR", 0x00, 0x1F, 0x00, RESET, RESET_RSRR),

    /* Interrupt levels, p. 73 */
    B(0x0079, "ILR0", 0xFF, INTERRUPTS, 0), B(0x007A, "ILR1", 0xFF, INTERRUPTS, 1),
    B(0x007B, "ILR2", 0xFF, INTERRUPTS, 2), B(0x007C, "ILR3", 0xFF, INTERRUPTS, 3),
    B(0x007D, "ILR4", 0xFF, INTERRUPTS, 4), B(0x007E, "ILR5", 0xFF, INTERRUPTS, 5),

    /* Time-base timer, p. 96; watchdog, p. 107; watch prescaler, p. 120 */
    B(0x000A, "TBTC", 0x00, TBT, TBT_TBTC), ROW(0x000C, "WDTC", 0x00, 0x30, 0x00, WDT, WDT_WDTC),
    R(0x000B, "WPCR", 0x00),

    /* Wild registers, p. 129-132 */
    R(0x0076, "WREN", 0x00), R(0x0077, "WROR", 0x00),
    R(0x0F80, "WRARH0", 0x00), R(0x0F81, "WRARL0", 0x00), R(0x0F82, "WRDR0", 0x00),
    R(0x0F83, "WRARH1", 0x00), R(0x0F84, "WRARL1", 0x00), R(0x0F85, "WRDR1", 0x00),
    R(0x0F86, "WRARH2", 0x00), R(0x0F87, "WRARL2", 0x00), R(0x0F88, "WRDR2", 0x00),

    /* Composite timers, p. 160-170 */
    B(0x0036, "T01CR1", 0x00, CTIMER_0, CTIMER_T01CR1),
    B(0x0037, "T00CR1", 0x00, CTIMER_0, CTIMER_T00CR1),
    B(0x0038, "T11CR1", 0x00, CTIMER_1, CTIMER_T01CR1),
    B(0x0039, "T10CR1", 0x00, CTIMER_1, CTIMER_T00CR1),
    B(0x0F92, "T01CR0", 0x00, CTIMER_0, CTIMER_T01CR0),
    B(0x0F93, "T00CR0", 0x00, CTIMER_0, CTIMER_T00CR0),
    B(0x0F94, "T01DR", 0x00, CTIMER_0, CTIMER_T01DR),
    B(0x0F95, "T00DR", 0x00, CTIMER_0, CTIMER_T00DR),
    B(0x0F96, "TMCR0", 0x00, CTIMER_0, CTIMER_TMCR0),
    B(0x0F97, "T11CR0", 0x00, CTIMER_1, CTIMER_T01CR0),
    B(0x0F98, "T10CR0", 0x00, CTIMER_1, CTIMER_T00CR0),
    B(0x0F99, "T11DR", 0x00, CTIMER_1, CTIMER_T01DR),
    B(0x0F9A, "T10DR", 0x00, CTIMER_1, CTIMER_T00DR),
    B(0x0F9B, "TMCR1", 0x00, CTIMER_1, CTIMER_TMCR0),

    /* External interrupts, p. 184; interrupt pin selection, p. 193 */
    R(0x0048, "EIC00", 0x00), R(0x0049, "EIC10", 0x00), R(0x004A, "EIC20", 0x00),
    R(0x004B, "EIC30", 0x00), R(0x004C, "EIC01", 0x00), R(0x0FEF, "WICR", 0x40),

    /* LIN-UART, p. 244-257 */
    B(0x0050, "SCR", 0x00, LINUART, LINUART_SCR), B(0x0051, "SMR", 0x00, LINUART, LINUART_SMR),
    B(0x0052, "SSR", 0x08, LINUART, LINUART_SSR),
    B(0x0053, "RDR/TDR", 0x00, LINUART, LINUART_DATA),
    ROW(0x0054, "ESCR", 0x00, 0x04, 0x00, LINUART, LINUART_ESCR),   /* SIOP reads as the pin */
    ROW(0x0055, "ECCR", 0x00, 0x03, 0x00, LINUART, LINUART_ECCR),
    B(0x0FBC, "BGR1", 0x00, LINUART, LINUART_BGR1), B(0x0FBD, "BGR0", 0x00, LINUART, LINUART_BGR0),

    /* A/D converter, p. 273-277 */
    R(0x006C, "ADC1", 0x00), R(0x006D, "ADC2", 0x00),
    R(0x006E, "ADDH", 0x00), R(0x006F, "ADDL", 0x00),

    /* Low-voltage detection, p. 287; clock supervisor, p. 299-300 */
    R(0x004E, "LVDR", 0x00), R(0x0FE9, "CMCR", 0x00), R(0x0FEA, "CMDR", 0x00),

    /* 8/16-bit PPG, p. 321-329 */
    R(0x003A, "PC01", 0x00), R(0x003B, "PC00", 0x00), R(0x003C, "PC11", 0x00),
    R(0x003D, "PC10", 0x00), R(0x003E, "PC21", 0x00), R(0x003F, "PC20", 0x00),
    R(0x0F9C, "PPS01", 0xFF), R(0x0F9D, "PPS00", 0xFF),
    R(0x0F9E, "PDS01", 0xFF), R(0x0F9F, "PDS00", 0xFF),
    R(0x0FA0, "PPS11", 0xFF), R(0x0FA1, "PPS10", 0xFF),
    R(0x0FA2, "PDS11", 0xFF), R(0x0FA3, "PDS10", 0xFF),
    R(0x0FA4, "PPGS", 0x00), R(0x0FA5, "REVC", 0x00),
    R(0x0FA6, "PPS21", 0xFF), R(0x0FA7, "PPS20", 0xFF),
    R(0x0FAA, "PDS21", 0xFF), R(0x0FAB, "PDS20", 0xFF),

    /* 16-bit PPG, p. 345-350 */
    R(0x0044, "PCNTH1", 0x00), R(0x0045, "PCNTL1", 0x00),
    R(0x0FB0, "PDCRH1", 0x00), R(0x0FB1, "PDCRL1", 0x00),
    R(0x0FB2, "PCSRH1", 0xFF), R(0x0FB3, "PCSRL1", 0xFF),
    R(0x0FB4, "PDUTH1", 0xFF), R(0x0FB5, "PDUTL1", 0xFF),

    /* Reload timer, p. 370-375 */
    R(0x0040, "TMCSRH1", 0x00), R(0x0041, "TMCSRL1", 0x00),
    R(0x0FA8, "TMRH1/TMRLRH1", 0x00), R(0x0FA9, "TMRL1/TMRLRL1", 0x00),

    /* Multi-pulse generator, p. 427-449 */
    R(0x0066, "OPCUR", 0x00), R(0x0067, "OPCLR", 0x00),
    R(0x0068, "IPCUR", 0x00), R(0x0069, "IPCLR", 0x00),
    R(0x006A, "NCCR", 0x00), R(0x006B, "TCSR", 0x00),
    R(0x0FC4, "OPDBRH0", 0x00), R(0x0FC5, "OPDBRL0", 0x00),
    R(0x0FC6, "OPDBRH1", 0x00), R(0x0FC7, "OPDBRL1", 0x00),
    R(0x0FC8, "OPDBRH2", 0x00), R(0x0FC9, "OPDBRL2", 0x00),
    R(0x0FCA, "OPDBRH3", 0x00), R(0x0FCB, "OPDBRL3", 0x00),
    R(0x0FCC, "OPDBRH4", 0x00), R(0x0FCD, "OPDBRL4", 0x00),
    R(0x0FCE, "OPDBRH5", 0x00), R(0x0FCF, "OPDBRL5", 0x00),
    R(0x0FD0, "OPDBRH6", 0x00), R(0x0FD1, "OPDBRL6", 0x00),
    R(0x0FD2, "OPDBRH7", 0x00), R(0x0FD3, "OPDBRL7", 0x00),
    R(0x0FD4, "OPDBRH8", 0x00), R(0x0FD5, "OPDBRL8", 0x00),
    R(0x0FD6, "OPDBRH9", 0x00), R(0x0FD7, "OPDBRL9", 0x00),
    R(0x0FD8, "OPDBRHA", 0x00), R(0x0FD9, "OPDBRLA", 0x00),
    R(0x0FDA, "OPDBRHB", 0x00), R(0x0FDB, "OPDBRLB", 0x00),
    OPEN(0x0FDC, "OPDUR", 0x00, 0x0F), OPEN(0x0FDD, "OPDLR", 0x00, 0xFF),
    OPEN(0x0FDE, "CPCUR", 0x00, 0xFF), OPEN(0x0FDF, "CPCLR", 0x00, 0xFF),
    OPEN(0x0FE2, "TMBUR", 0x00, 0xFF), OPEN(0x0FE3, "TMBLR", 0x00, 0xFF),

    /* UART/SIO, p. 477-484, and its baud rate generator, p. 490-491 */
    B(0x0056, "SMC10", 0x00, UARTSIO, UARTSIO_SMC1),
    B(0x0057, "SMC20", 0x20, UARTSIO, UARTSIO_SMC2), B(0x0058, "SSR0", 0x01, UARTSIO, UARTSIO_SSR),
    B(0x0059, "TDR0", 0x00, UARTSIO, UARTSIO_TDR), B(0x005A, "RDR0", 0x00, UARTSIO, UARTSIO_RDR),
    B(0x0FBE, "PSSR0", 0x00, UARTSIO, UARTSIO_PSSR),
    B(0x0FBF, "BRSR0", 0x00, UARTSIO, UARTSIO_BRSR),

    /* I2C, p. 514-526 */
    R(0x0060, "IBCR00", 0x00), R(0x0061, "IBCR10", 0x00), R(0x0062, "IBSR0", 0x00),
    R(0x0063, "IDDR0", 0x00), R(0x0064, "IAAR0", 0x00), R(0x0065, "ICCR0", 0x00),

    /* Flash, p. 563-572 */
    B(0x0071, "FSR2", 0x00, FLASH, FLASH_FSR2),
    ROW(0x0072, "FSR", 0x00, 0x10, 0x00, FLASH, FLASH_FSR),
    B(0x0073, "SWRE0", 0x00, FLASH, FLASH_SWRE0),
    ROW(0x0074, "FSR3", 0x00, 0x1F, 0x00, FLASH, FLASH_FSR3),
    B(0x0075, "FSR4", 0x00, FLASH, FLASH_FSR4),

    /* Stored settings, p. 585-588 */
    ROW(0x0FE4, "CRTH", 0x00, 0x1F, 0x00, NVR, NVR_CRTH),
    ROW(0x0FE5, "CRTL", 0x00, 0x1F, 0x00, NVR, NVR_CRTL),
    ROW(0x0FE7, "CRTDA", 0x00, 0x1F, 0x00, NVR, NVR_CRTDA),
    ROW(0x0FEB, "WDTH", 0x00, 0xFF, 0x00, NVR, NVR_WDTH),
    ROW(0x0FEC, "WDTL", 0x00, 0xFF, 0x00, NVR, NVR_WDTL),

    /* Comparator, p. 601 */
    R(0x0042, "CMR0C", 0x05),

    /* System configuration, p. 606. Only a power-on resets the two low bits, p. 607. */
    ROW(0x0FE8, "SYSC", 0xC3, 0x00, 0x03, PORT, PORT_SYSC),
};

/*
 * The pins, those with an open drain, and those with a pull-up, 002-04627 p. 8-11. Then the
 * bit of PUL1 that has no resistor, p. 45, the pins with an analogue input, p. 9, 10 and 37,
 * and the reset pin, p. 11 and 52.
 */
static const struct port ports[PORTS] = {
    [PORT_0] = {'0', 0xFF, 0x00, 0xFF, .analogue = 0xFF},
    [PORT_1] = {'1', 0xFF, 0x04, 0xFB, .pull_up_only = 0x04},
    [PORT_6] = {'6', 0xFF, 0x03, 0xFC},
    [PORT_F] = {'F', 0x07, 0x04, 0x00, .reset = 0x04},
    [PORT_G] = {'G', 0x06, 0x00, 0x06},
};

/*
 * SYSC decides whether the oscillator pins and the reset pin are port pins,
 * MN702-00009 p. 606-607. After a reset the first are and PF2 is the reset pin.
 */
static uint8_t own_pins(uint32_t port, uint8_t sysc)
{
    if (port == PORT_F)
        return (uint8_t)((sysc & 0x40 ? 0x03 : 0) | (sysc & 0x01 ? 0 : 0x04));
    if (port == PORT_G)
        return sysc & 0x80 ? 0x06 : 0;
    return 0xFF;
}

/* The members whose name ends in H have a reset pin and no PF2, p. 607. */
static uint8_t own_pins_h(uint32_t port, uint8_t sysc)
{
    return own_pins(port, sysc | 0x01);
}

#define MEMBER(name, ram_last, flash_first, own) \
    {name, {0x0090, ram_last}, {{0x1000, 0x1FFF}, {flash_first, 0xFFFF}}, \
     registers, uses, sizeof uses / sizeof uses[0], ports, own, 0x00}

static const struct chip chips[] = {
    MEMBER("mb95f632h", 0x018F, 0xF000, own_pins_h),
    MEMBER("mb95f633h", 0x028F, 0xE000, own_pins_h),
    MEMBER("mb95f634h", 0x048F, 0xC000, own_pins_h),
    MEMBER("mb95f636h", 0x048F, 0x8000, own_pins_h),
    MEMBER("mb95f632k", 0x018F, 0xF000, own_pins),
    MEMBER("mb95f633k", 0x028F, 0xE000, own_pins),
    MEMBER("mb95f634k", 0x048F, 0xC000, own_pins),
    MEMBER("mb95f636k", 0x048F, 0x8000, own_pins),
    MEMBER("xt95f636k", 0x048F, 0x8000, own_pins),     /* of a similar series */
};

const struct chip *f2mc8_find_chip(const char *name)
{
    size_t i;

    for (i = 0; i < sizeof chips / sizeof chips[0]; i++)
        if (strcmp(name, chips[i].name) == 0)
            return &chips[i];
    return strcmp(name, f2mc8_test_chip.name) == 0 ? &f2mc8_test_chip : NULL;
}
