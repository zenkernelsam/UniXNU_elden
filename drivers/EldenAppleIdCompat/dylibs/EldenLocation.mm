// SPDX-License-Identifier: BSD-2-Clause-Patent
// Y700 Elden (21H461) Clean-Room locationd Mescal/SAP De-block Library.
// Ported from brunostjohn/ios-on-switch-lmao commit 9f681c335.
// -[CLMescalSigner initInSilo:] blocks locationd waiting on fairplayd (which has no
// FairPlayIOKitUserClient on this port). Returning nil takes locationd's own SAP-init
// failure fallback path without modifying any Apple system binary.
#import <Foundation/Foundation.h>
#include <objc/runtime.h>
#include <os/log.h>
#include <stdlib.h>
#include <string.h>

static NSError *elden_location_error(NSString *reason)
{
    return [NSError errorWithDomain:@"org.unixnu.elden.location"
                               code:1
                           userInfo:@{NSLocalizedDescriptionKey : reason}];
}

static NS_RETURNS_RETAINED id elden_init_in_silo(__attribute__((ns_consumed)) id self, SEL selector, id silo)
{
    (void)self;
    (void)selector;
    (void)silo;
    return nil;
}

static BOOL elden_matches_init_in_silo(Method method)
{
    if (method_getNumberOfArguments(method) != 3)
        return NO;
    char *ret = method_copyReturnType(method);
    char *arg0 = method_copyArgumentType(method, 0);
    char *arg1 = method_copyArgumentType(method, 1);
    char *arg2 = method_copyArgumentType(method, 2);
    BOOL ok = ret && arg0 && arg1 && arg2 && !strcmp(ret, "@") && !strcmp(arg0, "@") && !strcmp(arg1, ":") &&
              !strcmp(arg2, "@");
    free(ret);
    free(arg0);
    free(arg1);
    free(arg2);
    return ok;
}

extern "C" BOOL elden_location_activate_class(Class signer, NSError **error)
{
    if (!signer)
        return YES;
    SEL selector = sel_registerName("initInSilo:");
    Method method = class_getInstanceMethod(signer, selector);
    if (!method)
        return YES;
    Class superclass = class_getSuperclass(signer);
    if (superclass && method == class_getInstanceMethod(superclass, selector))
        return YES;
    if (!elden_matches_init_in_silo(method)) {
        if (error)
            *error = elden_location_error(@"Unexpected -[CLMescalSigner initInSilo:] ABI");
        return NO;
    }
    class_replaceMethod(signer, selector, reinterpret_cast<IMP>(elden_init_in_silo), method_getTypeEncoding(method));
    return YES;
}

#if !ELDEN_LOCATION_TEST
__attribute__((constructor)) static void elden_location_start(void)
{
    const char *name = getprogname();
    if (!name || strcmp(name, "locationd") != 0)
        return;
    @autoreleasepool {
        NSError *error = nil;
        if (!elden_location_activate_class(objc_getClass("CLMescalSigner"), &error)) {
            os_log_error(OS_LOG_DEFAULT, "EldenLocation: %{public}@", error);
        }
    }
}
#endif
