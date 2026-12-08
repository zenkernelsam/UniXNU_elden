// SPDX-License-Identifier: BSD-2-Clause-Patent
// Y700 Elden (21H461) Clean-Room mobileactivationd Activation Compatibility Library.
// Ported from brunostjohn/ios-on-switch-lmao commit 9f681c335.
// Intercepts only the 4 development-fuse MobileGestalt keys inside mobileactivationd and
// swizzles -[DeviceType should_hactivate] -> YES so Apple's own dealwith_activation produces
// the exact NSDictionary format MadGate expects.
#import <CoreFoundation/CoreFoundation.h>
#import <Foundation/Foundation.h>
#include <objc/runtime.h>
#include <os/log.h>
#include <stdlib.h>
#include <string.h>

#if !ELDEN_ACTIVATION_TEST
extern "C" CFTypeRef MGCopyAnswer(CFStringRef key);
static BOOL elden_activation_is_target;
#endif

static NSError *elden_activation_error(NSString *reason)
{
    return [NSError errorWithDomain:@"org.unixnu.elden.activation"
                               code:1
                           userInfo:@{NSLocalizedDescriptionKey : reason}];
}

extern "C" BOOL elden_activation_forced_answer(CFStringRef key, int *value)
{
    char name[64];
    if (!key || !value || !CFStringGetCString(key, name, sizeof(name), kCFStringEncodingUTF8))
        return NO;
    if (!strcmp(name, "CertificateProductionStatus") || !strcmp(name, "EffectiveProductionStatusAp")) {
        *value = 0;
        return YES;
    }
    if (!strcmp(name, "CertificateSecurityMode") || !strcmp(name, "EffectiveSecurityModeSEP")) {
        *value = 1;
        return YES;
    }
    return NO;
}

extern "C" CFTypeRef elden_activation_copy_answer(CFStringRef key, BOOL active, CFTypeRef (*fallback)(CFStringRef))
{
    int forced = 0;
    if (active && elden_activation_forced_answer(key, &forced))
        return CFNumberCreate(kCFAllocatorDefault, kCFNumberIntType, &forced);
    return fallback ? fallback(key) : NULL;
}

#if !ELDEN_ACTIVATION_TEST
static CFTypeRef elden_mg_copy_answer(CFStringRef key)
{
    return elden_activation_copy_answer(key, elden_activation_is_target, MGCopyAnswer);
}

__attribute__((used)) static const struct {
    const void *replacement;
    const void *original;
} elden_mg_interpose[] __attribute__((section("__DATA,__interpose"))) = {
    {reinterpret_cast<const void *>(elden_mg_copy_answer), reinterpret_cast<const void *>(MGCopyAnswer)},
};
#endif

static BOOL elden_should_hactivate(id self, SEL selector)
{
    (void)self;
    (void)selector;
    return YES;
}

static BOOL elden_matches_should_hactivate(Method method)
{
    if (method_getNumberOfArguments(method) != 2)
        return NO;
    char *ret = method_copyReturnType(method);
    char *arg0 = method_copyArgumentType(method, 0);
    char *arg1 = method_copyArgumentType(method, 1);
    BOOL ok =
        ret && arg0 && arg1 && (!strcmp(ret, "B") || !strcmp(ret, "c")) && !strcmp(arg0, "@") && !strcmp(arg1, ":");
    free(ret);
    free(arg0);
    free(arg1);
    return ok;
}

extern "C" BOOL elden_activation_activate_class(Class deviceType, NSError **error)
{
    if (!deviceType)
        return YES;
    SEL selector = sel_registerName("should_hactivate");
    Method method = class_getInstanceMethod(deviceType, selector);
    Class superclass = class_getSuperclass(deviceType);
    if (method && (!superclass || method != class_getInstanceMethod(superclass, selector))) {
        if (!elden_matches_should_hactivate(method)) {
            if (error)
                *error = elden_activation_error(@"Unexpected -[DeviceType should_hactivate] ABI");
            return NO;
        }
        class_replaceMethod(deviceType, selector, reinterpret_cast<IMP>(elden_should_hactivate),
                            method_getTypeEncoding(method));
    }
    return YES;
}

#if !ELDEN_ACTIVATION_TEST
__attribute__((constructor)) static void elden_activation_start(void)
{
    const char *name = getprogname();
    elden_activation_is_target = name != NULL && strcmp(name, "mobileactivationd") == 0;
    if (!elden_activation_is_target)
        return;
    @autoreleasepool {
        NSError *error = nil;
        if (!elden_activation_activate_class(objc_getClass("DeviceType"), &error)) {
            os_log_error(OS_LOG_DEFAULT, "EldenActivation: %{public}@", error);
        }
    }
}
#endif
