package record

import (
	"encoding/hex"
	"encoding/json"
	"os"
	"reflect"
	"testing"
)

type vectors struct {
	Valid []struct {
		Hex        string          `json:"hex"`
		Record     json.RawMessage `json:"record"`
		EvidenceHi string          `json:"evidence_hi"`
		EvidenceLo string          `json:"evidence_lo"`
	} `json:"valid"`
	Invalid []struct {
		Hex   string `json:"hex"`
		Error string `json:"error"`
	} `json:"invalid"`
}

// The vectors are produced by the Python reference. Both implementations must
// decode the valid ones to the same record and reject the invalid ones with the same code.
func TestSharedVectors(t *testing.T) {
	data, err := os.ReadFile("../vectors/record-v1.json")
	if err != nil {
		t.Fatal(err)
	}
	var v vectors
	if err = json.Unmarshal(data, &v); err != nil {
		t.Fatal(err)
	}
	if len(v.Valid) < 4 || len(v.Invalid) < 12 {
		t.Fatalf("too few vectors: %d valid, %d invalid", len(v.Valid), len(v.Invalid))
	}
	for i, item := range v.Valid {
		raw, _ := hex.DecodeString(item.Hex)
		decoded, err := Decode(raw)
		if err != nil {
			t.Fatalf("valid vector %d rejected: %v", i, err)
		}
		got, _ := json.Marshal(decoded)
		var a, b any
		_ = json.Unmarshal(got, &a)
		_ = json.Unmarshal(item.Record, &b)
		if !reflect.DeepEqual(a, b) {
			t.Errorf("valid vector %d decodes differently:\n go     %s\n python %s", i, got, item.Record)
		}
		hi, lo := EvidenceLimbs(raw)
		if hi != item.EvidenceHi || lo != item.EvidenceLo {
			t.Errorf("valid vector %d: evidence digest differs", i)
		}
	}
	for i, item := range v.Invalid {
		raw, _ := hex.DecodeString(item.Hex)
		if _, err := Decode(raw); err == nil || err.Error() != item.Error {
			t.Errorf("invalid vector %d: want %q, got %v", i, item.Error, err)
		}
	}
}
