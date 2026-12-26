/* The blocks, and the numbers of their registers for the tables of the chips. */
#ifndef F2MC8_BLOCKS_H
#define F2MC8_BLOCKS_H

#include "../machine.h"

/* Registers of blocks that nothing here models. */
extern const struct block f2mc8_unmodelled;

extern const struct block f2mc8_interrupts;    /* ILRn has number n */

extern const struct block f2mc8_port;
enum {
    PORT_DATA,                     /* of port n: 2n */
    PORT_DIRECTION,                /* of port n: 2n + 1 */
    PORT_PULL_UP = 2 * PORTS,      /* of port n: that + n */
    PORT_AIDRL = 3 * PORTS,
    PORT_SYSC
};

/*
 * Blocks that are still to be written. Until then each refuses everything, as
 * f2mc8_unmodelled does.
 */
extern const struct block f2mc8_clock;
enum { CLOCK_WATR, CLOCK_PLLC, CLOCK_SYCC, CLOCK_STBC, CLOCK_SYCC2, CLOCK_STBC2 };

extern const struct block f2mc8_reset_source;
enum { RESET_RSRR };

extern const struct block f2mc8_tbt;
enum { TBT_TBTC };

extern const struct block f2mc8_wdt;
enum { WDT_WDTC };

extern const struct block f2mc8_nvr;
enum { NVR_CRTH, NVR_CRTL, NVR_CRTDA, NVR_WDTH, NVR_WDTL };

/* The names are those of channel 0: T00CR1 is the lower timer's, T01CR1 the upper's. */
extern const struct block f2mc8_ctimer;
enum {
    CTIMER_T00CR0, CTIMER_T01CR0, CTIMER_T00CR1, CTIMER_T01CR1, CTIMER_T00DR, CTIMER_T01DR,
    CTIMER_TMCR0
};
enum { CTIMER_LOWER, CTIMER_UPPER, CTIMER_ROLES };     /* its request lines and output pins */

extern const struct block f2mc8_linuart;
enum {
    LINUART_SCR, LINUART_SMR, LINUART_SSR, LINUART_DATA, LINUART_ESCR, LINUART_ECCR, LINUART_BGR1,
    LINUART_BGR0
};
enum { LINUART_RECEPTION, LINUART_TRANSMISSION };
enum { LINUART_SIN, LINUART_SOT, LINUART_ROLES };      /* its pins */

extern const struct block f2mc8_uartsio;
enum {
    UARTSIO_SMC1, UARTSIO_SMC2, UARTSIO_SSR, UARTSIO_TDR, UARTSIO_RDR, UARTSIO_PSSR, UARTSIO_BRSR,
    UARTSIO_REGISTERS
};
enum { UARTSIO_UI, UARTSIO_UO, UARTSIO_ROLES };

/* On chip "test" only. */
extern const struct block f2mc8_test;
enum {
    TEST_DELAY_HIGH, TEST_DELAY_LOW, TEST_SLOT_0, TEST_LINES = TEST_SLOT_0 + SLOTS, TEST_COUNT,
    TEST_COMMAND, TEST_OUT, TEST_IN, TEST_LEVEL, TEST_CHANGES, TEST_SAMPLES, TEST_PULL,
    TEST_HEARD, TEST_DATA, TEST_DIRECTION, TEST_REGISTERS
};
/* A pin for each slot, one that only TEST_OUT moves, and one to listen to. */
enum { TEST_PIN_0, TEST_PIN_OUT = TEST_PIN_0 + SLOTS, TEST_PIN_IN, TEST_ROLES };

#endif
