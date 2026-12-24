// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host unit test for elden_steady_state (Goal 13 G13-01).
#import "elden_steady_state.h"

#include <cassert>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <sys/stat.h>
#include <unistd.h>

static void writeFile(NSString *path, NSString *content)
{
    NSString *dir = [path stringByDeletingLastPathComponent];
    NSError *err = nil;
    BOOL ok = [[NSFileManager defaultManager] createDirectoryAtPath:dir
                                        withIntermediateDirectories:YES
                                                         attributes:nil
                                                              error:&err];
    assert(ok);
    ok = [content writeToFile:path atomically:YES encoding:NSUTF8StringEncoding error:&err];
    assert(ok);
}

int main(void)
{
    @autoreleasepool {
        char tmpl[] = "/tmp/elden_steady_test.XXXXXX";
        char *rootC = mkdtemp(tmpl);
        assert(rootC != nullptr);
        NSString *root = @(rootC);

        NSString *daemonRoot = [root stringByAppendingPathComponent:@"InternalDaemon"];
        NSString *stagedDir = [root stringByAppendingPathComponent:@"staged_system_apps"];
        NSString *overlayDir = [root stringByAppendingPathComponent:@"overlay_apps"];
        NSString *appsDir = [root stringByAppendingPathComponent:@"Applications"];
        NSString *sentinel = [root stringByAppendingPathComponent:@"datamigrator/migrate"];
        NSString *marker = [root stringByAppendingPathComponent:@"system-app-migration"];
        NSString *prefs = [root stringByAppendingPathComponent:@"com.apple.migration.plist"];
        NSString *statePath = [root stringByAppendingPathComponent:@"state.plist"];
        NSString *appliedPath = [root stringByAppendingPathComponent:@"applied.plist"];
        NSString *journalPath = [root stringByAppendingPathComponent:@"journal.plist"];

        [[NSFileManager defaultManager] createDirectoryAtPath:daemonRoot withIntermediateDirectories:YES attributes:nil error:nil];
        [[NSFileManager defaultManager] createDirectoryAtPath:stagedDir withIntermediateDirectories:YES attributes:nil error:nil];
        [[NSFileManager defaultManager] createDirectoryAtPath:appsDir withIntermediateDirectories:YES attributes:nil error:nil];

        EldenSteadyStatePaths paths = {
            .journalPath = journalPath,
            .appliedPath = appliedPath,
            .statePath = statePath,
            .stagedApplications = stagedDir,
            .overlayApplications = overlayDir,
            .applications = appsDir,
            .installerApp = [appsDir stringByAppendingPathComponent:@"EldenInstaller.app"],
            .internalDaemonRoot = daemonRoot,
            .migrationSentinel = sentinel,
            .migrationMarker = marker,
            .migrationPrefs = prefs,
            .osBuild = @"21H461",
        };

        // 1. Empty InternalDaemon -> must fail with explicit NSError "ls_stores:empty"
        NSError *err = nil;
        errno = EACCES; // intentionally dirty errno before call
        NSDictionary *d = elden_steady_state_compute_with_error(&paths, &err);
        assert(d == nil);
        assert(err != nil);
        assert([err.localizedDescription isEqualToString:@"ls_stores:empty"]);

        // 2. Add .csstore anchor + staged app ONLY in stagedDir (not in /Applications) -> fallback must succeed!
        NSString *csstore = [daemonRoot stringByAppendingPathComponent:
            @"6E86927D-2636-4786-8C1D-A481E53E973B/Library/Caches/com.apple.LaunchServices-5028-v2.csstore"];
        writeFile(csstore, @"csstore-v1");
        writeFile([stagedDir stringByAppendingPathComponent:@"Notes.app/Info.plist"], @"<plist/>");

        err = nil;
        errno = EPERM; // dirty errno must not poison lstat(sentinel)
        assert(elden_steady_state_save(&paths, &err) == YES);
        assert(err == nil);

        // 3. Steady-state must match immediately
        NSArray<NSString *> *pruned = nil;
        NSString *reason = nil;
        assert(elden_steady_state_matches_with_reason(&paths, &pruned, &reason) == YES);
        assert(reason == nil);

        // 4. Present migration sentinel must block steady-state with explicit reason
        writeFile(sentinel, @"");
        err = nil;
        assert(elden_steady_state_compute_with_error(&paths, &err) == nil);
        assert([err.localizedDescription isEqualToString:@"sentinel:present"]);
        assert(elden_steady_state_matches_with_reason(&paths, &pruned, &reason) == NO);
        assert([reason isEqualToString:@"sentinel:present"]);
        unlink(sentinel.fileSystemRepresentation);

        // 5. EACCES on root-like 0000 datamigrator dir must NOT poison steady-state (records inaccessible:13)
        NSString *dmDir = [sentinel stringByDeletingLastPathComponent];
        chmod(dmDir.fileSystemRepresentation, 0000);
        if (geteuid() != 0) {
            err = nil;
            NSDictionary *d2 = elden_steady_state_compute_with_error(&paths, &err);
            assert(d2 != nil);
            assert([d2[@"MigrationSentinel"] isEqualToString:@"inaccessible:13"]);
        }
        chmod(dmDir.fileSystemRepresentation, 0755);

        // 6. Changing .csstore anchor invalidates steady-state with mismatch:LSStores
        unlink(csstore.fileSystemRepresentation);
        writeFile(csstore, @"csstore-v2-rebuilt");
        assert(elden_steady_state_matches_with_reason(&paths, &pruned, &reason) == NO);
        assert(reason != nil);

        [[NSFileManager defaultManager] removeItemAtPath:root error:nil];
        printf("PASS: elden_steady_state_test (all 6 G13-01 assertions green)\n");
    }
    return 0;
}
