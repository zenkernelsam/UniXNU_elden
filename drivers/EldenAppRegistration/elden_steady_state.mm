// SPDX-License-Identifier: BSD-2-Clause-Patent
// Y700 Elden (21H461) Steady-State Registration Fingerprint ported from SwitchAppRegistration.
// Goal 13 (G13-01): explicit NSError/reason reporting, errno hygiene, stagedApplications
// fallback, EACCES-safe sentinel check, and .csstore transient wait support.
#import "elden_steady_state.h"

#include <dirent.h>
#include <errno.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/sysctl.h>

static NSString *const kSteadyRegister = @"Register";
static NSString *const kSteadyUnregister = @"Unregister";
static NSString *const kSteadyIdentifier = @"BundleIdentifier";
static NSString *const kSteadyToken = @"Token";
static NSString *const kSteadyErrorDomain = @"org.unixnu.elden.appregd.steady";

static void elden_set_steady_error(NSError **error, NSInteger code, NSString *reason)
{
    if (!error)
        return;
    *error = [NSError errorWithDomain:kSteadyErrorDomain
                                 code:code
                             userInfo:@{NSLocalizedDescriptionKey : reason ?: @"unknown"}];
}

static NSString *elden_os_build(NSString *overrideBuild, NSError **error)
{
    if (overrideBuild.length)
        return overrideBuild;
    char build[64] = {0};
    size_t size = sizeof(build);
    errno = 0;
    if (sysctlbyname("kern.osversion", build, &size, NULL, 0) || !build[0]) {
        elden_set_steady_error(error, 1, [NSString stringWithFormat:@"os_build:errno=%d", errno]);
        return nil;
    }
    build[sizeof(build) - 1] = '\0';
    return @(build);
}

static NSString *elden_file_mod_token(NSString *path, BOOL allowMissing, NSString *label, NSError **error)
{
    if (!path.length) {
        if (allowMissing)
            return @"absent";
        elden_set_steady_error(error, 2, [NSString stringWithFormat:@"%@:empty_path", label]);
        return nil;
    }
    struct stat st;
    errno = 0;
    if (stat(path.fileSystemRepresentation, &st)) {
        const int err = errno;
        if (allowMissing && (err == ENOENT || err == ENOTDIR))
            return @"absent";
        elden_set_steady_error(error, 2, [NSString stringWithFormat:@"%@:stat_errno=%d", label, err]);
        return nil;
    }
    if (!S_ISREG(st.st_mode)) {
        elden_set_steady_error(error, 2, [NSString stringWithFormat:@"%@:not_reg", label]);
        return nil;
    }
    return [NSString stringWithFormat:@"%llu:%lld:%ld.%09ld", (unsigned long long)st.st_ino,
                                      (long long)st.st_size, st.st_mtimespec.tv_sec, st.st_mtimespec.tv_nsec];
}

static NSString *elden_file_birth_mod_token(NSString *path, BOOL allowMissing, NSString *label, NSError **error)
{
    if (!path.length) {
        if (allowMissing)
            return @"absent";
        elden_set_steady_error(error, 3, [NSString stringWithFormat:@"%@:empty_path", label]);
        return nil;
    }
    struct stat st;
    errno = 0;
    if (lstat(path.fileSystemRepresentation, &st)) {
        const int err = errno;
        if (allowMissing && (err == ENOENT || err == ENOTDIR))
            return @"absent";
        elden_set_steady_error(error, 3, [NSString stringWithFormat:@"%@:lstat_errno=%d", label, err]);
        return nil;
    }
    if (!S_ISREG(st.st_mode)) {
        elden_set_steady_error(error, 3, [NSString stringWithFormat:@"%@:not_reg", label]);
        return nil;
    }
    return [NSString stringWithFormat:@"%llu:%ld.%09ld:%ld.%09ld",
                                      (unsigned long long)st.st_ino, st.st_birthtimespec.tv_sec,
                                      st.st_birthtimespec.tv_nsec, st.st_mtimespec.tv_sec, st.st_mtimespec.tv_nsec];
}

// Dynamic InternalDaemon traversal (0 hardcoded UUIDs).
static NSArray<NSString *> *elden_ls_store_anchors(NSString *internalDaemonRoot,
                                                   BOOL allowEpermFallback,
                                                   NSError **error)
{
    if (!internalDaemonRoot.length) {
        elden_set_steady_error(error, 4, @"ls_stores:empty_root");
        return nil;
    }
    errno = 0;
    DIR *root = opendir(internalDaemonRoot.fileSystemRepresentation);
    if (!root) {
        const int err = errno;
        if (allowEpermFallback && (err == EPERM || err == EACCES)) {
            return @[ [NSString stringWithFormat:@"ls_stores:eperm-fallback:%d", err] ];
        }
        elden_set_steady_error(error, 4, [NSString stringWithFormat:@"ls_stores:opendir_errno=%d", err]);
        return nil;
    }
    NSMutableArray<NSString *> *anchors = [NSMutableArray new];
    struct dirent *entry = NULL;
    while ((entry = readdir(root)) != NULL) {
        if (!strcmp(entry->d_name, ".") || !strcmp(entry->d_name, ".."))
            continue;
        NSString *uuid = @(entry->d_name);
        if (!uuid.length)
            continue;
        NSString *caches =
            [[internalDaemonRoot stringByAppendingPathComponent:uuid] stringByAppendingPathComponent:@"Library/Caches"];
        errno = 0;
        DIR *dir = opendir(caches.fileSystemRepresentation);
        if (!dir)
            continue;
        struct dirent *cacheEntry = NULL;
        while ((cacheEntry = readdir(dir)) != NULL) {
            const char *name = cacheEntry->d_name;
            static const char prefix[] = "com.apple.LaunchServices-";
            static const char suffix[] = ".csstore";
            const size_t len = strlen(name);
            if (len < sizeof(prefix) - 1 + sizeof(suffix) - 1 || strncmp(name, prefix, sizeof(prefix) - 1) ||
                strcmp(name + len - (sizeof(suffix) - 1), suffix))
                continue;
            NSString *fileName = @(name);
            NSString *fullPath = [caches stringByAppendingPathComponent:fileName];
            struct stat st;
            errno = 0;
            if (!lstat(fullPath.fileSystemRepresentation, &st) && S_ISREG(st.st_mode)) {
                [anchors addObject:[NSString stringWithFormat:@"%@/%@|%llu:%ld.%09ld", uuid, fileName,
                                                              (unsigned long long)st.st_ino,
                                                              st.st_birthtimespec.tv_sec, st.st_birthtimespec.tv_nsec]];
            }
        }
        closedir(dir);
    }
    closedir(root);
    if (!anchors.count) {
        elden_set_steady_error(error, 5, @"ls_stores:empty");
        return nil;
    }
    [anchors sortUsingSelector:@selector(compare:)];
    return anchors;
}

static NSArray<NSString *> *elden_dir_apps_fingerprint(NSString *sourceDir, NSString *applications,
                                                       NSString *label, NSError **error)
{
    if (!sourceDir.length)
        return @[];
    errno = 0;
    DIR *dir = opendir(sourceDir.fileSystemRepresentation);
    if (!dir) {
        const int err = errno;
        if (err == ENOENT || err == ENOTDIR)
            return @[];
        elden_set_steady_error(error, 6, [NSString stringWithFormat:@"%@:opendir_errno=%d", label, err]);
        return nil;
    }
    NSMutableArray<NSString *> *names = [NSMutableArray new];
    struct dirent *entry = NULL;
    while ((entry = readdir(dir)) != NULL) {
        NSString *name = @(entry->d_name);
        if (name.length && [name.pathExtension isEqualToString:@"app"])
            [names addObject:name];
    }
    closedir(dir);
    [names sortUsingSelector:@selector(compare:)];

    NSMutableArray<NSString *> *records = [NSMutableArray arrayWithCapacity:names.count];
    for (NSString *name in names) {
        NSString *appInfoPath =
            [[applications stringByAppendingPathComponent:name] stringByAppendingPathComponent:@"Info.plist"];
        NSError *appErr = nil;
        NSString *token = elden_file_mod_token(appInfoPath, NO, name, &appErr);
        if (!token) {
            // G13-01: If a staged/overlay .app is not yet exposed under /Applications (or bindfs
            // hides it), fall back to sourceDir/<name>/Info.plist so one non-unioned entry never
            // poisons steady-state fingerprinting for the whole boot.
            NSString *srcInfoPath =
                [[sourceDir stringByAppendingPathComponent:name] stringByAppendingPathComponent:@"Info.plist"];
            NSError *srcErr = nil;
            token = elden_file_mod_token(srcInfoPath, NO, name, &srcErr);
            if (!token) {
                elden_set_steady_error(
                    error, 6,
                    [NSString stringWithFormat:@"%@:%@", label,
                                               srcErr ? srcErr.localizedDescription : appErr.localizedDescription]);
                return nil;
            }
        }
        [records addObject:[NSString stringWithFormat:@"%@|%@", name, token]];
    }
    return records;
}

static NSString *elden_installer_fingerprint(NSString *installerApp, NSError **error)
{
    if (!installerApp.length)
        return @"absent";
    struct stat dirSt;
    errno = 0;
    if (stat(installerApp.fileSystemRepresentation, &dirSt)) {
        const int err = errno;
        if (err == ENOENT || err == ENOTDIR)
            return @"absent";
        elden_set_steady_error(error, 7, [NSString stringWithFormat:@"installer:stat_errno=%d", err]);
        return nil;
    }
    if (!S_ISDIR(dirSt.st_mode)) {
        elden_set_steady_error(error, 7, @"installer:not_dir");
        return nil;
    }
    return elden_file_mod_token([installerApp stringByAppendingPathComponent:@"Info.plist"], NO, @"installer_info",
                                error);
}

NSDictionary *elden_steady_state_compute_with_error(const EldenSteadyStatePaths *paths, NSError **error)
{
    if (!paths) {
        elden_set_steady_error(error, 1, @"paths:null");
        return nil;
    }
    NSString *sentinelState = @"absent";
    if (paths->migrationSentinel.length) {
        struct stat sentinelSt;
        errno = 0;
        if (!lstat(paths->migrationSentinel.fileSystemRepresentation, &sentinelSt)) {
            elden_set_steady_error(error, 8, @"sentinel:present");
            return nil;
        }
        const int err = errno;
        if (err == ENOENT || err == ENOTDIR) {
            sentinelState = @"absent";
        } else if (err == EACCES || err == EPERM) {
            // G13-01: Under UserName=mobile, a root-owned 0700 /private/var/datamigrator returns
            // EACCES/EPERM rather than ENOENT; record that state instead of poisoning steady-state.
            sentinelState = [NSString stringWithFormat:@"inaccessible:%d", err];
        } else {
            elden_set_steady_error(error, 8, [NSString stringWithFormat:@"sentinel:errno=%d", err]);
            return nil;
        }
    }

    NSString *osBuild = elden_os_build(paths->osBuild, error);
    if (!osBuild)
        return nil;
    NSArray<NSString *> *lsStores =
        elden_ls_store_anchors(paths->internalDaemonRoot, paths->allowLsStoreEpermFallback, error);
    if (!lsStores.count)
        return nil;
    NSArray<NSString *> *stagedApps =
        elden_dir_apps_fingerprint(paths->stagedApplications, paths->applications, @"staged", error);
    if (!stagedApps)
        return nil;
    NSArray<NSString *> *overlayApps =
        elden_dir_apps_fingerprint(paths->overlayApplications, paths->applications, @"overlay", error);
    if (!overlayApps)
        return nil;
    NSString *installer = elden_installer_fingerprint(paths->installerApp, error);
    if (!installer)
        return nil;
    NSString *migrationMarker = elden_file_birth_mod_token(paths->migrationMarker, YES, @"mig_marker", error);
    if (!migrationMarker)
        return nil;
    NSString *migrationPrefs = elden_file_mod_token(paths->migrationPrefs, YES, @"mig_prefs", error);
    if (!migrationPrefs)
        return nil;

    return @{
        @"Version" : @2,
        @"OSBuild" : osBuild,
        @"LSStores" : lsStores,
        @"StagedApps" : stagedApps,
        @"OverlayApps" : overlayApps,
        @"Installer" : installer,
        @"MigrationSentinel" : sentinelState,
        @"MigrationMarker" : migrationMarker,
        @"MigrationPrefs" : migrationPrefs,
    };
}

NSDictionary *elden_steady_state_compute(const EldenSteadyStatePaths *paths)
{
    return elden_steady_state_compute_with_error(paths, nil);
}

BOOL elden_steady_state_matches_with_reason(const EldenSteadyStatePaths *paths,
                                            NSArray<NSString *> **prunedApplied,
                                            NSString **reasonOut)
{
    if (prunedApplied)
        *prunedApplied = nil;
    if (reasonOut)
        *reasonOut = nil;
    if (!paths) {
        if (reasonOut)
            *reasonOut = @"paths:null";
        return NO;
    }

    NSArray *listed = [NSArray arrayWithContentsOfFile:paths->appliedPath];
    NSSet *applied = [NSSet setWithArray:listed ?: @[]];
    NSMutableSet<NSString *> *journalTokens = [NSMutableSet new];

    struct stat journalSt;
    errno = 0;
    if (!lstat(paths->journalPath.fileSystemRepresentation, &journalSt)) {
        NSDictionary *journal = [NSDictionary dictionaryWithContentsOfFile:paths->journalPath];
        if (![journal isKindOfClass:NSDictionary.class]) {
            if (reasonOut)
                *reasonOut = @"journal:bad_plist";
            return NO;
        }
        for (NSString *stage in @[ kSteadyUnregister, kSteadyRegister ]) {
            id byPath = journal[stage];
            if (!byPath)
                continue;
            if (![byPath isKindOfClass:NSDictionary.class]) {
                if (reasonOut)
                    *reasonOut = @"journal:bad_stage";
                return NO;
            }
            for (NSString *path in byPath) {
                if (![path isKindOfClass:NSString.class]) {
                    if (reasonOut)
                        *reasonOut = @"journal:bad_key";
                    return NO;
                }
                NSDictionary *entry = byPath[path];
                const BOOL app = path.pathComponents.count == 3 && [path hasPrefix:@"/Applications/"] &&
                                 [path.pathExtension isEqualToString:@"app"];
                if (!app || ![entry isKindOfClass:NSDictionary.class] ||
                    ![entry[kSteadyToken] isKindOfClass:NSString.class] ||
                    ![entry[kSteadyIdentifier] isKindOfClass:NSString.class]) {
                    if (reasonOut)
                        *reasonOut = @"journal:bad_entry";
                    return NO;
                }
                NSString *token = entry[kSteadyToken];
                if (![applied containsObject:token]) {
                    if (reasonOut)
                        *reasonOut = @"journal:unapplied";
                    return NO;
                }
                [journalTokens addObject:token];
            }
        }
    } else if (errno != ENOENT && errno != ENOTDIR) {
        if (reasonOut)
            *reasonOut = [NSString stringWithFormat:@"journal:errno=%d", errno];
        return NO;
    }

    NSDictionary *saved = [NSDictionary dictionaryWithContentsOfFile:paths->statePath];
    if (![saved isKindOfClass:NSDictionary.class]) {
        if (reasonOut)
            *reasonOut = @"state:missing";
        return NO;
    }
    NSError *computeError = nil;
    NSDictionary *current = elden_steady_state_compute_with_error(paths, &computeError);
    if (!current) {
        if (reasonOut)
            *reasonOut = computeError ? computeError.localizedDescription : @"compute:nil";
        return NO;
    }
    if (![saved isEqualToDictionary:current]) {
        if (reasonOut) {
            NSMutableArray<NSString *> *diffs = [NSMutableArray new];
            for (NSString *key in [current.allKeys sortedArrayUsingSelector:@selector(compare:)]) {
                if (![saved[key] isEqual:current[key]])
                    [diffs addObject:key];
            }
            *reasonOut = diffs.count
                             ? [NSString stringWithFormat:@"mismatch:%@", [diffs componentsJoinedByString:@","]]
                             : @"mismatch:extra_keys";
        }
        return NO;
    }

    if (prunedApplied && ![journalTokens isEqualToSet:applied])
        *prunedApplied = [journalTokens.allObjects sortedArrayUsingSelector:@selector(compare:)];
    return YES;
}

BOOL elden_steady_state_matches(const EldenSteadyStatePaths *paths, NSArray<NSString *> **prunedApplied)
{
    return elden_steady_state_matches_with_reason(paths, prunedApplied, nil);
}

BOOL elden_steady_state_save(const EldenSteadyStatePaths *paths, NSError **error)
{
    NSDictionary *current = elden_steady_state_compute_with_error(paths, error);
    if (!current)
        return NO;
    NSData *data = [NSPropertyListSerialization dataWithPropertyList:current
                                                              format:NSPropertyListBinaryFormat_v1_0
                                                             options:0
                                                               error:error];
    return data && [data writeToFile:paths->statePath
                             options:NSDataWritingAtomic | NSDataWritingFileProtectionNone
                               error:error];
}
