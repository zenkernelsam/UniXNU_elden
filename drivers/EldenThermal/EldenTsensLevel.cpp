/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Multi-source read-only ThermalLevel publisher & safe IOPMrootDomain gating.
 * Zero PMIC/charger writes; __DATA,__mod_init_func stripped at link time.
 */
#include <IOKit/IOLib.h>
#include <IOKit/IOLocks.h>
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/IOService.h>
#include <IOKit/IOUserClient.h>
#include <IOKit/pwr_mgt/IOPM.h>
#include <kern/clock.h>
#include <libkern/c++/OSBoolean.h>
#include <libkern/c++/OSSymbol.h>
#include <mach/kmod.h>
#include <pexpert/pexpert.h>
#include "EldenTsensLevel.h"

extern kmod_info_t g_kernel_kmod_info;
extern "C" {
void elden_tsens_level_static_init(void) __asm__("__GLOBAL__sub_I_EldenTsensLevel.cpp");
void elden_usb_log_putc(char);
extern volatile uint32_t elden_thermal_info[11] __attribute__((weak_import));
extern volatile int32_t elden_thermal_now[ELDEN_THERMAL_GROUPS] __attribute__((weak_import));
extern volatile uint32_t elden_thermal_seq __attribute__((weak_import));
extern volatile int32_t elden_battery_stats[10] __attribute__((weak_import));
/* R8-PWR-05: Weak default (-1 = unset) so static Mach-O links cleanly until a charger producer overrides it. */
extern "C" volatile int32_t elden_charger_thermal_level __attribute__((weak)) = -1;
void elden_tsens_sample(void) __attribute__((weak_import));
volatile int32_t elden_thermal_level_stats[6];
void elden_tsens_level_probe(void);
void elden_tsens_level_tick(void);
IOReturn elden_iopm_sys_power_event(void *root, const OSSymbol *event, uint32_t val)
    __asm__("__ZN14IOPMrootDomain24systemPowerEventOccurredEPK8OSSymbolj");
IOReturn elden_iopm_recv_power_note(void *root, uint32_t msg)
    __asm__("__ZN14IOPMrootDomain24receivePowerNotificationEj");
}

namespace {
IOLock *gLock;
elden_thermal_level_state gLevel;
elden_thermal_level_ext_state gLevelExt;
int32_t gIopmNotifiedVal = -1;
bool gIopmClearPending = false;
uint64_t gIopmClearSinceNs = 0;
volatile uint32_t gOverTempSent = 0;
constexpr uint64_t kIopmClearHoldNs = 10000000000ULL;

void report(const char *fmt, ...) {
    char buf[224];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    for (const char *p = buf; *p; ++p) elden_usb_log_putc(*p);
}

uint64_t nowNs() {
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns;
}

unsigned currentLevel(bool initial) {
    if (!initial && elden_tsens_sample) elden_tsens_sample();
    int32_t groups[ELDEN_THERMAL_GROUPS];
    bool snapshotOk = true;
    if (&elden_thermal_seq != nullptr) {
        /* R2-THM-03 / C-14: Seqlock-consistent snapshot of all thermal groups. */
        snapshotOk = false;
        for (unsigned attempt = 0; attempt < 8u; ++attempt) {
            const uint32_t s0 = __atomic_load_n(&elden_thermal_seq, __ATOMIC_ACQUIRE);
            if (s0 & 1u) continue;
            for (unsigned g = 0; g < ELDEN_THERMAL_GROUPS; ++g) groups[g] = elden_thermal_now[g];
            __atomic_thread_fence(__ATOMIC_ACQUIRE);
            const uint32_t s1 = __atomic_load_n(&elden_thermal_seq, __ATOMIC_ACQUIRE);
            if (s0 == s1) { snapshotOk = true; break; }
        }
    } else {
        for (unsigned g = 0; g < ELDEN_THERMAL_GROUPS; ++g) groups[g] = elden_thermal_now[g];
    }
    if (!snapshotOk) {
        for (unsigned g = 0; g < ELDEN_THERMAL_GROUPS; ++g) groups[g] = ELDEN_THERMAL_NONE;
    }
    elden_thermal_level_ext_input extIn = {};
    if (&elden_battery_stats[0] && (elden_battery_stats[0] == 2 || elden_battery_stats[0] == 4)) {
        extIn.batt_valid = 1;
        extIn.batt_centi_c = elden_battery_stats[4];
    }
    /* R8-PWR-05: Fuse charger thermal level when exported by charger/thermal runtime. */
    if (&elden_charger_thermal_level) {
        const int32_t chgLvl = __atomic_load_n(&elden_charger_thermal_level, __ATOMIC_ACQUIRE);
        if (chgLvl >= 0 && chgLvl <= 10) {
            extIn.chg_valid = 1;
            extIn.chg_thermal_level = chgLvl;
        }
    }
    extIn.now_ns = nowNs();
    const uint32_t stage = elden_thermal_info[0];
    const uint32_t samples = elden_thermal_info[1];
    const unsigned lvl = elden_level_step_ext(&gLevel, &gLevelExt, groups, stage == 2u, samples, &extIn);
    elden_thermal_level_stats[1] = (int32_t)lvl;
    elden_thermal_level_stats[2] = (int32_t)gLevel.highest;
    elden_thermal_level_stats[3] = (int32_t)gLevel.changes;
    elden_thermal_level_stats[4] = (int32_t)gLevel.stale;
    elden_thermal_level_stats[5] = (int32_t)elden_level_iopm_warning(lvl);
    return lvl;
}

void notifyThermalRootDomain(unsigned level) {
    IOPMrootDomain *root = IOService::getPMRootDomain();
    if (!root || !gLock) return;

    const uint32_t rawIopm = elden_level_iopm_warning(level);
    const uint64_t tNs = nowNs();
    bool shouldNotify = false;
    uint32_t notifyVal = 0;

    IOLockLock(gLock);
    const int32_t prevVal = gIopmNotifiedVal;
    const bool tsensStalled = (elden_thermal_info[0] != 2u) || (gLevel.same_samples >= ELDEN_LEVEL_STALE_ROUNDS);
    uint32_t effectiveVal = rawIopm;
    if (prevVal > 0 && rawIopm == 0u) {
        if (tsensStalled) {
            /* R8-PWR-01: Hold IOPM warning while TSENS is stalled (fail-closed). */
            gIopmClearPending = false;
            gIopmClearSinceNs = 0;
            effectiveVal = static_cast<uint32_t>(prevVal);
        } else if (!gIopmClearPending) {
            gIopmClearPending = true;
            gIopmClearSinceNs = tNs;
            effectiveVal = static_cast<uint32_t>(prevVal);
        } else if (tNs >= gIopmClearSinceNs && (tNs - gIopmClearSinceNs) >= kIopmClearHoldNs) {
            gIopmClearPending = false;
            gIopmClearSinceNs = 0;
            effectiveVal = 0u;
        } else {
            effectiveVal = static_cast<uint32_t>(prevVal);
        }
    } else {
        gIopmClearPending = false;
        gIopmClearSinceNs = 0;
    }
    if (static_cast<int32_t>(effectiveVal) != prevVal) {
        shouldNotify = true;
        notifyVal = effectiveVal;
        gIopmNotifiedVal = static_cast<int32_t>(effectiveVal);
    }
    IOLockUnlock(gLock);

    if (shouldNotify) {
        const OSSymbol *event = OSSymbol::withCString(kIOPMThermalLevelWarningKey);
        if (event) {
            elden_iopm_sys_power_event(root, event, notifyVal);
            event->release();
            report("\nELDEN_THERMAL_LEVEL level=%u iopm=%u cpu_d0=%d cpu_d1=%d gpu=%d batt=%d\n",
                   level, notifyVal, gLevel.mc[0], gLevel.mc[1], gLevel.mc[2], gLevelExt.batt_mc);
        } else {
            IOLockLock(gLock);
            if (gIopmNotifiedVal == static_cast<int32_t>(notifyVal)) gIopmNotifiedVal = prevVal;
            IOLockUnlock(gLock);
        }
    }
    if (level == ELDEN_LEVEL_SLEEPING) {
        if (__atomic_exchange_n(&gOverTempSent, 1u, __ATOMIC_ACQ_REL) == 0u) {
            report("\nELDEN_THERMAL_LEVEL critical overtemp -> kIOPMOverTemp\n");
            elden_iopm_recv_power_note(root, kIOPMOverTemp);
        }
    } else {
        __atomic_store_n(&gOverTempSent, 0u, __ATOMIC_RELEASE);
    }
}
} // namespace

class EldenSmcSensorDispatcher : public IOService {
    OSDeclareDefaultStructors(EldenSmcSensorDispatcher)
public:
    bool publish();
    IOReturn newUserClient(task_t task, void *securityID, UInt32 type, IOUserClient **handler) override;
};
OSDefineMetaClassAndStructors(EldenSmcSensorDispatcher, IOService)

class EldenSmcSensorClient : public IOUserClient {
    OSDeclareDefaultStructors(EldenSmcSensorClient)
    task_t fTask = nullptr;
    EldenSmcSensorDispatcher *fOwner = nullptr;
public:
    bool initWithTask(task_t task, void *securityID, UInt32 type, OSDictionary *properties) override;
    bool start(IOService *provider) override;
    IOReturn clientClose() override;
    IOReturn externalMethod(uint32_t selector, IOExternalMethodArguments *args,
                            IOExternalMethodDispatch *dispatch, OSObject *target, void *reference) override;
};
OSDefineMetaClassAndStructors(EldenSmcSensorClient, IOUserClient)

bool EldenSmcSensorDispatcher::publish() {
    setName("AppleSMCSensorDispatcher");
    registerService();
    return true;
}

IOReturn EldenSmcSensorDispatcher::newUserClient(task_t task, void *securityID, UInt32 type, IOUserClient **handler) {
    if (!handler) return kIOReturnBadArgument;
    EldenSmcSensorClient *client = OSTypeAlloc(EldenSmcSensorClient);
    if (!client) return kIOReturnNoMemory;
    if (!client->initWithTask(task, securityID, type, nullptr) || !client->attach(this) || !client->start(this)) {
        client->release();
        return kIOReturnNotPrivileged;
    }
    *handler = client;
    return kIOReturnSuccess;
}

bool EldenSmcSensorClient::initWithTask(task_t task, void *securityID, UInt32 type, OSDictionary *properties) {
    if (!IOUserClient::initWithTask(task, securityID, type, properties)) return false;
    OSObject *ent = copyClientEntitlement(task, ELDEN_LEVEL_ENTITLEMENT);
    const bool ok = (ent == kOSBooleanTrue);
    OSSafeReleaseNULL(ent);
    if (!ok) return false;
    fTask = task;
    return true;
}

bool EldenSmcSensorClient::start(IOService *provider) {
    if (!IOUserClient::start(provider)) return false;
    fOwner = OSDynamicCast(EldenSmcSensorDispatcher, provider);
    return fOwner != nullptr;
}

IOReturn EldenSmcSensorClient::clientClose() {
    terminate();
    return kIOReturnSuccess;
}

IOReturn EldenSmcSensorClient::externalMethod(uint32_t selector, IOExternalMethodArguments *args,
                                              IOExternalMethodDispatch *, OSObject *, void *) {
    if (!args || !gLock) return kIOReturnBadArgument;
    switch (selector) {
    case ELDEN_LEVEL_SEL_COUNT:
        if (!args->scalarOutput || args->scalarOutputCount < 1) return kIOReturnBadArgument;
        args->scalarOutput[0] = ELDEN_LEVEL_KEYS;
        args->scalarOutputCount = 1;
        return kIOReturnSuccess;
    case ELDEN_LEVEL_SEL_KEYS: {
        if (!args->structureOutput || args->structureOutputSize < ELDEN_LEVEL_ARRAY_BYTES) return kIOReturnBadArgument;
        uint32_t *out = static_cast<uint32_t *>(args->structureOutput);
        for (unsigned i = 0; i < ELDEN_LEVEL_SLOTS; ++i) out[i] = 0u;
        out[0] = ELDEN_LEVEL_KEY_MTPL;
        args->structureOutputSize = ELDEN_LEVEL_ARRAY_BYTES;
        return kIOReturnSuccess;
    }
    case ELDEN_LEVEL_SEL_VALUES: {
        if (!args->structureOutput || args->structureOutputSize < ELDEN_LEVEL_ARRAY_BYTES) return kIOReturnBadArgument;
        IOLockLock(gLock);
        const unsigned lvl = currentLevel(false);
        IOLockUnlock(gLock);
        notifyThermalRootDomain(lvl);
        uint32_t *out = static_cast<uint32_t *>(args->structureOutput);
        for (unsigned i = 0; i < ELDEN_LEVEL_SLOTS; ++i) out[i] = 0u;
        out[0] = lvl;
        args->structureOutputSize = ELDEN_LEVEL_ARRAY_BYTES;
        return kIOReturnSuccess;
    }
    case ELDEN_LEVEL_SEL_WRITE:
        return kIOReturnSuccess;
    default:
        return kIOReturnUnsupported;
    }
}

extern "C" void elden_tsens_level_probe(void) {
    if (elden_thermal_level_stats[0] != 0) return;
    unsigned enable = 1u;
    PE_parse_boot_argn("elden-thermal-level", &enable, sizeof(enable));
    if (enable == 0u) return;
    if (!elden_tsens_sample || !&elden_thermal_info[0] || !&elden_thermal_now[0] ||
        (elden_thermal_info[0] != 1u && elden_thermal_info[0] != 2u)) {
        elden_thermal_level_stats[0] = -1;
        return;
    }
    gLock = IOLockAlloc();
    if (!gLock) {
        elden_thermal_level_stats[0] = -2;
        return;
    }
    elden_level_init(&gLevel);
    elden_level_ext_init(&gLevelExt);
    void *handle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if (!handle) {
        elden_thermal_level_stats[0] = -10;
        return;
    }
    elden_tsens_level_static_init();
    if (OSMetaClass::postModLoad(handle)) {
        elden_thermal_level_stats[0] = -11;
        return;
    }
    IOLockLock(gLock);
    const unsigned initialLevel = currentLevel(true);
    IOLockUnlock(gLock);
    notifyThermalRootDomain(initialLevel);

    const OSSymbol *smcSym = OSSymbol::withCString("AppleSMCSensorDispatcher");
    const OSMetaClass *existingMeta = smcSym ? OSMetaClass::getMetaClassWithName(smcSym) : nullptr;
    OSSafeReleaseNULL(smcSym);
    if (!existingMeta) {
        EldenSmcSensorDispatcher *service = OSTypeAlloc(EldenSmcSensorDispatcher);
        if (service && service->init() && service->attach(IOService::getPlatform()) &&
            service->start(IOService::getPlatform()) && service->publish()) {
            service->release();
        } else if (service) {
            service->release();
        }
    }
    elden_thermal_level_stats[0] = 1;
    report("\nELDEN_THERMAL_LEVEL started level=%u iopm=%u\n", initialLevel, elden_level_iopm_warning(initialLevel));
}

extern "C" void elden_tsens_level_tick(void) {
    if (elden_thermal_level_stats[0] != 1 || !gLock) return;
    IOLockLock(gLock);
    const unsigned lvl = currentLevel(false);
    IOLockUnlock(gLock);
    notifyThermalRootDomain(lvl);
}
