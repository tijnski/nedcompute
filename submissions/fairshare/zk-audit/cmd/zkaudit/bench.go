package main

import (
	"bytes"
	"math/big"
	"runtime"
	"sort"
	"sync"
	"syscall"
	"time"

	"github.com/consensys/gnark/backend/groth16"
	"github.com/consensys/gnark/backend/witness"
	"github.com/consensys/gnark/frontend"

	"github.com/tijnski/onegov3-inferentie-netwerk/submissions/fairshare/zk-audit/circuit"
)

// vectors emits cross-language agreement vectors for the native hash and commitments.
func vectors(curve string) (map[string]any, error) {
	field, err := circuit.FieldFor(curve)
	if err != nil {
		return nil, err
	}
	big1 := func(v int64) *big.Int { return big.NewInt(v) }
	last := new(big.Int).Sub(field.Modulus, big1(1))
	compress := [][]string{}
	for _, pair := range [][2]*big.Int{{big1(0), big1(0)}, {big1(1), big1(2)}, {last, big1(3)}, {big1(4), last}} {
		compress = append(compress, []string{
			pair[0].String(), pair[1].String(), field.Compress(pair[0], pair[1]).String(),
		})
	}
	tagged := []map[string]any{}
	for _, item := range []struct {
		tag   int
		items []*big.Int
	}{
		{circuit.TagRecord, nil},
		{circuit.TagSource, []*big.Int{big1(5)}},
		{circuit.TagAcc, []*big.Int{big1(1), big1(2), last}},
	} {
		tagged = append(tagged, map[string]any{
			"tag": item.tag, "items": decimals(item.items), "digest": field.Tagged(item.tag, item.items...).String(),
		})
	}
	const rows, tariff = 8, 8
	in := field.Synthetic(circuitID(curve, rows, tariff), 8, tariff, 20261209)
	in.GapCount = 2
	built, err := field.Build(in, rows, tariff)
	if err != nil {
		return nil, err
	}
	packed := [][]string{}
	for i := range in.Records {
		first, second, _ := circuit.Pack(&in.Records[i], in.Prev.NextSeq+in.GapCount+uint64(i))
		packed = append(packed, []string{first.String(), second.String()})
	}
	return map[string]any{
		"curve": curve, "modulus": field.Modulus.String(), "compress": compress, "tagged": tagged,
		"batch": map[string]any{
			"rows": rows, "tariff_rows": tariff, "input": in, "packed": packed,
			"leaves": decimals(built.Leaves), "public": decimals(built.Public[:]),
			"public_names": circuit.PublicNames, "count": built.Count, "new_next_seq": built.NewNextSeq,
			"new_batches": built.NewBatches, "new_totals": decimals(built.NewTotals[:]),
			"batch_totals": decimals(built.BatchTotals[:]), "total_names": circuit.TotalNames,
		},
		"source": versions(),
	}, nil
}

func percentile(sorted []float64, p float64) float64 {
	if len(sorted) == 0 {
		return 0
	}
	index := int(p*float64(len(sorted))+0.999999) - 1
	return sorted[max(0, min(len(sorted)-1, index))]
}

func summary(values []float64) map[string]any {
	sorted := append([]float64(nil), values...)
	sort.Float64s(sorted)
	return map[string]any{
		"samples": len(sorted), "p50": percentile(sorted, 0.5), "p95": percentile(sorted, 0.95),
		"min": sorted[0], "max": sorted[len(sorted)-1], "first": values[0],
	}
}

func cpuSeconds() float64 {
	var usage syscall.Rusage
	if syscall.Getrusage(syscall.RUSAGE_SELF, &usage) != nil {
		return 0
	}
	seconds := func(t syscall.Timeval) float64 { return float64(t.Sec) + float64(t.Usec)/1e6 }
	return seconds(usage.Utime) + seconds(usage.Stime)
}

// bench measures the implemented relation: compile, setup, solve, prove and verify.
// One development setup is shared by every active-row count, so partial and full
// batches of the same circuit are compared on identical keys.
func bench(curve string, rows, tariff, samples int, actives []int, parallel int) (map[string]any, error) {
	field, err := circuit.FieldFor(curve)
	if err != nil {
		return nil, err
	}
	if samples < 1 || parallel < 1 || len(actives) == 0 {
		return nil, fail("invalid_benchmark")
	}
	for _, active := range actives {
		if active < 0 || active > rows {
			return nil, fail("invalid_benchmark")
		}
	}
	id := circuitID(curve, rows, tariff)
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
	setupTime := time.Since(started)
	var pkBytes, vkBytes, csBytes bytes.Buffer
	_, _ = pk.WriteRawTo(&pkBytes)
	_, _ = vk.WriteTo(&vkBytes)
	_, _ = cs.WriteTo(&csBytes)
	pkSize, csSize := pkBytes.Len(), csBytes.Len()
	digest := sha(csBytes.Bytes())
	pkBytes.Reset()
	csBytes.Reset()
	runtime.GC()

	proofSize := 0
	batches := []map[string]any{}
	for _, active := range actives {
		var prepare, solve, proveMs, verifyMs []float64
		cpu := 0.0
		for i := 0; i < samples; i++ {
			in := field.Synthetic(id, active, tariff, int64(1000+i))
			t := time.Now()
			built, err := field.Build(in, rows, tariff)
			if err != nil {
				return nil, err
			}
			full, err := frontend.NewWitness(built.Assignment, field.Curve.ScalarField())
			if err != nil {
				return nil, fail("witness_failed")
			}
			prepare = append(prepare, ms(time.Since(t)))
			t = time.Now()
			if _, err = cs.Solve(full); err != nil {
				return nil, fail("witness_unsatisfied")
			}
			solve = append(solve, ms(time.Since(t)))
			before := cpuSeconds()
			t = time.Now()
			proof, err := groth16.Prove(cs, pk, full)
			if err != nil {
				return nil, fail("witness_unsatisfied")
			}
			proveMs = append(proveMs, ms(time.Since(t)))
			cpu += cpuSeconds() - before
			public, _ := full.Public()
			var encoded bytes.Buffer
			_, _ = proof.WriteTo(&encoded)
			proofSize = encoded.Len()
			decoded := groth16.NewProof(field.Curve)
			t = time.Now()
			if _, err = decoded.ReadFrom(bytes.NewReader(encoded.Bytes())); err != nil {
				return nil, fail("malformed_proof")
			}
			if err = groth16.Verify(decoded, vk, public); err != nil {
				return nil, fail("invalid_proof")
			}
			verifyMs = append(verifyMs, ms(time.Since(t)))
		}
		entry := map[string]any{
			"active_rows": active, "padded_capacity": rows,
			"witness_preparation_ms": summary(prepare), "solver_only_ms": summary(solve),
			"prove_ms": summary(proveMs), "verify_ms": summary(verifyMs),
			"cpu_seconds_per_proof": cpu / float64(samples),
		}
		if active > 0 {
			entry["cpu_seconds_per_1000_records"] = cpu / float64(samples) / float64(active) * 1000
		}
		batches = append(batches, entry)
	}

	full := actives[len(actives)-1]
	concurrent := map[string]any{"provers": parallel, "active_rows": full}
	if parallel > 1 {
		inputs := make([]witness.Witness, parallel)
		for i := range inputs {
			inputs[i], err = frontend.NewWitness(
				mustBuild(field, id, full, rows, tariff, int64(5000+i)), field.Curve.ScalarField(),
			)
			if err != nil {
				return nil, fail("witness_failed")
			}
		}
		var group sync.WaitGroup
		failures := make([]error, parallel)
		t := time.Now()
		for i := range inputs {
			group.Add(1)
			go func(index int) {
				defer group.Done()
				_, failures[index] = groth16.Prove(cs, pk, inputs[index])
			}(i)
		}
		group.Wait()
		elapsed := time.Since(t)
		for _, failure := range failures {
			if failure != nil {
				return nil, fail("witness_unsatisfied")
			}
		}
		concurrent["wall_ms"] = ms(elapsed)
		concurrent["proofs_per_second"] = float64(parallel) / elapsed.Seconds()
		concurrent["records_per_second"] = float64(parallel*full) / elapsed.Seconds()
	}

	return map[string]any{
		"circuit_id": id, "curve": curve, "scheme": "groth16", "rows": rows,
		"tariff_rows": tariff, "constraints": cs.GetNbConstraints(), "public_inputs": circuit.NumPublic,
		"cs_sha256": digest, "vk_sha256": sha(vkBytes.Bytes()),
		"sizes_bytes": map[string]int{
			"proof": proofSize, "proving_key_raw": pkSize, "verifying_key": vkBytes.Len(), "constraint_system": csSize,
		},
		"one_time_ms": map[string]float64{"compile": ms(compiled), "dev_setup": ms(setupTime)},
		"batches":     batches,
		"notes": []string{
			"prove_ms includes its own constraint solving; solver_only_ms is a separate extra solve of the same " +
				"witness and is not additive.",
			"verify_ms includes proof deserialization with subgroup checks.",
			"first is the first sample after setup in this process (cold caches); p50/p95 cover all samples.",
			"cpu_seconds are process user+system time during proving, summed over all cores.",
			"one_time_ms is a single-party development setup and is not part of steady-state latency.",
		},
		"concurrent":     concurrent,
		"peak_rss_bytes": peakRSS(),
		"environment": map[string]any{
			"goos": runtime.GOOS, "goarch": runtime.GOARCH, "cpus": runtime.NumCPU(),
			"gomaxprocs": runtime.GOMAXPROCS(0), "versions": versions(),
		},
	}, nil
}

func mustBuild(field *circuit.Field, id string, active, rows, tariff int, seed int64) *circuit.UsageBatch {
	built, err := field.Build(field.Synthetic(id, active, tariff, seed), rows, tariff)
	if err != nil {
		panic("synthetic batch must be valid")
	}
	return built.Assignment
}
