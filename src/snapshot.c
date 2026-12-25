/* A machine as bytes, and back. */
#include <string.h>

#include "machine.h"

/*
 * All of a machine is in one struct, and only its chip isn't: a pointer to constant tables,
 * which the machine that takes a snapshot already has. So a copy is enough, for this build
 * of the library only. The format number changes if this header does.
 */
struct header {
    char magic[8];
    uint32_t format;
    uint32_t machine_size;
    char version[16];
    char chip[16];                 /* "" for the processor alone */
    uint64_t checksum;             /* of the rest */
};

static const char magic[8] = "F2MC8SS";
#define FORMAT 1u

/* FNV-1a. It finds damage, not intent. */
static uint64_t add_to(uint64_t sum, const uint8_t *bytes, size_t n)
{
    size_t i;

    for (i = 0; i < n; i++)
        sum = (sum ^ bytes[i]) * 0x100000001B3u;
    return sum;
}

static uint64_t checksum_of(struct header header, const uint8_t *machine)
{
    header.checksum = 0;
    return add_to(add_to(0xCBF29CE484222325u, (const uint8_t *)&header, sizeof header), machine,
                  sizeof(f2mc8));
}

static struct header header_for(const f2mc8 *m)
{
    struct header header;

    memset(&header, 0, sizeof header);
    memcpy(header.magic, magic, sizeof magic);
    header.format = FORMAT;
    header.machine_size = sizeof *m;
    strncpy(header.version, f2mc8_version(), sizeof header.version - 1);
    if (m->chip != NULL)
        strncpy(header.chip, m->chip->name, sizeof header.chip - 1);
    return header;
}

size_t f2mc8_snapshot_size(void)
{
    return sizeof(struct header) + sizeof(f2mc8);
}

int f2mc8_snapshot(const f2mc8 *m, void *data, size_t size)
{
    static const struct chip *const none = NULL;
    uint8_t *machine = (uint8_t *)data + sizeof(struct header);
    struct header header;

    if (m == NULL || data == NULL || size < f2mc8_snapshot_size())
        return F2MC8_E_ARG;
    memcpy(machine, m, sizeof *m);
    memcpy(machine + offsetof(f2mc8, chip), &none, sizeof none);
    header = header_for(m);
    header.checksum = checksum_of(header, machine);
    memcpy(data, &header, sizeof header);
    return F2MC8_OK;
}

int f2mc8_restore(f2mc8 *m, const void *data, size_t size)
{
    const uint8_t *machine = (const uint8_t *)data + sizeof(struct header);
    const struct chip *chip;
    struct header header, own;

    if (m == NULL || data == NULL || size < sizeof header)
        return F2MC8_E_ARG;
    memcpy(&header, data, sizeof header);
    own = header_for(m);
    own.checksum = header.checksum;
    if (memcmp(&header, &own, sizeof header) != 0)
        return F2MC8_E_UNSUPPORTED;
    if (size != f2mc8_snapshot_size() || header.checksum != checksum_of(header, machine))
        return F2MC8_E_ARG;
    chip = m->chip;
    memcpy(m, machine, sizeof *m);
    m->chip = chip;
    return F2MC8_OK;
}
