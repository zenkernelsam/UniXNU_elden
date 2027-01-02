// SPDX-License-Identifier: BSD-2-Clause-Patent
//
// Generic AArch64 Darwin platform expert for a supplied Apple-format device
// tree. It derives from XNU's real IODTPlatformExpert and relies on the
// platform's own DT root name ("device-tree") for matching. No board name,
// SoC address or vendor identity is compiled into this source.
//
// The DT must contain the nodes XNU's IODT platform path consumes:
//   /chosen with a CHRP NVRAM proxy (nvram-bank-size, nvram-proxy-data)
//   /options, /cpus, /arm-io and /defaults
// The NVRAM proxy is required so the real IODTNVRAM is published before any
// security initialization. This driver does not fabricate NVRAM or suppress
// a missing one; absent inputs make configure() fail.

#include <IOKit/IOPlatformExpert.h>
#include <IOKit/IODeviceTreeSupport.h>
#include <IOKit/IOLib.h>
#include <libkern/c++/OSData.h>
#include <libkern/c++/OSIterator.h>
#include <pexpert/pexpert.h>

// Observation counters describe actual published nubs, not started drivers.
extern "C" {
volatile uint32_t armdt_platform_configured = 0;
volatile uint32_t armdt_platform_child_count = 0;
volatile uint32_t armdt_platform_cpu_count = 0;
volatile uint32_t armdt_platform_bus_count = 0;
volatile uint32_t armdt_platform_defaults_count = 0;
volatile uint32_t armdt_platform_nvram_proxy = 0;
volatile uint32_t armdt_platform_device_count = 0;
}

class ArmDTPlatform : public IODTPlatformExpert {
  OSDeclareDefaultStructors (ArmDTPlatform)
public:
  bool configure (IOService *provider) override;
  const char *deleteList (void) override;
  const char *excludeList (void) override;
  long getGMTTimeOfDay (void) override;
  void setGMTTimeOfDay (long secs) override;
private:
  bool hasNVRAMProxy (IOService *provider);
  bool createDeviceNubs (IOService *provider);
};

OSDefineMetaClassAndStructors (ArmDTPlatform, IODTPlatformExpert)

// The calendar at boot. XNU sets it from getGMTTimeOfDay() before any process runs. The base class answers 0, so on a platform
// without a clock driver the system started in 1970 and jumped half a century when the network time arrived. Software that keeps
// periodic timers by the calendar then replays the whole gap: on sheng (macOS 27.3) rpcsvchost's timer loop kept a core busy for
// minutes after every boot, and every periodic background activity was overdue at once.
// A board's clock driver registers with armdt_platform_clock_register: a read function (seconds since 1970, 0 on success) and a
// set function that learns the time the system sets; either may be null. Whatever the clock says, the calendar never starts before the
// kernel it runs was built (the date in the kernel's version string, less a day for its time zone): without a clock the later
// correction is then the time since that build, not the time since 1970.
extern "C" {
extern const char version[];
volatile uint64_t armdt_platform_clock_floor = 0;   // the build date found in the version string, for the boot log
static int (*volatile gClockRead) (uint64_t *);
static void (*volatile gClockSet) (uint64_t);
void
armdt_platform_clock_register (int (*read) (uint64_t *seconds), void (*set) (uint64_t seconds))
{
  __atomic_store_n (&gClockSet, set, __ATOMIC_RELEASE);
  __atomic_store_n (&gClockRead, read, __ATOMIC_RELEASE);
}
}

namespace {
// "Darwin Kernel Version 27.3.0: Fri Oct 30 02:01:13 PDT 2026; root:..." -> seconds since 1970 of that date, 0 if not in this form.
uint64_t
versionSeconds (const char *text)
{
  static const char months[] = "JanFebMarAprMayJunJulAugSepOctNovDec";
  const char *p = text;
  while (*p && !(p[0] == ':' && p[1] == ' ')) ++p;
  if (!*p) return 0;
  p += 2;
  while (*p && *p != ' ') ++p;                      // weekday
  if (*p != ' ') return 0;
  ++p;
  unsigned month = 12;
  for (unsigned i = 0; i < 12; ++i) {
    if (p[0] == months[3 * i] && p[1] == months[3 * i + 1] && p[2] == months[3 * i + 2]) month = i;
  }
  if (month == 12 || p[3] != ' ') return 0;
  p += 4;
  auto number = [&p] (unsigned limit) -> unsigned {
    unsigned value = 0, digits = 0;
    while (*p == ' ') ++p;
    while (*p >= '0' && *p <= '9' && digits < 4) {value = value * 10 + (unsigned) (*p - '0'); ++p; ++digits;}
    return digits && value <= limit ? value : limit + 1;
  };
  const unsigned day = number (31);
  const unsigned hour = number (23);
  if (*p != ':') return 0;
  ++p;
  const unsigned minute = number (59);
  if (*p != ':') return 0;
  ++p;
  const unsigned second = number (60);
  while (*p == ' ') ++p;
  while (*p && *p != ' ') ++p;                      // time zone name
  const unsigned year = number (9999);
  if (day < 1 || day > 31 || hour > 23 || minute > 59 || second > 60 || year < 2020 || year > 9999) return 0;
  // Days since 1970-01-01 of a civil date (months counted from March).
  const unsigned y = month < 2 ? year - 1 : year, m = month < 2 ? month + 10 : month - 2;
  const uint64_t era = y / 400, yoe = y - era * 400, doy = (153 * m + 2) / 5 + day - 1, doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
  const uint64_t days = era * 146097 + doe - 719468;
  return days * 86400 + hour * 3600 + minute * 60 + second;
}
}

long
ArmDTPlatform::getGMTTimeOfDay (void)
{
  uint64_t built = versionSeconds (version);
  if (built > 86400) built -= 86400;                // the version's time is local to where it was built
  armdt_platform_clock_floor = built;
  uint64_t now = 0;
  int (*read) (uint64_t *) = __atomic_load_n (&gClockRead, __ATOMIC_ACQUIRE);
  if (read != nullptr && read (&now) == 0 && now >= built) {
    return (long) now;
  }
  return (long) built;
}

void
ArmDTPlatform::setGMTTimeOfDay (long secs)
{
  void (*set) (uint64_t) = __atomic_load_n (&gClockSet, __ATOMIC_ACQUIRE);
  if (set != nullptr && secs > 0) {
    set ((uint64_t) secs);
  }
}

// Serialized empty name lists: XNU's processTopLevel() treats a null pointer
// as "every entry" (remove every child), not as "nothing". An empty list
// genuinely selects no entry, so the supplied device tree is preserved.
const char *ArmDTPlatform::deleteList (void)
{
  return "()";
}

// Exclude 'options' so IODTPlatformExpert::processTopLevel() does not create
// a placeholder IOPlatformDevice nub at IODeviceTree:/options that shadows
// the canonical IODTNVRAM service published by publishNVRAM().
const char *ArmDTPlatform::excludeList (void)
{
  return "('options')";
}

bool ArmDTPlatform::hasNVRAMProxy (IOService *provider)
{
  IORegistryEntry *chosen = provider->childFromPath ("chosen", gIODTPlane);
  if (chosen == nullptr) {
    return false;
  }
  OSData *bankSize = OSDynamicCast (OSData, chosen->getProperty ("nvram-bank-size"));
  OSData *proxyData = OSDynamicCast (OSData, chosen->getProperty ("nvram-proxy-data"));
  bool valid = (bankSize != nullptr) && (bankSize->getLength () == sizeof (uint32_t)) &&
               (proxyData != nullptr) && (proxyData->getLength () != 0);
  chosen->release ();
  return valid;
}

bool ArmDTPlatform::createDeviceNubs (IOService *provider)
{
  IORegistryEntry *bus = provider->childFromPath ("arm-io", gIODTPlane);
  if (bus == nullptr) {
    return false;
  }
  // IODTPlatformExpert's IOPlatformDevice nubs resolve resources through
  // their provider's IOPlatformExpert::getNubResources. They must therefore
  // be attached to this platform expert, not to the arm-io IOPlatformDevice
  // (ArmVirtPlatform uses the same parent relationship). The device-tree
  // parent remains arm-io, so reg/ranges resolution still follows the bus.
  // Publish every real arm-io child, not only the first pattern match. The
  // GIC lives here, and the UFS host/PHY nodes must be visible to their native
  // drivers too. processTopLevel() still uses deleteList()/excludeList().
  OSIterator *iterator = bus->getChildIterator (gIODTPlane);
  bus->release ();
  if (iterator == nullptr) {
    return false;
  }
  uint32_t count = 0;
  IORegistryEntry *entry;
  while ((entry = OSDynamicCast (IORegistryEntry, iterator->getNextObject ())) != nullptr) {
    IOService *nub = createNub (entry);
    if (nub == nullptr) {
      continue;
    }
    if (!nub->attach (this)) {
      nub->release ();
      continue;
    }
    nub->registerService ();
    nub->release ();
    count++;
  }
  iterator->release ();
  armdt_platform_device_count = count;
  return true;
}

extern "C" {
extern void elden_ufs_queue_halt(void) __attribute__((weak_import));
extern void elden_backlight_power_off_for_halt(void) __attribute__((weak_import));
extern int elden_wake_stop_for_reboot(void) __attribute__((weak_import));
}

static void platformStageReset (void)
{
  // PSCI SYSTEM_RESET via the same SMC conduit as the entry reset probe.
  register uint64_t x0 __asm__ ("x0") = 0x84000009;
  register uint64_t x1 __asm__ ("x1") = 0;
  register uint64_t x2 __asm__ ("x2") = 0;
  register uint64_t x3 __asm__ ("x3") = 0;
  __asm__ volatile ("smc #0" : "+r" (x0) : "r" (x1), "r" (x2), "r" (x3) : "memory");
  for (;;) { __asm__ volatile ("wfe"); }
}

static void platformSystemOff (void)
{
  // PSCI 0.2 SYSTEM_OFF (0x84000008): cleanly powers off SM8750 via TZ/PMIC.
  register uint64_t x0 __asm__ ("x0") = 0x84000008;
  register uint64_t x1 __asm__ ("x1") = 0;
  register uint64_t x2 __asm__ ("x2") = 0;
  register uint64_t x3 __asm__ ("x3") = 0;
  __asm__ volatile ("smc #0" : "+r" (x0) : "r" (x1), "r" (x2), "r" (x3) : "memory");
  for (;;) { __asm__ volatile ("wfe"); }
}

static int armdtHaltRestart (unsigned int type)
{
  if (type == kPEHaltCPU || type == kPEUPSDelayHaltCPU) {
    /* R1-PM-05: Stop & retire non-blocking wake owner before halt/reboot. */
    if (&elden_wake_stop_for_reboot != nullptr) {
      (void)elden_wake_stop_for_reboot ();
    }
    if (&elden_backlight_power_off_for_halt != nullptr) {
      elden_backlight_power_off_for_halt ();
    }
    if (&elden_ufs_queue_halt != nullptr) {
      elden_ufs_queue_halt ();
    }
    IOLog ("ELDEN_PLATFORM haltRestart type=%u -> PSCI SYSTEM_OFF (0x84000008)\n", type);
    IODelay (20000);
    platformSystemOff ();
    return 0;
  }
  if (type == kPERestartCPU) {
    /* R1-PM-05: Retire wake owner & blank AW99706 backlight cleanly on reboot path too. */
    if (&elden_wake_stop_for_reboot != nullptr) {
      (void)elden_wake_stop_for_reboot ();
    }
    if (&elden_backlight_power_off_for_halt != nullptr) {
      elden_backlight_power_off_for_halt ();
    }
    if (&elden_ufs_queue_halt != nullptr) {
      elden_ufs_queue_halt ();
    }
    IOLog ("ELDEN_PLATFORM haltRestart type=%u -> PSCI SYSTEM_RESET (0x84000009)\n", type);
    IODelay (20000);
    platformStageReset ();
    return 0;
  }
  // Preserve default return (-1) for panic restart types (4/7) so elden-panic-delay runs untouched.
  return -1;
}

bool ArmDTPlatform::configure (IOService *provider)
{
  IORegistryEntry *cpus = provider->childFromPath ("cpus", gIODTPlane);
  IORegistryEntry *bus = provider->childFromPath ("arm-io", gIODTPlane);
  IORegistryEntry *defaults = provider->childFromPath ("defaults", gIODTPlane);
  IORegistryEntry *options = provider->childFromPath ("options", gIODTPlane);
  bool structure = (cpus != nullptr) && (bus != nullptr) &&
                   (defaults != nullptr) && (options != nullptr);
  if (cpus != nullptr) { cpus->release (); }
  if (bus != nullptr) { bus->release (); }
  if (defaults != nullptr) { defaults->release (); }
  if (options != nullptr) { options->release (); }
  if (!structure) {
    IOLog ("ArmDTPlatform: required /cpus, /arm-io, /defaults or /options node is absent\n");
    return false;
  }
  if (!hasNVRAMProxy (provider)) {
    IOLog ("ArmDTPlatform: /chosen does not supply a usable CHRP NVRAM proxy\n");
    return false;
  }
  unsigned platformStage = 0;
  PE_parse_boot_argn ("platform-stage", &platformStage, sizeof (platformStage));
  if (platformStage == 1) {
    platformStageReset ();
  }

  // G14-UX (default-OFF opt-in): elden-model=ipad8,9|ipad13,4 overrides root DT model/compatible
  // and matching board/chip identity so hw.machine, hw.model, ChipID, and BoardId match natively
  // (enabling 120Hz game tiers & Stage Manager support without process injection).
  // When unset, 0 mutations -> default iPad7,1 preserved.
  {
    char modelArg[32] = {};
    if (PE_parse_boot_argn ("elden-model", modelArg, sizeof (modelArg))) {
      const char *mStr = nullptr;
      size_t mLen = 0;
      const char *cStr = nullptr;
      size_t cLen = 0;
      const char *tStr = nullptr;
      size_t tLen = 0;
      const char *boardStr = nullptr;
      size_t boardLen = 0;
      const char *prodName = nullptr;
      size_t prodNameLen = 0;
      const char *fallbackStr = nullptr;
      size_t fallbackLen = 0;
      uint32_t chipId = 0;
      uint32_t boardId = 0;
      bool setIds = false;
      if (strcmp (modelArg, "ipad8,9") == 0) {
        static const char kModel89[] = "iPad8,9";
        static const char kCompat89[] = "J417AP\0iPad8,9\0ARM64";
        static const char kTarget89[] = "J417";
        static const char kBoard89[] = "J417AP";
        static const char kProd89[] = "iPad Pro (11-inch) (2nd generation)";
        mStr = kModel89; mLen = sizeof (kModel89);
        cStr = kCompat89; cLen = sizeof (kCompat89);
        tStr = kTarget89; tLen = sizeof (kTarget89);
        boardStr = kBoard89; boardLen = sizeof (kBoard89);
        prodName = kProd89; prodNameLen = sizeof (kProd89);
      } else if (strcmp (modelArg, "ipad13,4") == 0) {
        static const char kModel134[] = "iPad13,4";
        static const char kCompat134[] = "J517AP\0iPad13,4\0ARM64";
        static const char kTarget134[] = "J517";
        static const char kBoard134[] = "J517AP";
        static const char kProd134[] = "iPad Pro (11-inch) (3rd generation)";
        static const char kFallback134[] = "iPad8,9";
        mStr = kModel134; mLen = sizeof (kModel134);
        cStr = kCompat134; cLen = sizeof (kCompat134);
        tStr = kTarget134; tLen = sizeof (kTarget134);
        boardStr = kBoard134; boardLen = sizeof (kBoard134);
        prodName = kProd134; prodNameLen = sizeof (kProd134);
        fallbackStr = kFallback134; fallbackLen = sizeof (kFallback134);
        chipId = 0x00008103u; /* Apple M1 */
        boardId = 0x00000008u; /* J517AP */
        setIds = true;
      }
      if (mStr && cStr) {
        OSData *mData = OSData::withBytes (mStr, (unsigned int)mLen);
        OSData *cData = OSData::withBytes (cStr, (unsigned int)cLen);
        if (mData && cData) {
          provider->setProperty ("model", mData);
          provider->setProperty ("compatible", cData);
        }
        if (mData) { mData->release (); }
        if (cData) { cData->release (); }
        if (tStr) {
          if (OSData *tData = OSData::withBytes (tStr, (unsigned int)tLen)) {
            provider->setProperty ("target-type", tData);
            tData->release ();
          }
        }
        if (boardStr) {
          if (OSData *bData = OSData::withBytes (boardStr, (unsigned int)boardLen)) {
            provider->setProperty ("target-sub-type", bData);
            bData->release ();
          }
        }
        if (setIds) {
          IORegistryEntry *chosen = provider->childFromPath ("chosen", gIODTPlane);
          if (chosen) {
            if (OSData *chData = OSData::withBytes (&chipId, sizeof (chipId))) {
              chosen->setProperty ("chip-id", chData);
              chData->release ();
            }
            if (OSData *bdData = OSData::withBytes (&boardId, sizeof (boardId))) {
              chosen->setProperty ("board-id", bdData);
              bdData->release ();
            }
            chosen->release ();
          }
        }
        IORegistryEntry *product = provider->childFromPath ("product", gIODTPlane);
        if (product) {
          if (prodName) {
            if (OSData *pnData = OSData::withBytes (prodName, (unsigned int)prodNameLen)) {
              product->setProperty ("product-name", pnData);
              product->setProperty ("product-description", pnData);
              pnData->release ();
            }
          }
          if (fallbackStr) {
            if (OSData *fbData = OSData::withBytes (fallbackStr, (unsigned int)fallbackLen)) {
              product->setProperty ("compatible-device-fallback", fbData);
              fbData->release ();
            }
          }
          unsigned subTypeArg = 0;
          uint32_t stVal = 0;
          if (PE_parse_boot_argn ("elden-subtype", &subTypeArg, sizeof (subTypeArg)) && subTypeArg > 0) {
            stVal = (uint32_t)subTypeArg;
          } else if (strcmp (modelArg, "ipad13,4") == 0) {
            unsigned scArg = 1u;
            (void)PE_parse_boot_argn ("elden-screen-class", &scArg, sizeof (scArg));
            /* Restore sc14 -> 2732 alignment for iPadOS InputUI soft keyboard (4B pager handles fullscreen). */
            stVal = (scArg == 14u) ? 2732u : 2388u;
          }
          if (stVal > 0) {
            if (OSData *stData = OSData::withBytes (&stVal, sizeof (stVal))) {
              product->setProperty ("artwork-device-subtype", stData);
              stData->release ();
            }
          }
          if (strcmp (modelArg, "ipad13,4") == 0) {
            uint32_t memClass = 3u;
            char dispModeBuf[16] = "0";
            char appVarBuf[16] = "0";
            (void)PE_parse_boot_argn ("elden-dyn-dispmode", dispModeBuf, sizeof (dispModeBuf));
            (void)PE_parse_boot_argn ("elden-app-variant", appVarBuf, sizeof (appVarBuf));
            dispModeBuf[sizeof (dispModeBuf) - 1] = '\0';
            appVarBuf[sizeof (appVarBuf) - 1] = '\0';
            if (OSData *mcData = OSData::withBytes (&memClass, sizeof (memClass))) {
              product->setProperty ("device-perf-memory-class", mcData);
              mcData->release ();
            }
            if (OSData *dmData = OSData::withBytes (dispModeBuf, (unsigned int)(strlen (dispModeBuf) + 1))) {
              product->setProperty ("artwork-dynamic-displaymode", dmData);
              dmData->release ();
            }
            if (OSData *avData = OSData::withBytes (appVarBuf, (unsigned int)(strlen (appVarBuf) + 1))) {
              product->setProperty ("compatible-app-variant", avData);
              avData->release ();
            }
            unsigned thinBezelArg = 0;
            if (PE_parse_boot_argn ("elden-thin-bezel", &thinBezelArg, sizeof (thinBezelArg))) {
              uint32_t tbVal = thinBezelArg ? 1u : 0u;
              if (OSData *tbData = OSData::withBytes (&tbVal, sizeof (tbVal))) {
                product->setProperty ("thin-bezel", tbData);
                tbData->release ();
              }
            }
          }
          product->release ();
        }
        bool setSocGen = false;
        if (strcmp (modelArg, "ipad13,4") == 0) {
          /* 21H461 libMobileGestalt qeaj75wk3HF4DwQ8qbIi7g (DeviceSupportsEnhancedMultitasking)
           * checks IODeviceTree:/arm-io/soc-generation >= "H14" OR t8103 platform fallback.
           * Set "H14G\0" on /arm-io and "t8103\0" on /platform-name for M1+ Stage Manager support. */
          static const char kPlatName134[] = "t8103";
          if (OSData *pnData = OSData::withBytes (kPlatName134, (unsigned int)sizeof (kPlatName134))) {
            provider->setProperty ("platform-name", pnData);
            pnData->release ();
          }
          IORegistryEntry *armIo = provider->childFromPath ("arm-io", gIODTPlane);
          if (armIo) {
            static const char kSocGen134[] = "H14G";
            if (OSData *sgData = OSData::withBytes (kSocGen134, (unsigned int)sizeof (kSocGen134))) {
              armIo->setProperty ("soc-generation", sgData);
              sgData->release ();
              setSocGen = true;
            }
            armIo->release ();
          }
        }
        unsigned logSubType = 0;
        if (!PE_parse_boot_argn ("elden-subtype", &logSubType, sizeof (logSubType)) || logSubType == 0) {
          unsigned scLogArg = 1u;
          (void)PE_parse_boot_argn ("elden-screen-class", &scLogArg, sizeof (scLogArg));
          logSubType = (strcmp (modelArg, "ipad13,4") == 0) ? ((scLogArg == 14u) ? 2732u : 2388u) : 0u;
        }
        IOLog ("ELDEN_UX model_override=%s board=%s chip_id=0x%x board_id=0x%x subtype=%u soc_gen=%s (opt-in elden-model=%s)\n",
               mStr, boardStr, setIds ? chipId : 0u, setIds ? boardId : 0u, logSubType,
               setSocGen ? "H14G" : "stock", modelArg);
      }
    }
  }

  // The inherited implementation publishes real IODTNVRAM from /chosen,
  // then attaches the CPU and top-level nubs. No identity or resource is
  // invented here; failure is returned instead of replaced with a stub.
  if (!IODTPlatformExpert::configure (provider)) {
    return false;
  }
  // XNU's IOKitInitializeTime waits up to 30 s for the "IORTC" resource before it sets the calendar. On a platform whose device
  // tree describes no real-time clock (/arm-io/rtc) no driver will ever publish it, and every boot stalled for nearly the whole
  // timeout (sheng: 28 s of silence before storage starts, macOS run43/run44/run47). Such a platform says at once that there is
  // nothing to wait for. The calendar starts from getGMTTimeOfDay() below and the time daemon sets it.
  IORegistryEntry *rtc = provider->childFromPath ("arm-io/rtc", gIODTPlane);
  if (rtc != nullptr) {
    rtc->release ();
  } else {
    publishResource ("IORTC");
  }
  if (platformStage == 2) {
    platformStageReset ();
  }

  OSIterator *iterator = getChildIterator (gIOServicePlane);
  if (iterator == nullptr) {
    return false;
  }
  uint32_t count = 0;
  uint32_t cpuCount = 0;
  uint32_t busCount = 0;
  uint32_t defaultsCount = 0;
  IORegistryEntry *child;
  while ((child = OSDynamicCast (IORegistryEntry, iterator->getNextObject ())) != nullptr) {
    count++;
    OSData *type = OSDynamicCast (OSData, child->getProperty ("device_type"));
    if ((type != nullptr) && (type->getLength () == 4) &&
        (memcmp (type->getBytesNoCopy (), "cpu", 4) == 0)) {
      cpuCount++;
    }
    if (strcmp (child->getName (), "arm-io") == 0) {
      busCount++;
    }
    if (strcmp (child->getName (), "defaults") == 0) {
      defaultsCount++;
    }
  }
  iterator->release ();
  armdt_platform_child_count = count;
  armdt_platform_cpu_count = cpuCount;
  armdt_platform_bus_count = busCount;
  armdt_platform_defaults_count = defaultsCount;
  armdt_platform_nvram_proxy = 1;
  armdt_platform_configured = 1;
  // Publish the bus child devices (interrupt controller, VirtIO MMIO, ...)
  // as real IOPlatformDevice nubs. No driver is started here.
  if (!createDeviceNubs (provider)) {
    return false;
  }
  if (platformStage == 3) {
    platformStageReset ();
  }
  // Explicit hardware A/B diagnostic: reach the end of the real platform
  // configuration and panic before publishing the service. The payload's
  // panic-screen probe makes this observable without a serial console.
  unsigned platformProbe = 0;
  PE_parse_boot_argn ("platform-panic", &platformProbe, sizeof (platformProbe));
  if (platformProbe != 0 || platformStage == 4) {
    platformStageReset ();
  }
  unsigned psciHalt = 1;
  PE_parse_boot_argn ("elden-psci-halt", &psciHalt, sizeof (psciHalt));
  if (psciHalt != 0 && PE_halt_restart == nullptr) {
    PE_halt_restart = &armdtHaltRestart;
    IOLog ("ELDEN_PLATFORM PE_halt_restart armed (PSCI SYSTEM_OFF/RESET)\n");
  }
  registerService ();
  if (platformStage == 5) {
    platformStageReset ();
  }
  return true;
}
