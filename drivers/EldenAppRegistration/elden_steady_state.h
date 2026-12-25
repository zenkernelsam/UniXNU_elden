// SPDX-License-Identifier: BSD-2-Clause-Patent
// Y700 Elden (21H461) Steady-State Registration Fingerprint ported from SwitchAppRegistration.
#pragma once

#import <Foundation/Foundation.h>

struct EldenSteadyStatePaths {
    NSString *journalPath;
    NSString *appliedPath;
    NSString *statePath;
    NSString *stagedApplications;
    NSString *overlayApplications;
    NSString *applications;
    NSString *installerApp;
    NSString *internalDaemonRoot;
    NSString *migrationSentinel;
    NSString *migrationMarker;
    NSString *migrationPrefs;
    NSString *osBuild;
    BOOL allowLsStoreEpermFallback;
};

NSDictionary *elden_steady_state_compute(const EldenSteadyStatePaths *paths);
NSDictionary *elden_steady_state_compute_with_error(const EldenSteadyStatePaths *paths, NSError **error);
BOOL elden_steady_state_matches(const EldenSteadyStatePaths *paths, NSArray<NSString *> **prunedApplied);
BOOL elden_steady_state_matches_with_reason(const EldenSteadyStatePaths *paths,
                                            NSArray<NSString *> **prunedApplied,
                                            NSString **reasonOut);
BOOL elden_steady_state_save(const EldenSteadyStatePaths *paths, NSError **error);
