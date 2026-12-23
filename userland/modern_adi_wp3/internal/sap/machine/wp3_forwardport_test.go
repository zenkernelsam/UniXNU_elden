package machine

import (
	"bytes"
	"testing"

	"github.com/londek/ipadecrypt/internal/sap/unicorn"
)

func TestWP3ShimReplaceAndWrap(t *testing.T) {
	m := newServiceTestMachine(t)

	addr, err := m.services.addFunction("_wp3_test_fn", func() error {
		return m.engine.RegWrite(unicorn.RegX0, 41)
	})
	if err != nil {
		t.Fatalf("addFunction: %v", err)
	}

	if err := m.services.wrapFunction("_wp3_test_fn", func(base shimHandler) shimHandler {
		return func() error {
			if err := base(); err != nil {
				return err
			}
			v, err := m.engine.RegRead(unicorn.RegX0)
			if err != nil {
				return err
			}
			return m.engine.RegWrite(unicorn.RegX0, v+1)
		}
	}); err != nil {
		t.Fatalf("wrapFunction: %v", err)
	}

	got, err := m.invoke(addr)
	if err != nil {
		t.Fatalf("invoke wrapped: %v", err)
	}
	if got != 42 {
		t.Fatalf("wrapped return = %d, want 42", got)
	}

	if err := m.services.replaceFunction("_wp3_test_fn", func() error {
		return m.engine.RegWrite(unicorn.RegX0, 99)
	}); err != nil {
		t.Fatalf("replaceFunction: %v", err)
	}

	got, err = m.invoke(addr)
	if err != nil {
		t.Fatalf("invoke replaced: %v", err)
	}
	if got != 99 {
		t.Fatalf("replaced return = %d, want 99", got)
	}
}

func TestWP3ContentPOSIXVirtualSIDB(t *testing.T) {
	m := newServiceTestMachine(t)
	v := &contentFS{files: map[string][]byte{}}
	if err := v.installPOSIX(m.services); err != nil {
		t.Fatalf("installPOSIX: %v", err)
	}

	call := func(name string, args ...uint64) uint64 {
		t.Helper()
		res, err := m.invoke(m.services.symbols[name], args...)
		if err != nil {
			t.Fatalf("invoke %s: %v", name, err)
		}
		return res
	}

	sidbPath := append([]byte("/var/db/fpsd/SC Info/SC Info.sidb"), 0)
	pathPtr, err := m.scratch(sidbPath, uint64(len(sidbPath)))
	if err != nil {
		t.Fatal(err)
	}
	payload := []byte("SYNTHETIC_WP3_SIDB_PAYLOAD_0123456789")
	bufPtr, err := m.scratch(payload, uint64(len(payload)))
	if err != nil {
		t.Fatal(err)
	}

	const (
		oRDWR  = 0x0002
		oCREAT = 0x0200
		oTRUNC = 0x0400
	)
	fd := call("_open", pathPtr, oRDWR|oCREAT|oTRUNC, 0o600)
	if int64(fd) < 0 {
		t.Fatalf("_open failed: %d", int64(fd))
	}
	written := call("_write", fd, bufPtr, uint64(len(payload)))
	if written != uint64(len(payload)) {
		t.Fatalf("_write = %d, want %d", written, len(payload))
	}
	if rc := call("_close", fd); rc != 0 {
		t.Fatalf("_close = %d, want 0", rc)
	}

	// Verify captured in virtual FS without touching host disk.
	stored, ok := v.files["/var/db/fpsd/SC Info/SC Info.sidb"]
	if !ok {
		t.Fatalf("virtual FS did not capture SC Info.sidb (keys: %v)", v.files)
	}
	if !bytes.Equal(stored, payload) {
		t.Fatalf("virtual FS payload mismatch: got %q, want %q", stored, payload)
	}
}
