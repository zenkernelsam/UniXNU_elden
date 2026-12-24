/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Goal 13 (G13-01 / R7-USR-01): Exact-CDHash AMFI IOUserClient MACF grant for elden-appregd.
 *
 * On iPadOS 17.7 (21H461), elden-appregd runs as UserName=mobile with
 * com.apple.private.amfi.can-check-trust-cache=true, passing the IOKit entitlement check
 * but hitting mac_iokit_check_open() when InstalledContentLibrary/MIExecutableBundle opens
 * AppleMobileFileIntegrityUserClient on non-steady-state repair boots.
 *
 * Security scope: ONLY class "AppleMobileFileIntegrityUserClient" AND ONLY exact process
 * name "elden-appregd" AND exact 20-byte SHA-256 CDHash from EldenAppregdCdhash.h (SSOT).
 * All other processes, user clients, and code signatures keep their original MACF verdict.
 */
#include "EldenAppregdCdhash.h"

static bool
elden_appregd_caller_matches(void)
{
	proc_t p = current_proc();
	if (!p) {
		return false;
	}
	const char *pname = proc_best_name(p);
	if (!pname || strcmp(pname, "elden-appregd") != 0) {
		return false;
	}
	static const unsigned char expected[20] = { ELDEN_APPREGD_CDHASH_BYTES };
	unsigned char actual[20];
	if (proc_getcdhash(p, actual) != 0) {
		return false;
	}
	return memcmp(actual, expected, sizeof(expected)) == 0;
}

static bool
elden_appregd_amfi_service_grant(IOService * service)
{
	if (!service) {
		return false;
	}
	const OSMetaClass *mc = service->getMetaClass();
	const char *cls = mc ? mc->getClassName() : nullptr;
	if (!cls || strcmp(cls, "AppleMobileFileIntegrity") != 0) {
		return false;
	}
	return elden_appregd_caller_matches();
}

static bool
elden_appregd_amfi_grant(IOUserClient * client)
{
	if (!client) {
		return false;
	}
	const OSMetaClass *mc = client->getMetaClass();
	const char *cls = mc ? mc->getClassName() : nullptr;
	if (!cls || strcmp(cls, "AppleMobileFileIntegrityUserClient") != 0) {
		return false;
	}
	return elden_appregd_caller_matches();
}
