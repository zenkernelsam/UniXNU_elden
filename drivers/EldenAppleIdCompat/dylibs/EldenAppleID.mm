// SPDX-License-Identifier: BSD-2-Clause-Patent
// Y700 Elden (21H461) Clean-Room Apple ID Keychain & AMS Compatibility Library.
// Ported from brunostjohn/ios-on-switch-lmao commit 9f681c335.
//   - In akd / accountsd: strips kSecAttrAccessControl and downgrades
//     kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly (akpu) ->
//     kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly (cku) so Apple ID tokens
//     persist on devices without SEP passcode hardware.
//   - In appstored / itunesstored / AppStore / amsaccountsd: provides the 11 public
//     absinthe-requests AMS bag rules (eliminating AMSErrorDomain 204) and returns nil
//     from -[AMSUserAgent _sharedComponentFairPlayDeviceType] to avoid FairPlay stall.
#import <Foundation/Foundation.h>
#import <Security/Security.h>
#include <objc/runtime.h>
#include <os/log.h>
#include <string.h>
#include "EldenAbsintheBag.h"

static BOOL elden_is_keychain_daemon(const char *name)
{
    return name && (!strcmp(name, "akd") || !strcmp(name, "accountsd"));
}

static BOOL elden_is_ams_client(const char *name)
{
    return name && (!strcmp(name, "appstored") || !strcmp(name, "itunesstored") ||
                    !strcmp(name, "AppStore") || !strcmp(name, "amsaccountsd"));
}

static CFDictionaryRef elden_copy_sanitized_keychain_dict(CFDictionaryRef query)
{
    if (!query)
        return NULL;
    BOOL needs_rewrite = CFDictionaryContainsKey(query, kSecAttrAccessControl);
    CFTypeRef acc = CFDictionaryGetValue(query, kSecAttrAccessible);
    if (acc && CFEqual(acc, kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly))
        needs_rewrite = YES;
    if (!needs_rewrite)
        return NULL;
    CFMutableDictionaryRef copy = CFDictionaryCreateMutableCopy(kCFAllocatorDefault, 0, query);
    if (!copy)
        return NULL;
    CFDictionaryRemoveValue(copy, kSecAttrAccessControl);
    if (acc && CFEqual(acc, kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly)) {
        CFDictionarySetValue(copy, kSecAttrAccessible, kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly);
    }
    return copy;
}

#if !ELDEN_APPLEID_TEST
static BOOL elden_keychain_interpose_active;

static OSStatus elden_sec_item_add(CFDictionaryRef attributes, CFTypeRef *result)
{
    if (elden_keychain_interpose_active) {
        CFDictionaryRef sanitized = elden_copy_sanitized_keychain_dict(attributes);
        if (sanitized) {
            OSStatus st = SecItemAdd(sanitized, result);
            CFRelease(sanitized);
            return st;
        }
    }
    return SecItemAdd(attributes, result);
}

static OSStatus elden_sec_item_update(CFDictionaryRef query, CFDictionaryRef attributesToUpdate)
{
    if (elden_keychain_interpose_active) {
        CFDictionaryRef s_query = elden_copy_sanitized_keychain_dict(query);
        CFDictionaryRef s_attrs = elden_copy_sanitized_keychain_dict(attributesToUpdate);
        if (s_query || s_attrs) {
            OSStatus st = SecItemUpdate(s_query ? s_query : query, s_attrs ? s_attrs : attributesToUpdate);
            if (s_query) CFRelease(s_query);
            if (s_attrs) CFRelease(s_attrs);
            return st;
        }
    }
    return SecItemUpdate(query, attributesToUpdate);
}

__attribute__((used)) static const struct {
    const void *replacement;
    const void *original;
} elden_sec_interpose[] __attribute__((section("__DATA,__interpose"))) = {
    {reinterpret_cast<const void *>(elden_sec_item_add), reinterpret_cast<const void *>(SecItemAdd)},
    {reinterpret_cast<const void *>(elden_sec_item_update), reinterpret_cast<const void *>(SecItemUpdate)},
};

static id elden_fairplay_device_type_nil(id self, SEL _cmd)
{
    (void)self;
    (void)_cmd;
    return nil;
}

static NSArray *elden_frozen_absinthe_array(void)
{
    static NSArray *cached = nil;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        NSData *data = [NSData dataWithBytes:kEldenAbsintheRequestsJson length:strlen(kEldenAbsintheRequestsJson)];
        id parsed = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
        if ([parsed isKindOfClass:[NSArray class]])
            cached = parsed;
    });
    return cached;
}

static IMP g_orig_bag_array_for_key = NULL;
static id elden_bag_array_for_key(id self, SEL _cmd, NSString *key)
{
    using Fn = id (*)(id, SEL, NSString *);
    id res = g_orig_bag_array_for_key ? reinterpret_cast<Fn>(g_orig_bag_array_for_key)(self, _cmd, key) : nil;
    if (!res && [key isEqualToString:@"absinthe-requests"]) {
        Class bagValCls = objc_getClass("AMSBagValue");
        SEL frozenSel = sel_registerName("frozenBagValueWithKey:value:valueType:");
        if (bagValCls && [bagValCls respondsToSelector:frozenSel]) {
            using FrozenFn = id (*)(id, SEL, NSString *, id, NSUInteger);
            Method m = class_getClassMethod(bagValCls, frozenSel);
            if (m) {
                return reinterpret_cast<FrozenFn>(method_getImplementation(m))(
                    bagValCls, frozenSel, key, elden_frozen_absinthe_array(), 0 /* AMSBagValueTypeArray */);
            }
        }
    }
    return res;
}

__attribute__((constructor)) static void elden_appleid_start(void)
{
    const char *name = getprogname();
    if (!name)
        return;
    @autoreleasepool {
        if (elden_is_keychain_daemon(name)) {
            elden_keychain_interpose_active = YES;
        }
        if (elden_is_ams_client(name)) {
            Class ua = objc_getClass("AMSUserAgent");
            SEL fpSel = sel_registerName("_sharedComponentFairPlayDeviceType");
            if (ua && class_getInstanceMethod(ua, fpSel)) {
                Method m = class_getInstanceMethod(ua, fpSel);
                class_replaceMethod(ua, fpSel, reinterpret_cast<IMP>(elden_fairplay_device_type_nil),
                                    method_getTypeEncoding(m));
            }
            Class shim = objc_getClass("ISAMSBagShim");
            SEL arrSel = sel_registerName("arrayForKey:");
            if (shim && class_getInstanceMethod(shim, arrSel)) {
                Method m = class_getInstanceMethod(shim, arrSel);
                g_orig_bag_array_for_key = class_replaceMethod(
                    shim, arrSel, reinterpret_cast<IMP>(elden_bag_array_for_key), method_getTypeEncoding(m));
            }
        }
    }
}
#endif
