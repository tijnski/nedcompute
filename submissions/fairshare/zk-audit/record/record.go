// Package record is the Go reference for the canonical private audit record,
// schema onegov-audit-record/v1. The Python reference is
// tooling/inferentienet/confidential_audit/records.py. Both must accept and
// reject exactly the same bytes, with the same stable codes; shared vectors in
// vectors/record-v1.json enforce that.
//
// The prover never needs this package: its witness holds only the circuit
// projection. It exists so that the serialization has two implementations.
package record

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"fmt"
	"math/big"
	"regexp"
)

var (
	magic          = []byte("OGAR\x01")
	evidenceDomain = []byte("OneGov/confidential-audit/evidence/v1\x00")
	token          = regexp.MustCompile(`\A[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}\z`)
)

const (
	maxReceipt = 16384
	maxRecord  = 32768
)

// Record mirrors the Python dictionary. A nil pointer or nil slice is "absent".
// Unknown usage is absent, never zero.
type Record struct {
	Network          string  `json:"network"`
	Origin           string  `json:"origin"`
	Requester        *string `json:"requester"`
	Job              string  `json:"job"`
	Attempt          string  `json:"attempt"`
	Kind             uint8   `json:"kind"`
	FirstAttempt     uint8   `json:"first_attempt"`
	Executor         *string `json:"executor"`
	Site             *string `json:"site"`
	Model            *string `json:"model"`
	Classification   uint8   `json:"classification"`
	Tier             uint8   `json:"tier"`
	Task             string  `json:"task"`
	Relation         uint8   `json:"relation"`
	PolicyVersion    string  `json:"policy_version"`
	TariffVersion    string  `json:"tariff_version"`
	Outcome          uint8   `json:"outcome"`
	Source           uint8   `json:"source"`
	InTokens         *uint32 `json:"in_tokens"`
	OutTokens        *uint32 `json:"out_tokens"`
	Units            *uint64 `json:"units"`
	Charge           *uint64 `json:"charge"`
	AdjCredit        uint64  `json:"adj_credit"`
	AdjDebit         uint64  `json:"adj_debit"`
	RefSeq           *uint64 `json:"ref_seq"`
	EvidenceKind     uint8   `json:"evidence_kind"`
	Receipt          *string `json:"receipt"` // hex
	ReceiptKey       *string `json:"receipt_key"`
	AcceptedAt       *uint64 `json:"accepted_at"`
	FirstPersistedAt uint64  `json:"first_persisted_at"`
	Deadline         uint64  `json:"deadline"`
	ContentManifest  *string `json:"content_manifest"` // hex
	ContentPurpose   *string `json:"content_purpose"`
	ContentBlinding  *string `json:"content_blinding"` // hex
}

type reader struct {
	raw    []byte
	offset int
	err    error
}

func (r *reader) fail(code string) {
	if r.err == nil {
		r.err = errors.New(code)
	}
}

func (r *reader) take(size int) []byte {
	if r.err != nil {
		return nil
	}
	if size < 0 || r.offset+size > len(r.raw) {
		r.fail("truncated_record")
		return nil
	}
	out := r.raw[r.offset : r.offset+size]
	r.offset += size
	return out
}

func (r *reader) present() bool {
	flag := r.take(1)
	if r.err != nil {
		return false
	}
	if flag[0] > 1 {
		r.fail("noncanonical_record")
		return false
	}
	return flag[0] == 1
}

func (r *reader) u8() uint8 {
	if data := r.take(1); data != nil {
		return data[0]
	}
	return 0
}

func (r *reader) u32() uint32 {
	if data := r.take(4); data != nil {
		return binary.BigEndian.Uint32(data)
	}
	return 0
}

func (r *reader) u64() uint64 {
	if data := r.take(8); data != nil {
		return binary.BigEndian.Uint64(data)
	}
	return 0
}

func (r *reader) text() string {
	head := r.take(2)
	if head == nil {
		return ""
	}
	data := r.take(int(binary.BigEndian.Uint16(head)))
	if r.err != nil {
		return ""
	}
	if !token.Match(data) {
		r.fail("invalid_record_text")
		return ""
	}
	return string(data)
}

func (r *reader) uuid() string {
	data := r.take(16)
	if data == nil {
		return ""
	}
	h := hex.EncodeToString(data)
	return fmt.Sprintf("%s-%s-%s-%s-%s", h[0:8], h[8:12], h[12:16], h[16:20], h[20:32])
}

func (r *reader) blob() []byte {
	head := r.take(4)
	if head == nil {
		return nil
	}
	size := binary.BigEndian.Uint32(head)
	if size > maxReceipt {
		r.fail("invalid_record_bytes")
		return nil
	}
	return r.take(int(size))
}

func optional[T any](r *reader, read func() T) *T {
	if !r.present() {
		return nil
	}
	value := read()
	if r.err != nil {
		return nil
	}
	return &value
}

func hexOf(data []byte) string { return hex.EncodeToString(data) }

// Decode is strict: no trailing bytes, no alternative encoding, every semantic rule.
func Decode(raw []byte) (*Record, error) {
	if len(raw) > maxRecord || !bytes.HasPrefix(raw, magic) {
		return nil, errors.New("unsupported_record")
	}
	r := &reader{raw: raw, offset: len(magic)}
	out := &Record{}
	out.Network = r.text()
	out.Origin = r.text()
	out.Requester = optional(r, r.text)
	out.Job = r.uuid()
	out.Attempt = r.uuid()
	out.Kind = r.u8()
	out.FirstAttempt = r.u8()
	out.Executor = optional(r, r.text)
	out.Site = optional(r, r.text)
	out.Model = optional(r, r.text)
	out.Classification = r.u8()
	out.Tier = r.u8()
	out.Task = r.text()
	out.Relation = r.u8()
	out.PolicyVersion = r.text()
	out.TariffVersion = r.text()
	out.Outcome = r.u8()
	out.Source = r.u8()
	out.InTokens = optional(r, r.u32)
	out.OutTokens = optional(r, r.u32)
	out.Units = optional(r, r.u64)
	out.Charge = optional(r, r.u64)
	out.AdjCredit = r.u64()
	out.AdjDebit = r.u64()
	out.RefSeq = optional(r, r.u64)
	out.EvidenceKind = r.u8()
	out.Receipt = optional(r, func() string { return hexOf(r.blob()) })
	out.ReceiptKey = optional(r, r.text)
	out.AcceptedAt = optional(r, r.u64)
	out.FirstPersistedAt = r.u64()
	out.Deadline = r.u64()
	out.ContentManifest = optional(r, func() string { return hexOf(r.take(32)) })
	out.ContentPurpose = optional(r, r.text)
	out.ContentBlinding = optional(r, func() string { return hexOf(r.take(32)) })
	if r.err != nil {
		return nil, r.err
	}
	if r.offset != len(raw) {
		return nil, errors.New("trailing_record_bytes")
	}
	if err := out.Validate(); err != nil {
		return nil, err
	}
	return out, nil
}

// Validate applies the semantic rules of the schema, in the same order as the Python reference.
func (r *Record) Validate() error {
	limits := []struct {
		value uint8
		limit uint8
	}{
		{r.Kind, 2}, {r.FirstAttempt, 2}, {r.Classification, 4}, {r.Tier, 3}, {r.Relation, 4},
		{r.Outcome, 7}, {r.Source, 4}, {r.EvidenceKind, 3},
	}
	for _, item := range limits {
		if item.value >= item.limit {
			return errors.New("invalid_record_enum")
		}
	}
	known := r.Source != 0
	usage := []bool{r.InTokens != nil, r.OutTokens != nil, r.Units != nil}
	for _, present := range usage {
		if present != known {
			return errors.New("usage_presence")
		}
	}
	adjustment := r.Kind == 1
	switch {
	case adjustment != (r.Outcome == 0):
		return errors.New("kind_outcome_mismatch")
	case !adjustment && (r.AdjCredit != 0 || r.AdjDebit != 0 || r.RefSeq != nil):
		return errors.New("attempt_carries_adjustment")
	case adjustment && (known || r.FirstAttempt != 0):
		return errors.New("adjustment_carries_usage")
	case r.Charge != nil && !known:
		return errors.New("charge_without_usage")
	}
	receipt := r.EvidenceKind == 0
	if receipt != (r.Receipt != nil) || receipt != (r.ReceiptKey != nil) || receipt != (r.AcceptedAt != nil) {
		return errors.New("evidence_presence")
	}
	content := []bool{r.ContentManifest != nil, r.ContentPurpose != nil, r.ContentBlinding != nil}
	if content[0] != content[1] || content[1] != content[2] {
		return errors.New("content_presence")
	}
	if r.Deadline < r.FirstPersistedAt {
		return errors.New("invalid_retention")
	}
	return nil
}

// EvidenceLimbs returns the two 128-bit limbs of the integrity hash of the canonical record.
func EvidenceLimbs(raw []byte) (string, string) {
	sum := sha256.Sum256(append(append([]byte{}, evidenceDomain...), raw...))
	hi := new(big.Int).SetBytes(sum[:16])
	lo := new(big.Int).SetBytes(sum[16:])
	return hi.String(), lo.String()
}
