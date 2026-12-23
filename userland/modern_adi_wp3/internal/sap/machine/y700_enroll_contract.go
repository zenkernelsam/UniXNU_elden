package machine

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"fmt"
	"strings"
)

const (
	// Direct FPSENR2 wire contract (Y700 SSOT §6.1 / §12):
	// magic(8)="FPSENR2\0", ver_be(4)=2, len_be(4)=4184, identity(32), selector(8),
	// key[56:72](16), whitening[72:88](16)==0, inputDecode[88:4184](16*256)==identity.
	y700FPSENR2Len         = 4184
	y700FPSENR3Len         = 8708
	y700FPSENR2Magic       = "FPSENR2\x00"
	y700FPSENR3Magic       = "FPSENR3"
	y700FPSENR2ModelKeyOff = 56 // 16B modelKey[56:72] -> XOR 0x30 => raw16
	y700FPSENR2WhiteStart  = 72
	y700FPSENR2WhiteEnd    = 88
	y700FPSENR2DecodeOff   = 88 // 16 * 256 = 4096-byte inputDecode tables

	// Pinned macOS 27.0.1 / 26A434 total sizes (never mix v4 and v5 sets).
	y700AssetsV4TotalBytes = 174733872
	y700AssetsV5TotalBytes = 78249168
)

// Y700StoreIdentity binds a fixed 6-byte unicast MAC to StoreAMD / guid / serial / KBSync.
type Y700StoreIdentity struct {
	MAC    [6]byte
	GUID   string // uppercase hex(MAC)
	Serial string // 54 c8 b0 a9 88 + MAC[2:] (uppercase hex)
}

// DeriveY700StoreIdentity validates a 6-byte unicast MAC (rejecting all-zero,
// 02:00:00:00:00:00, and multicast MACs) and derives deterministic PR #69 guid & serial.
func DeriveY700StoreIdentity(mac []byte) (Y700StoreIdentity, error) {
	if len(mac) != 6 {
		return Y700StoreIdentity{}, fmt.Errorf("store MAC must be 6 bytes, got %d", len(mac))
	}
	if mac[0]&0x01 != 0 {
		return Y700StoreIdentity{}, errors.New("store MAC must be unicast (LSB of byte 0 must be 0)")
	}
	allZero := true
	for _, b := range mac {
		if b != 0 {
			allZero = false
			break
		}
	}
	if allZero {
		return Y700StoreIdentity{}, errors.New("store MAC must not be all-zero")
	}
	if bytes.Equal(mac, []byte{0x02, 0x00, 0x00, 0x00, 0x00, 0x00}) {
		return Y700StoreIdentity{}, errors.New("store MAC must not be Apple dummy 02:00:00:00:00:00")
	}

	var id Y700StoreIdentity
	copy(id.MAC[:], mac)
	id.GUID = strings.ToUpper(hex.EncodeToString(mac))
	serialBytes := append([]byte{0x54, 0xc8, 0xb0, 0xa9, 0x88}, mac[2:]...)
	id.Serial = strings.ToUpper(hex.EncodeToString(serialBytes))
	return id, nil
}

// ValidateAndDeriveDirectFPSENR2 checks all strict direct-FPSENR2 invariants
// (rejecting FPSENR3 8708B and non-direct FPSENR2) and returns raw16 = modelKey XOR 0x30.
func ValidateAndDeriveDirectFPSENR2(blob []byte) ([16]byte, error) {
	var raw16 [16]byte
	if len(blob) == y700FPSENR3Len || (len(blob) >= 7 && string(blob[:7]) == y700FPSENR3Magic) {
		return raw16, errors.New("FPSENR3 (8708B) is unsupported by redwood/fpdec_y700; do not feed directly")
	}
	if len(blob) != y700FPSENR2Len {
		return raw16, fmt.Errorf("invalid FPSENR2 length %d (expected %d)", len(blob), y700FPSENR2Len)
	}
	if string(blob[:8]) != y700FPSENR2Magic {
		return raw16, errors.New("invalid FPSENR2 magic")
	}
	ver := binary.BigEndian.Uint32(blob[8:12])
	if ver != 2 {
		return raw16, fmt.Errorf("invalid FPSENR2 version %d (expected 2)", ver)
	}
	declaredLen := binary.BigEndian.Uint32(blob[12:16])
	if declaredLen != y700FPSENR2Len {
		return raw16, fmt.Errorf("invalid FPSENR2 declared length %d (expected %d)", declaredLen, y700FPSENR2Len)
	}
	for i := y700FPSENR2WhiteStart; i < y700FPSENR2WhiteEnd; i++ {
		if blob[i] != 0 {
			return raw16, fmt.Errorf("non-direct FPSENR2: whitening[%d] = %#x != 0", i, blob[i])
		}
	}
	for tbl := 0; tbl < 16; tbl++ {
		base := y700FPSENR2DecodeOff + tbl*256
		for i := 0; i < 256; i++ {
			if blob[base+i] != byte(i) {
				return raw16, fmt.Errorf("non-direct FPSENR2: inputDecode[%d][%d] = %#x != %#x", tbl, i, blob[base+i], byte(i))
			}
		}
	}
	for i := 0; i < 16; i++ {
		raw16[i] = blob[y700FPSENR2ModelKeyOff+i] ^ 0x30
	}
	return raw16, nil
}

// AssetPin describes a pinned macOS 27.0.1/26A434 asset without embedding binaries.
type AssetPin struct {
	Name   string
	Size   int
	SHA256 string
}

// PinnedAssetsV4 matches ipadecrypt PR #69 (apple-assets-macos-27-26A434-arm64-v4, 174,733,872 B).
var PinnedAssetsV4 = []AssetPin{
	{"AppleMediaServices", 14813888, "95f4558aa2c0ccd9f96ed479e336b630b46bf4b4e0baabc1c1ac8c7d55e21ab4"},
	{"commerce", 8092640, "76de40a4a32f691947cb926ce3b128d2fc446f7cac9755f831c406cf5a316ac9"},
	{"adid", 9797952, "1fec225b6917206e3d9b00fe636c04878f82bfd06a87a4b6941711de60efab5b"},
	{"CoreFP", 94842464, "2c30fa2b5f695fd66c0360dce72f54757d03ddb7107549715c12cb359a003b46"},
	{"CoreFP.icxs", 7365344, "cb8f55330ec567da3e692dab5f5388bed0312dd9093340477c5759078cc2aa7b"},
	{"fairplayd", 37689264, "28b4c7b2a5a0409c5020da55fc3984713a8e2b0eec8557076c8717f7166d003e"},
	{"FairPlayIOKit", 2132320, "47452960ec010d3a80b02cceec73a65f8a9758850fd0fb7b2fdac7a5d1b81025"},
}

// PinnedAssetsV5 matches Switch-lmao pins.bzl (apple-assets-macos-27-26A434-arm64-v5, 78,249,168 B).
var PinnedAssetsV5 = []AssetPin{
	{"AppleMediaServices", 14813888, "95f4558aa2c0ccd9f96ed479e336b630b46bf4b4e0baabc1c1ac8c7d55e21ab4"},
	{"commerce", 2735088, "c4b2088dd39aeb353f59cb57597902e8317aec66ae7da0414b03c5f932771343"},
	{"adid", 3047808, "43419a206c28bc93ecb8884256088d18306a0a462350f83adbced8e60a94e390"},
	{"CoreFP", 30764976, "afbc123e688a822d980d5816cc2b52f69fde669d1dca92cf85627e1cbee587f6"},
	{"CoreFP.icxs", 7365344, "cb8f55330ec567da3e692dab5f5388bed0312dd9093340477c5759078cc2aa7b"},
	{"fairplayd", 17389744, "1e58d37e9602dd0ca5e24b14762063b6c310248b4d3a94272771d815e4ea1784"},
	{"FairPlayIOKit", 2132320, "47452960ec010d3a80b02cceec73a65f8a9758850fd0fb7b2fdac7a5d1b81025"},
}

// VerifyPinnedAssetSet validates a complete map of asset bytes against a single
// homogeneous pin set (either all v4 or all v5; never mixed).
func VerifyPinnedAssetSet(pins []AssetPin, files map[string][]byte) error {
	if len(files) != len(pins) {
		return fmt.Errorf("asset count = %d, expected %d", len(files), len(pins))
	}
	for _, p := range pins {
		data, ok := files[p.Name]
		if !ok {
			return fmt.Errorf("missing pinned asset %s", p.Name)
		}
		if len(data) != p.Size {
			return fmt.Errorf("asset %s size = %d, expected %d", p.Name, len(data), p.Size)
		}
		sum := sha256.Sum256(data)
		if hex.EncodeToString(sum[:]) != p.SHA256 {
			return fmt.Errorf("asset %s SHA-256 mismatch", p.Name)
		}
	}
	return nil
}

func sumPinSizes(pins []AssetPin) int {
	total := 0
	for _, p := range pins {
		total += p.Size
	}
	return total
}
