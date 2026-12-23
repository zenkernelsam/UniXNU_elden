# elden-fairplayd host state-machine prototype

This directory is the offline, host-testable state machine for the Gate 4
`elden-fairplayd` startup/re-registration service. It does not touch the device,
the kernel registry, Apple accounts, or credential contents.

## Behavior

- `Rebuild(ctx)`: once at startup, load the managed-app manifest and re-register
  every bundle in sorted bundle-ID order. A failure is isolated to that bundle,
  reported in `Statuses().LastError`, and returned joined; other bundles still
  register.
- `InstallOrUpdate(ctx, Bundle)`: validate, unregister the previous record if
  present, register the new record, then atomically persist the manifest. On a
  register failure it restores the old registration. On a manifest-save failure
  it unregisters the new record and restores the old record.
- `Uninstall(ctx, ID)`: idempotent when the RAM-only registry already lost the
  entry (`ErrNotRegistered`). Persists manifest removal; on save failure it
  re-registers the old record.
- `FileManifest`: JSON containing only bundle IDs, app paths, generations, and
  artifact paths (binary/SINF/SUPF/credential path). It never contains
  credential bytes. Directory mode 0700, file mode 0600, temp-file + rename
  atomic replacement.
- No polling: startup calls `Rebuild` once; install/update/uninstall are
  explicit events.

## Run host tests

```sh
go test -C D:\Desktop\Git\Patch\Y700-Elden\worktrees\y700-fairplay-pager-spike\userland\fairplayd -count=1 -v ./...
```

## fpdec_y700 adapter

`CLIRegistrar` (registrar.go) invokes the real CLI:

- `Register`: for each artifact, `fpdec_y700 register <binary> <sinf> <supf> <cred> --replace --dev <device>`;
  expects stdout `registered`; on a later artifact failure rolls back already
  registered artifacts in reverse order.
- `Unregister`: for each slice in reverse order, `fpdec_y700 unregister <dev> <ino> <cpu_type> <cpu_subtype> --dev <device>`;
  expects stdout `unregistered`. stderr `error: not_registered` maps to
  `ErrNotRegistered`; real I/O failures stay errors.
- Host tests use a scripted `Runner` fake to verify exact argv, order, rollback,
  unexpected stdout and not-found mapping. The `fpdec_y700` CLI now maps
  kernel `ENOENT` to `FPDEC_ERR_NOT_FOUND` (`not_registered`); `EIO` and
  unset-errno failures remain `ioctl_failed`.

## Host executable entrypoint

`go build -C userland/fairplayd -o <out> ./cmd/elden-fairplayd` builds the host
CLI prototype. Commands:

```text
elden-fairplayd rebuild   --manifest PATH [--fpdec PATH] [--dev PATH]
elden-fairplayd install   --manifest PATH --record PATH [--fpdec PATH] [--dev PATH]
elden-fairplayd uninstall --manifest PATH --id BUNDLE_ID [--fpdec PATH] [--dev PATH]
```

Each one-shot `install`/`uninstall` first runs `Rebuild` to hydrate the existing
manifest (a long-running daemon instead runs `Rebuild` once at startup and then
handles events). Entrypoint tests use a fake runner and cover lifecycle,
idempotent uninstall after registry loss, fail-closed install, and usage errors.

## Not yet wired (Gate 4 remaining)

- An executable `elden-fairplayd` entrypoint/manifest producer wired to
  `CLIRegistrar`; the rebuilt fpdec_y700 device binary must include the new
  `not_registered` mapping before device use.
- Root LaunchDaemon plist/launchd cache entry and boot ordering after
  `/dev/elden_fp` is ready.
- Real install hook integration (finish/finalize before LaunchServices launch)
  and `libEldenInstallPolicy.dylib` cryptid=1 + provider-ready gating.
- Device acceptance with reboot/update/uninstall and `elden-cs-skip=0` / normal
  AMFI. None of those are claimed by this host prototype.
