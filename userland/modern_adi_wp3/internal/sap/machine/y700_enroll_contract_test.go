package machine

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"testing"
)

func TestY700StoreIdentity(t *testing.T) {
	validMAC := []byte{0x02, 0x11, 0x22, 0x33, 0x44, 0x55}
	id, err := DeriveY700StoreIdentity(validMAC)
	if err != nil {
		t.Fatalf("valid MAC rejected: %v", err)
	}
	if id.GUID != "021122334455" {
		t.Fatalf("GUID = %q, want 021122334455", id.GUID)
	}
	if id.Serial != "54C8B0A98822334455" {
		t.Fatalf("Serial = %q, want 54C8B0A98822334455", id.Serial)
	}

	for _, tc := range []struct {
		name string
		mac  []byte
	}{
		{"short", []byte{0x02, 0x11, 0x22}},
		{"all-zero", []byte{0x00, 0x00, 0x00, 0x00, 0x00, 0x00}},
		{"dummy-02", []byte{0x02, 0x00, 0x00, 0x00, 0x00, 0x00}},
		{"multicast", []byte{0x03, 0x11, 0x22, 0x33, 0x44, 0x55}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if _, err := DeriveY700StoreIdentity(tc.mac); err == nil {
				t.Fatalf("invalid MAC %s was accepted", tc.name)
			}
		})
	}
}

func makeSyntheticDirectFPSENR2() ([]byte, [16]byte) {
	blob := make([]byte, y700FPSENR2Len)
	copy(blob[:8], y700FPSENR2Magic)
	binary.BigEndian.PutUint32(blob[8:12], 2)
	binary.BigEndian.PutUint32(blob[12:16], y700FPSENR2Len)
	var expectedRaw16 [16]byte
	for i := 0; i < 16; i++ {
		blob[y700FPSENR2ModelKeyOff+i] = byte(0xA0 + i)
		expectedRaw16[i] = byte(0xA0+i) ^ 0x30
	}
	// whitening[72:88] remains all zero
	for tbl := 0; tbl < 16; tbl++ {
		for i := 0; i < 256; i++ {
			blob[y700FPSENR2DecodeOff+tbl*256+i] = byte(i)
		}
	}
	return blob, expectedRaw16
}

func TestY700DirectFPSENR2Contract(t *testing.T) {
	blob, want := makeSyntheticDirectFPSENR2()
	got, err := ValidateAndDeriveDirectFPSENR2(blob)
	if err != nil {
		t.Fatalf("direct FPSENR2 rejected: %v", err)
	}
	if !bytes.Equal(got[:], want[:]) {
		t.Fatalf("raw16 mismatch: got %x, want %x", got, want)
	}

	// Reject non-zero whitening
	badWhite := append([]byte(nil), blob...)
	badWhite[75] = 0x01
	if _, err := ValidateAndDeriveDirectFPSENR2(badWhite); err == nil {
		t.Fatal("non-zero whitening accepted")
	}

	// Reject non-identity inputDecode (including in later tables, e.g. table 15)
	badDec := append([]byte(nil), blob...)
	badDec[y700FPSENR2DecodeOff+15*256+5] = 0xFF
	if _, err := ValidateAndDeriveDirectFPSENR2(badDec); err == nil {
		t.Fatal("non-identity inputDecode accepted")
	}

	// Reject mismatched declared length
	badLen := append([]byte(nil), blob...)
	binary.BigEndian.PutUint32(badLen[12:16], 4176)
	if _, err := ValidateAndDeriveDirectFPSENR2(badLen); err == nil {
		t.Fatal("mismatched declared length accepted")
	}

	// Explicitly reject FPSENR3 (8708B)
	fpsenr3 := make([]byte, y700FPSENR3Len)
	copy(fpsenr3[:7], y700FPSENR3Magic)
	if _, err := ValidateAndDeriveDirectFPSENR2(fpsenr3); err == nil {
		t.Fatal("FPSENR3 (8708B) was accepted")
	}
}

func TestY700PinnedAssetTotalsAndVerification(t *testing.T) {
	if got := sumPinSizes(PinnedAssetsV4); got != y700AssetsV4TotalBytes {
		t.Fatalf("v4 total bytes = %d, want %d", got, y700AssetsV4TotalBytes)
	}
	if got := sumPinSizes(PinnedAssetsV5); got != y700AssetsV5TotalBytes {
		t.Fatalf("v5 total bytes = %d, want %d", got, y700AssetsV5TotalBytes)
	}

	// Verify VerifyPinnedAssetSet catches size/hash mismatch on synthetic pins
	sample := []byte("synthetic-asset")
	sum := sha256.Sum256(sample)
	pins := []AssetPin{{Name: "test", Size: len(sample), SHA256: hex.EncodeToString(sum[:])}}
	if err := VerifyPinnedAssetSet(pins, map[string][]byte{"test": sample}); err != nil {
		t.Fatalf("valid synthetic pin rejected: %v", err)
	}
	if err := VerifyPinnedAssetSet(pins, map[string][]byte{"test": []byte("tampered-asset!")}); err == nil {
		t.Fatal("tampered asset accepted")
	}
}
