#include "f2mc8.h"

/* Keep in step with pyproject.toml; a test compares the two. */
const char *f2mc8_version(void)
{
    return "0.0.0";
}

uint32_t f2mc8_api(void)
{
    return F2MC8_API;
}

uint32_t f2mc8_fault(void)
{
    return 0;
}

size_t f2mc8_sizeof(uint32_t which)
{
    switch (which) {
    case F2MC8_SIZEOF_REGS:
        return sizeof(f2mc8_regs);
    case F2MC8_SIZEOF_COUNTS:
        return sizeof(f2mc8_counts);
    case F2MC8_SIZEOF_RUN:
        return sizeof(f2mc8_run_args);
    case F2MC8_SIZEOF_STOP:
        return sizeof(f2mc8_stop);
    case F2MC8_SIZEOF_ACCESS:
        return sizeof(f2mc8_access);
    case F2MC8_SIZEOF_STEP:
        return sizeof(f2mc8_step_info);
    case F2MC8_SIZEOF_LOG:
        return sizeof(f2mc8_log_entry);
    default:
        return 0;
    }
}
