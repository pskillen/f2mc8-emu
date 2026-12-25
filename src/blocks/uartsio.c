/* The UART/SIO and its baud rate generator, MN702-00009 p. 455-492. It isn't built yet. */
#include "blocks.h"

const struct block f2mc8_uartsio = {.name = "UART/SIO", .roles = UARTSIO_ROLES};
