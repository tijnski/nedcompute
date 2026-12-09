// Command zkaudit is the pinned Groth16 prover and verifier for UsageBatchV1.
//
// Witness data is read from standard input only. It never appears in command
// arguments, diagnostics or files written by this tool. Errors are stable codes.
package main

import (
	"bufio"
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"math/big"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"runtime/debug"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"

	"github.com/consensys/gnark-crypto/ecc"
	posbls "github.com/consensys/gnark-crypto/ecc/bls12-381/fr/poseidon2"
	posbn "github.com/consensys/gnark-crypto/ecc/bn254/fr/poseidon2"
	"github.com/consensys/gnark/backend/groth16"
	"github.com/consensys/gnark/backend/witness"
	"github.com/consensys/gnark/constraint"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	"github.com/consensys/gnark/logger"
	"github.com/rs/zerolog"

	"github.com/tijnski/onegov3-inferentie-netwerk/submissions/fairshare/zk-audit/circuit"
	"github.com/tijnski/onegov3-inferentie-netwerk/submissions/fairshare/zk-audit/record"
)

const (
	maxRequest = 32 << 20
	maxVK      = 64 << 10
	maxProof   = 4 << 10
	devSetup   = "DEVELOPMENT-ONLY single-party local setup. The setup randomness was generated in this " +
		"process and not retained by the tool. This is not a ceremony and gives no soundness against " +
		"the party that ran it."
)

// proofLayout is the serialized Groth16 proof of this relation: two G1 points and one G2
// point, a four-byte commitment count that must be zero, and the commitment proof point.
var proofLayout = map[string]struct{ size, count int }{
	"bn254":     {164, 128},
	"bls12-381": {244, 192},
}

var setupLabel = regexp.MustCompile(`\A[a-z0-9-]{1,32}\z`)

type manifest struct {
	CircuitID     string            `json:"circuit_id"`
	Profile       string            `json:"profile"`
	Curve         string            `json:"curve"`
	Scheme        string            `json:"scheme"`
	Rows          int               `json:"rows"`
	TariffRows    int               `json:"tariff_rows"`
	PublicInputs  []string          `json:"public_inputs"`
	Totals        []string          `json:"totals"`
	Constraints   int               `json:"constraints"`
	CSSha256      string            `json:"cs_sha256"`
	VKSha256      string            `json:"vk_sha256"`
	PKSha256      string            `json:"pk_sha256"`
	VK            string            `json:"vk"`
	Sizes         map[string]int64  `json:"sizes_bytes"`
	Setup         string            `json:"setup"`
	SetupSeconds  float64           `json:"setup_seconds"`
	CompileSecond float64           `json:"compile_seconds"`
	Versions      map[string]string `json:"versions"`
}

type loaded struct {
	manifest manifest
	field    *circuit.Field
	cs       constraint.ConstraintSystem
	pk       groth16.ProvingKey
	vk       groth16.VerifyingKey
}

func fail(code string) error { return errors.New(code) }

func circuitID(curve string, rows, tariff int) string {
	return fmt.Sprintf("%s.%s.groth16.n%d.t%d", circuit.Version, curve, rows, tariff)
}

func versions() map[string]string {
	out := map[string]string{"go": runtime.Version()}
	if info, ok := debug.ReadBuildInfo(); ok {
		for _, dep := range info.Deps {
			if dep.Path == "github.com/consensys/gnark" || dep.Path == "github.com/consensys/gnark-crypto" {
				out[dep.Path] = dep.Version
			}
		}
	}
	return out
}

func sha(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

func writePrivate(path string, data []byte) error {
	file, err := os.OpenFile(path, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o600)
	if err != nil {
		return err
	}
	if _, err = file.Write(data); err == nil {
		err = file.Sync()
	}
	if closeErr := file.Close(); err == nil {
		err = closeErr
	}
	return err
}

func compile(field *circuit.Field, rows, tariff int) (constraint.ConstraintSystem, error) {
	return frontend.Compile(field.Curve.ScalarField(), r1cs.NewBuilder, circuit.New(rows, tariff))
}

func setup(curve string, rows, tariff int, out, label string) (*manifest, error) {
	field, err := circuit.FieldFor(curve)
	if err != nil {
		return nil, err
	}
	if rows < 1 || rows > 4096 || tariff < 1 || tariff > 256 {
		return nil, fail("invalid_capacity")
	}
	started := time.Now()
	cs, err := compile(field, rows, tariff)
	if err != nil {
		return nil, fail("compile_failed")
	}
	compiled := time.Since(started)
	started = time.Now()
	pk, vk, err := groth16.Setup(cs)
	if err != nil {
		return nil, fail("setup_failed")
	}
	elapsed := time.Since(started)
	var csBytes, pkBytes, vkBytes bytes.Buffer
	if _, err = cs.WriteTo(&csBytes); err != nil {
		return nil, fail("serialize_failed")
	}
	if _, err = pk.WriteRawTo(&pkBytes); err != nil {
		return nil, fail("serialize_failed")
	}
	if _, err = vk.WriteTo(&vkBytes); err != nil {
		return nil, fail("serialize_failed")
	}
	id := circuitID(curve, rows, tariff)
	if label != "" {
		// A new setup for the same circuit shape gets its own governed identifier.
		if !setupLabel.MatchString(label) {
			return nil, fail("invalid_setup_label")
		}
		id += "+" + label
	}
	dir := filepath.Join(out, id)
	if err = os.MkdirAll(dir, 0o700); err != nil {
		return nil, fail("artifact_directory_unavailable")
	}
	m := &manifest{
		CircuitID: id, Profile: circuit.Version, Curve: curve, Scheme: "groth16", Rows: rows, TariffRows: tariff,
		PublicInputs: circuit.PublicNames, Totals: circuit.TotalNames[:], Constraints: cs.GetNbConstraints(),
		CSSha256: sha(csBytes.Bytes()), VKSha256: sha(vkBytes.Bytes()), PKSha256: sha(pkBytes.Bytes()),
		VK: base64.StdEncoding.EncodeToString(vkBytes.Bytes()),
		Sizes: map[string]int64{
			"constraint_system": int64(csBytes.Len()), "proving_key": int64(pkBytes.Len()),
			"verifying_key": int64(vkBytes.Len()),
		},
		Setup: devSetup, SetupSeconds: elapsed.Seconds(), CompileSecond: compiled.Seconds(), Versions: versions(),
	}
	encoded, _ := json.MarshalIndent(m, "", "  ")
	for name, data := range map[string][]byte{
		"cs.bin": csBytes.Bytes(), "pk.bin": pkBytes.Bytes(), "vk.bin": vkBytes.Bytes(),
		"manifest.json": append(encoded, '\n'),
	} {
		path := filepath.Join(dir, name)
		_ = os.Remove(path)
		if err = writePrivate(path, data); err != nil {
			return nil, fail("artifact_write_failed")
		}
	}
	return m, nil
}

// load reads governed artifacts and binds every file to the manifest digests.
func load(dir, id string) (*loaded, error) {
	base := filepath.Join(dir, id)
	raw, err := os.ReadFile(filepath.Join(base, "manifest.json"))
	if err != nil {
		return nil, fail("unknown_circuit")
	}
	var m manifest
	if err = json.Unmarshal(raw, &m); err != nil || m.CircuitID != id {
		return nil, fail("invalid_manifest")
	}
	field, err := circuit.FieldFor(m.Curve)
	if err != nil {
		return nil, err
	}
	read := func(name, digest string) ([]byte, error) {
		data, err := os.ReadFile(filepath.Join(base, name))
		if err != nil || sha(data) != digest {
			return nil, fail("artifact_digest_mismatch")
		}
		return data, nil
	}
	csBytes, err := read("cs.bin", m.CSSha256)
	if err != nil {
		return nil, err
	}
	pkBytes, err := read("pk.bin", m.PKSha256)
	if err != nil {
		return nil, err
	}
	vkBytes, err := read("vk.bin", m.VKSha256)
	if err != nil {
		return nil, err
	}
	out := &loaded{manifest: m, field: field}
	out.cs = groth16.NewCS(field.Curve)
	if _, err = out.cs.ReadFrom(bytes.NewReader(csBytes)); err != nil {
		return nil, fail("invalid_constraint_system")
	}
	out.pk = groth16.NewProvingKey(field.Curve)
	// The proving key is this operator's own artifact and was just matched to its digest.
	if _, err = out.pk.UnsafeReadFrom(bytes.NewReader(pkBytes)); err != nil {
		return nil, fail("invalid_proving_key")
	}
	if out.vk, err = readVK(field.Curve, vkBytes); err != nil {
		return nil, err
	}
	return out, nil
}

func readVK(curve ecc.ID, data []byte) (groth16.VerifyingKey, error) {
	if len(data) == 0 || len(data) > maxVK {
		return nil, fail("invalid_verification_key")
	}
	vk := groth16.NewVerifyingKey(curve)
	n, err := vk.ReadFrom(bytes.NewReader(data))
	if err != nil || n != int64(len(data)) || vk.NbPublicWitness() != circuit.NumPublic {
		return nil, fail("invalid_verification_key")
	}
	return vk, nil
}

func publicWitness(field *circuit.Field, values []*big.Int) (witness.Witness, error) {
	w, err := witness.New(field.Curve.ScalarField())
	if err != nil {
		return nil, fail("witness_failed")
	}
	feed := make(chan any, len(values))
	for _, value := range values {
		feed <- value
	}
	close(feed)
	if err = w.Fill(len(values), 0, feed); err != nil {
		return nil, fail("witness_failed")
	}
	return w, nil
}

type verifyRequest struct {
	Curve  string   `json:"curve"`
	VK     string   `json:"vk"`
	Proof  string   `json:"proof"`
	Public []string `json:"public"`
}

var vkCache sync.Map

// verify checks one proof against an explicit key and exactly NumPublic canonical inputs.
func verify(req *verifyRequest) error {
	field, err := circuit.FieldFor(req.Curve)
	if err != nil {
		return err
	}
	if len(req.Public) != circuit.NumPublic {
		return fail("invalid_public_input_length")
	}
	values := make([]*big.Int, len(req.Public))
	for i, text := range req.Public {
		if values[i], err = field.Element(text); err != nil {
			return fail("invalid_public_input")
		}
	}
	vkBytes, err := base64.StdEncoding.Strict().DecodeString(req.VK)
	if err != nil {
		return fail("invalid_verification_key")
	}
	key := req.Curve + ":" + sha(vkBytes)
	var vk groth16.VerifyingKey
	if cached, ok := vkCache.Load(key); ok {
		vk = cached.(groth16.VerifyingKey)
	} else {
		if vk, err = readVK(field.Curve, vkBytes); err != nil {
			return err
		}
		vkCache.Store(key, vk)
	}
	proofBytes, err := base64.StdEncoding.Strict().DecodeString(req.Proof)
	if err != nil || len(proofBytes) == 0 || len(proofBytes) > maxProof {
		return fail("malformed_proof")
	}
	// This relation uses no Groth16 commitment extension, so a proof has one exact length
	// and declares zero commitments. Checking that first means the decoder never allocates
	// on a length chosen by the sender.
	layout, known := proofLayout[req.Curve]
	if !known || len(proofBytes) != layout.size ||
		!bytes.Equal(proofBytes[layout.count:layout.count+4], []byte{0, 0, 0, 0}) {
		return fail("malformed_proof")
	}
	proof := groth16.NewProof(field.Curve)
	n, err := proof.ReadFrom(bytes.NewReader(proofBytes))
	if err != nil || n != int64(len(proofBytes)) {
		return fail("malformed_proof")
	}
	public, err := publicWitness(field, values)
	if err != nil {
		return err
	}
	if err = groth16.Verify(proof, vk, public); err != nil {
		return fail("invalid_proof")
	}
	return nil
}

type proveResponse struct {
	Proof       string             `json:"proof"`
	Public      []string           `json:"public"`
	Count       int                `json:"count"`
	NewNextSeq  uint64             `json:"new_next_seq"`
	NewBatches  uint64             `json:"new_batches"`
	NewTotals   []string           `json:"new_totals"`
	BatchTotals []string           `json:"batch_totals"`
	Timings     map[string]float64 `json:"timings_ms"`
}

func decimals(values []*big.Int) []string {
	out := make([]string, len(values))
	for i, value := range values {
		out[i] = value.String()
	}
	return out
}

func prove(l *loaded, in *circuit.BatchIn) (*proveResponse, error) {
	if in.Circuit != l.manifest.CircuitID {
		return nil, fail("wrong_circuit")
	}
	started := time.Now()
	built, err := l.field.Build(in, l.manifest.Rows, l.manifest.TariffRows)
	if err != nil {
		return nil, err
	}
	full, err := frontend.NewWitness(built.Assignment, l.field.Curve.ScalarField())
	if err != nil {
		return nil, fail("witness_failed")
	}
	prepared := time.Since(started)
	started = time.Now()
	proof, err := groth16.Prove(l.cs, l.pk, full)
	if err != nil {
		return nil, fail("witness_unsatisfied")
	}
	proved := time.Since(started)
	started = time.Now()
	public, err := full.Public()
	if err != nil {
		return nil, fail("witness_failed")
	}
	if err = groth16.Verify(proof, l.vk, public); err != nil {
		return nil, fail("self_verification_failed")
	}
	verified := time.Since(started)
	var encoded bytes.Buffer
	if _, err = proof.WriteTo(&encoded); err != nil {
		return nil, fail("serialize_failed")
	}
	return &proveResponse{
		Proof:  base64.StdEncoding.EncodeToString(encoded.Bytes()),
		Public: decimals(built.Public[:]), Count: built.Count,
		NewNextSeq: built.NewNextSeq, NewBatches: built.NewBatches,
		NewTotals: decimals(built.NewTotals[:]), BatchTotals: decimals(built.BatchTotals[:]),
		Timings: map[string]float64{
			"witness_preparation": ms(prepared), "solve_and_prove": ms(proved), "self_verify": ms(verified),
		},
	}, nil
}

func ms(d time.Duration) float64 { return float64(d.Microseconds()) / 1000 }

func strictJSON(data []byte, target any) error {
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(target); err != nil {
		return fail("invalid_request")
	}
	if decoder.More() {
		return fail("invalid_request")
	}
	return nil
}

func readAll(r io.Reader) ([]byte, error) {
	data, err := io.ReadAll(io.LimitReader(r, maxRequest+1))
	if err != nil || len(data) > maxRequest {
		return nil, fail("request_too_large")
	}
	return data, nil
}

func emit(value any) {
	encoded, _ := json.Marshal(value)
	os.Stdout.Write(append(encoded, '\n'))
}

func result(extra map[string]any, err error) map[string]any {
	if err != nil {
		return map[string]any{"ok": false, "error": err.Error()}
	}
	out := map[string]any{"ok": true}
	for key, value := range extra {
		out[key] = value
	}
	return out
}

// serve answers newline-delimited JSON requests until standard input closes.
func serve(dir string) {
	circuits := map[string]*loaded{}
	reader := bufio.NewReaderSize(os.Stdin, 1<<20)
	for {
		line, err := reader.ReadBytes('\n')
		if len(line) > maxRequest {
			emit(result(nil, fail("request_too_large")))
			return
		}
		if len(bytes.TrimSpace(line)) > 0 {
			var envelope struct {
				ID      int64           `json:"id"`
				Op      string          `json:"op"`
				Circuit string          `json:"circuit"`
				Body    json.RawMessage `json:"body"`
			}
			var out map[string]any
			if strictJSON(line, &envelope) != nil {
				out = result(nil, fail("invalid_request"))
			} else {
				out = handle(dir, circuits, envelope.Op, envelope.Circuit, envelope.Body)
			}
			out["id"] = envelope.ID
			emit(out)
		}
		if err != nil {
			return
		}
	}
}

func handle(dir string, circuits map[string]*loaded, op, id string, body json.RawMessage) map[string]any {
	switch op {
	case "ping":
		return result(map[string]any{"versions": versions(), "peak_rss_bytes": peakRSS()}, nil)
	case "verify":
		var req verifyRequest
		if err := strictJSON(body, &req); err != nil {
			return result(nil, err)
		}
		started := time.Now()
		err := verify(&req)
		return result(map[string]any{"verify_ms": ms(time.Since(started))}, err)
	case "record":
		out, err := decodeRecord(body)
		return result(out, err)
	case "load", "prove":
		if dir == "" {
			return result(nil, fail("prover_not_configured"))
		}
		l, ok := circuits[id]
		if !ok {
			started := time.Now()
			var err error
			if l, err = load(dir, id); err != nil {
				return result(nil, err)
			}
			circuits[id] = l
			if op == "load" {
				return result(map[string]any{"load_ms": ms(time.Since(started)), "manifest": l.manifest}, nil)
			}
		}
		if op == "load" {
			return result(map[string]any{"load_ms": 0.0, "manifest": l.manifest}, nil)
		}
		var in circuit.BatchIn
		if err := strictJSON(body, &in); err != nil {
			return result(nil, err)
		}
		response, err := prove(l, &in)
		if err != nil {
			return result(nil, err)
		}
		return result(map[string]any{"result": response, "peak_rss_bytes": peakRSS()}, nil)
	}
	return result(nil, fail("unsupported_operation"))
}

// decodeRecord parses one canonical private audit record. It is the second
// implementation of the serialization; the prover itself never needs it.
func decodeRecord(body []byte) (map[string]any, error) {
	var req struct {
		Hex string `json:"hex"`
	}
	if err := strictJSON(body, &req); err != nil {
		return nil, err
	}
	raw, err := hex.DecodeString(req.Hex)
	if err != nil {
		return nil, fail("invalid_request")
	}
	decoded, err := record.Decode(raw)
	if err != nil {
		return nil, err
	}
	hi, lo := record.EvidenceLimbs(raw)
	return map[string]any{"record": decoded, "evidence_hi": hi, "evidence_lo": lo}, nil
}

func peakRSS() int64 {
	var usage syscall.Rusage
	if syscall.Getrusage(syscall.RUSAGE_SELF, &usage) != nil {
		return 0
	}
	if runtime.GOOS == "darwin" {
		return int64(usage.Maxrss)
	}
	return int64(usage.Maxrss) * 1024
}

// params exports the exact Poseidon2 instance so other languages can reproduce it.
func params(curve string) (map[string]any, error) {
	field, err := circuit.FieldFor(curve)
	if err != nil {
		return nil, err
	}
	var keys [][]string
	var width, full, partial, degree int
	switch curve {
	case "bn254":
		p := posbn.GetDefaultParameters()
		width, full, partial, degree = p.Width, p.NbFullRounds, p.NbPartialRounds, posbn.DegreeSBox()
		for _, round := range p.RoundKeys {
			row := make([]string, len(round))
			for i := range round {
				row[i] = round[i].String()
			}
			keys = append(keys, row)
		}
	default:
		p := posbls.GetDefaultParameters()
		width, full, partial, degree = p.Width, p.NbFullRounds, p.NbPartialRounds, posbls.DegreeSBox()
		for _, round := range p.RoundKeys {
			row := make([]string, len(round))
			for i := range round {
				row[i] = round[i].String()
			}
			keys = append(keys, row)
		}
	}
	return map[string]any{
		"construction": "Poseidon2 width-2 permutation; compress(l, r) = r + P(l, r)[1]; " +
			"TH(tag; x_1..x_n) = Merkle-Damgard(iv=0; tag, n, x_1..x_n)",
		"curve": curve, "modulus": field.Modulus.String(), "width": width, "full_rounds": full,
		"partial_rounds": partial, "sbox_degree": degree, "round_keys": keys,
		"external_matrix": [][]int{{2, 1}, {1, 2}}, "internal_matrix": [][]int{{2, 1}, {1, 3}},
		"source": versions(),
	}, nil
}

func usage() {
	fmt.Fprintln(os.Stderr, "usage: zkaudit <params|vectors|setup|prove|verify|record|serve|bench> [flags]")
	os.Exit(2)
}

func main() {
	zerolog.SetGlobalLevel(zerolog.Disabled)
	logger.Disable()
	if len(os.Args) < 2 {
		usage()
	}
	flags := flag.NewFlagSet(os.Args[1], flag.ExitOnError)
	curve := flags.String("curve", "bn254", "bn254 or bls12-381")
	rows := flags.Int("rows", 64, "batch capacity")
	tariff := flags.Int("tariff", 32, "tariff table capacity")
	dir := flags.String("dir", "", "artifact directory")
	id := flags.String("circuit", "", "circuit identifier")
	samples := flags.Int("samples", 5, "benchmark samples")
	active := flags.String("active", "", "comma-separated active row counts for the benchmark (default: full)")
	parallel := flags.Int("parallel", 1, "concurrent provers in the benchmark")
	label := flags.String("label", "", "setup label appended to the circuit identifier")
	_ = flags.Parse(os.Args[2:])

	switch os.Args[1] {
	case "params":
		out, err := params(*curve)
		exit(out, err)
	case "vectors":
		out, err := vectors(*curve)
		exit(out, err)
	case "setup":
		if *dir == "" {
			exit(nil, fail("artifact_directory_required"))
		}
		m, err := setup(*curve, *rows, *tariff, *dir, *label)
		exit(m, err)
	case "prove":
		data, err := readAll(os.Stdin)
		if err != nil {
			exit(nil, err)
		}
		var in circuit.BatchIn
		if err = strictJSON(data, &in); err != nil {
			exit(nil, err)
		}
		if *id == "" {
			*id = in.Circuit
		}
		l, err := load(*dir, *id)
		if err != nil {
			exit(nil, err)
		}
		response, err := prove(l, &in)
		exit(response, err)
	case "verify":
		data, err := readAll(os.Stdin)
		if err != nil {
			exit(nil, err)
		}
		var req verifyRequest
		if err = strictJSON(data, &req); err != nil {
			exit(nil, err)
		}
		exit(map[string]any{"ok": true}, verify(&req))
	case "record":
		data, err := readAll(os.Stdin)
		if err != nil {
			exit(nil, err)
		}
		out, err := decodeRecord(data)
		exit(out, err)
	case "serve":
		serve(*dir)
	case "bench":
		actives := []int{*rows}
		if *active != "" {
			actives = nil
			for _, part := range strings.Split(*active, ",") {
				value, err := strconv.Atoi(part)
				if err != nil {
					exit(nil, fail("invalid_benchmark"))
				}
				actives = append(actives, value)
			}
		}
		out, err := bench(*curve, *rows, *tariff, *samples, actives, *parallel)
		exit(out, err)
	default:
		usage()
	}
}

func exit(value any, err error) {
	if err != nil {
		emit(map[string]any{"ok": false, "error": err.Error()})
		os.Exit(1)
	}
	encoded, _ := json.MarshalIndent(value, "", "  ")
	os.Stdout.Write(append(encoded, '\n'))
}
