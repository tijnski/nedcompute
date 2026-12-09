package circuit

import (
	"math/big"
	"testing"

	"github.com/consensys/gnark/backend/groth16"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	"github.com/consensys/gnark/test"
)

const (
	testRows   = 8
	testTariff = 4
)

var curves = []string{"bn254", "bls12-381"}

func solved(t *testing.T, f *Field, a *UsageBatch) error {
	t.Helper()
	return test.IsSolved(New(testRows, testTariff), a, f.Curve.ScalarField())
}

func build(t *testing.T, f *Field, in *BatchIn) *Built {
	t.Helper()
	built, err := f.Build(in, testRows, testTariff)
	if err != nil {
		t.Fatalf("valid batch rejected natively: %v", err)
	}
	return built
}

func bigOf(v frontend.Variable) *big.Int {
	switch value := v.(type) {
	case *big.Int:
		return value
	case int:
		return big.NewInt(int64(value))
	case uint64:
		return new(big.Int).SetUint64(value)
	}
	panic("unexpected assignment type")
}

// rehash recomputes every public commitment from a mutated assignment, so a
// test isolates one arithmetic or semantic constraint instead of a hash mismatch.
func rehash(f *Field, a *UsageBatch, newTotals []*big.Int, batchTotals []*big.Int, count int) {
	domain := bigOf(a.Domain)
	first := bigOf(a.PrevNextSeq).Uint64()
	gap := bigOf(a.GapCount).Uint64()
	leaves := make([]*big.Int, len(a.Rows))
	for i := range a.Rows {
		r := &a.Rows[i]
		leaves[i] = big.NewInt(0)
		if bigOf(r.Active).Sign() == 0 {
			continue
		}
		outcome, source := 0, 0
		for j := range r.Outcome {
			if bigOf(r.Outcome[j]).Sign() != 0 {
				outcome = j
			}
		}
		for j := range r.Source {
			if bigOf(r.Source[j]).Sign() != 0 {
				source = j
			}
		}
		rest := big.NewInt(0)
		for _, part := range []struct {
			value  frontend.Variable
			offset int
		}{
			{r.IsAdj, offIsAdj}, {r.FirstAttempt, offFirst}, {r.HasReceipt, offReceipt},
			{r.Billable, offBillable}, {r.HasContent, offContent}, {outcome, offOutcome},
			{source, offSource}, {r.Class, offClass}, {r.Relation, offRelation}, {r.Tier, offTier},
			{r.Site, offSite}, {r.Model, offModel}, {r.InTokens, offInTokens},
			{r.OutTokens, offOutTokens}, {r.Units, offUnits},
		} {
			rest.Add(rest, shifted(bigOf(part.value), part.offset))
		}
		packed1 := rest.Add(rest, u(first+gap+uint64(i)))
		packed2 := new(big.Int).Set(bigOf(r.Charge))
		packed2.Add(packed2, shifted(bigOf(r.AdjCredit), offAdjCredit))
		packed2.Add(packed2, shifted(bigOf(r.AdjDebit), offAdjDebit))
		packed2.Add(packed2, shifted(bigOf(r.RefPlus1), offRefPlus1))
		leaves[i] = f.Tagged(TagRecord, domain, packed1, packed2,
			bigOf(r.EvidenceHi), bigOf(r.EvidenceLo), bigOf(r.ContentC), bigOf(r.Blinding))
	}
	a.SourceRoot = f.SourceRoot(domain, first, gap, count, leaves, bigOf(a.IntervalBlinding))
	a.NewAcc = f.Acc(domain, first+gap+uint64(count), bigOf(a.PrevBatches).Uint64()+1, newTotals, bigOf(a.NewBlinding))
	a.BatchCommitment = f.BatchCommitment(domain, first, gap, count, batchTotals, bigOf(a.BatchBlinding))
}

func clone(values [NumTotals]*big.Int) []*big.Int {
	out := make([]*big.Int, NumTotals)
	for i := range values {
		out[i] = new(big.Int).Set(values[i])
	}
	return out
}

func sample(f *Field, active int) *BatchIn {
	return f.Synthetic("test", active, testTariff, 42)
}

func TestValidBatchesSolve(t *testing.T) {
	for _, curve := range curves {
		f, _ := FieldFor(curve)
		for _, active := range []int{0, 1, 5, testRows} {
			in := sample(f, active)
			if err := solved(t, f, build(t, f, in).Assignment); err != nil {
				t.Fatalf("%s active=%d: %v", curve, active, err)
			}
		}
		// A declared gap advances the cursor without any record witness.
		in := sample(f, 3)
		in.GapCount = 9
		built := build(t, f, in)
		if built.Public[6].Int64() != 1 || built.NewNextSeq != 12 || built.NewTotals[TotGapRecords].Int64() != 9 {
			t.Fatalf("%s: gap not accounted: %v", curve, built.NewTotals[TotGapRecords])
		}
		if err := solved(t, f, built.Assignment); err != nil {
			t.Fatalf("%s gap: %v", curve, err)
		}
		// The next batch must continue from the hidden state the first one produced.
		next := sample(f, 2)
		next.Domain = in.Domain
		next.Prev = AccIn{NextSeq: built.NewNextSeq, Batches: built.NewBatches, Blinding: in.NewBlinding}
		for _, total := range built.NewTotals {
			next.Prev.Totals = append(next.Prev.Totals, total.String())
		}
		second := build(t, f, next)
		if second.Public[3].Cmp(built.Public[4]) != 0 {
			t.Fatalf("%s: accumulator chain broken", curve)
		}
		if err := solved(t, f, second.Assignment); err != nil {
			t.Fatalf("%s chained: %v", curve, err)
		}
	}
}

func TestSemanticsOfTotals(t *testing.T) {
	f, _ := FieldFor("bn254")
	built := build(t, f, sample(f, testRows))
	totals := built.BatchTotals
	// Rows 0,1,2,4 completed; 3 failed retry; 5 rejected; 6 unknown; 7 adjustment.
	want := map[int]int64{
		TotAttempts: 7, TotJobs: 6, TotReceipts: 4, TotCompleted: 4, TotFailed: 1, TotRejected: 1,
		TotUnknownOutcome: 1, TotBillable: 4, TotUnknownUsage: 3, TotAdjustments: 1, TotPartial: 0,
		TotCancelled: 0, TotPolicyExceptions: 0,
	}
	for index, value := range want {
		if totals[index].Int64() != value {
			t.Errorf("%s = %v, want %d", TotalNames[index], totals[index], value)
		}
	}
	if totals[TotCharge].Sign() == 0 || totals[TotAdjCredit].Sign() == 0 || totals[TotUnitsProvider].Sign() == 0 {
		t.Errorf("expected charges, a credit adjustment and provider-reported units: %v", totals)
	}
	// A failed retry consumes an attempt but is not a second logical job or a billable event.
	if totals[TotAttempts].Cmp(totals[TotJobs]) <= 0 || totals[TotBillable].Cmp(totals[TotCompleted]) != 0 {
		t.Errorf("job/attempt semantics broken: %v", totals)
	}
}

func TestCircuitRejectsInvalidWitnesses(t *testing.T) {
	type mutation func(a *UsageBatch, newTotals, batchTotals []*big.Int, count *int)
	bump := func(index int, delta int64) mutation {
		return func(_ *UsageBatch, newTotals, batchTotals []*big.Int, _ *int) {
			newTotals[index].Add(newTotals[index], big.NewInt(delta))
			batchTotals[index].Add(batchTotals[index], big.NewInt(delta))
		}
	}
	cases := map[string]mutation{
		"altered charge total":    bump(TotCharge, -1),
		"hidden extra attempt":    bump(TotAttempts, 1),
		"dropped unknown usage":   bump(TotUnknownUsage, -1),
		"inflated logical jobs":   bump(TotJobs, 1),
		"forgotten adjustment":    bump(TotAdjCredit, -1),
		"hidden policy exception": func(a *UsageBatch, _, _ []*big.Int, _ *int) { a.Rows[0].Class, a.Rows[0].Relation = 3, 1 },
		"active rows are not a prefix": func(a *UsageBatch, _, _ []*big.Int, _ *int) {
			a.Rows[1].Active = 0
		},
		"record omitted from the interval": func(a *UsageBatch, _, _ []*big.Int, count *int) {
			a.Rows[4].Active = 0
			*count = 4
		},
		"units rounded down": func(a *UsageBatch, _, _ []*big.Int, _ *int) {
			a.Rows[0].Units = bigOf(a.Rows[0].Units).Uint64() - 1
		},
		"units rounded up twice": func(a *UsageBatch, _, _ []*big.Int, _ *int) {
			a.Rows[0].Units = bigOf(a.Rows[0].Units).Uint64() + 1
		},
		"charge rounded down": func(a *UsageBatch, newTotals, batchTotals []*big.Int, _ *int) {
			a.Rows[0].Charge = bigOf(a.Rows[0].Charge).Uint64() - 1
			bump(TotCharge, -1)(a, newTotals, batchTotals, nil)
		},
		"charge on a failed attempt": func(a *UsageBatch, newTotals, batchTotals []*big.Int, _ *int) {
			a.Rows[3].Charge = 5
			bump(TotCharge, 5)(a, newTotals, batchTotals, nil)
		},
		"completed attempt not billed": func(a *UsageBatch, newTotals, batchTotals []*big.Int, _ *int) {
			charge := bigOf(a.Rows[0].Charge).Int64()
			a.Rows[0].Billable, a.Rows[0].Charge = 0, 0
			bump(TotCharge, -charge)(a, newTotals, batchTotals, nil)
			bump(TotBillable, -1)(a, newTotals, batchTotals, nil)
		},
		"unknown usage given a number": func(a *UsageBatch, _, _ []*big.Int, _ *int) { a.Rows[3].Units = 12 },
		"tariff entry of another site": func(a *UsageBatch, _, _ []*big.Int, _ *int) {
			index := 0
			for j := range a.Rows[0].TariffSel {
				if bigOf(a.Rows[0].TariffSel[j]).Sign() != 0 {
					index = j
				}
				a.Rows[0].TariffSel[j] = 0
			}
			a.Rows[0].TariffSel[(index+1)%testTariff] = 1
		},
		"two tariff entries blended": func(a *UsageBatch, _, _ []*big.Int, _ *int) {
			a.Rows[0].TariffSel[0], a.Rows[0].TariffSel[1] = 1, 1
		},
		"token counter outside its range": func(a *UsageBatch, _, _ []*big.Int, _ *int) {
			a.Rows[5].InTokens = new(big.Int).Lsh(big.NewInt(1), BitsTokens)
		},
		"negative charge as a field element": func(a *UsageBatch, _, _ []*big.Int, _ *int) {
			a.Rows[5].AdjDebit = -1
		},
		"adjustment counted as compute": func(a *UsageBatch, _, _ []*big.Int, _ *int) { a.Rows[7].FirstAttempt = 1 },
		"adjustment in both directions": func(a *UsageBatch, _, _ []*big.Int, _ *int) { a.Rows[7].AdjDebit = 3 },
		"attempt without an outcome": func(a *UsageBatch, _, _ []*big.Int, _ *int) {
			a.Rows[1].Outcome[OutcomeCompleted], a.Rows[1].Outcome[OutcomeNone] = 0, 1
		},
		"two outcomes at once":          func(a *UsageBatch, _, _ []*big.Int, _ *int) { a.Rows[1].Outcome[OutcomeFailed] = 1 },
		"tier code that does not exist": func(a *UsageBatch, _, _ []*big.Int, _ *int) { a.Rows[5].Tier = 3 },
		"content commitment without content": func(a *UsageBatch, _, _ []*big.Int, _ *int) {
			a.Rows[0].ContentC = 99
		},
		"gap hidden from the public flag": func(a *UsageBatch, newTotals, batchTotals []*big.Int, _ *int) {
			a.GapCount = 2
			bump(TotGapRecords, 2)(a, newTotals, batchTotals, nil)
		},
		"cursor does not continue the previous state": func(a *UsageBatch, _, _ []*big.Int, _ *int) {
			a.PrevNextSeq = 5
		},
		"convenient tariff table": func(a *UsageBatch, _, _ []*big.Int, _ *int) {
			a.Tariff[0] = new(big.Int).Sub(bigOf(a.Tariff[0]), new(big.Int).Lsh(big.NewInt(1), offTariffP))
		},
		"relaxed relation matrix": func(a *UsageBatch, _, _ []*big.Int, _ *int) { a.Relations = 0xFFFF },
		"wrong policy root":       func(a *UsageBatch, _, _ []*big.Int, _ *int) { a.PolicyRoot = 1 },
		"wrong domain":            func(a *UsageBatch, _, _ []*big.Int, _ *int) { a.Domain = 1 },
	}
	for _, curve := range curves {
		f, _ := FieldFor(curve)
		for name, mutate := range cases {
			built := build(t, f, sample(f, testRows))
			newTotals, batchTotals, count := clone(built.NewTotals), clone(built.BatchTotals), built.Count
			mutate(built.Assignment, newTotals, batchTotals, &count)
			if name != "wrong domain" && name != "cursor does not continue the previous state" {
				rehash(f, built.Assignment, newTotals, batchTotals, count)
			}
			if err := solved(t, f, built.Assignment); err == nil {
				t.Errorf("%s: %q was accepted", curve, name)
			}
		}
		// Padding rows of a partially filled batch cannot contribute anything.
		padding := map[string]mutation{
			"padding carries usage": func(a *UsageBatch, newTotals, batchTotals []*big.Int, _ *int) {
				a.Rows[5].Units, a.Rows[5].Charge, a.Rows[5].Billable = 40, 6, 1
				a.Rows[5].Outcome[OutcomeNone], a.Rows[5].Outcome[OutcomeCompleted] = 0, 1
				a.Rows[5].Source[SourceUnknown], a.Rows[5].Source[SourceMockEstimate] = 0, 1
				bump(TotCharge, 6)(a, newTotals, batchTotals, nil)
			},
			"padding carries a charge only": func(a *UsageBatch, newTotals, batchTotals []*big.Int, _ *int) {
				a.Rows[6].Charge = 6
				bump(TotCharge, 6)(a, newTotals, batchTotals, nil)
			},
			"padding carries a count": func(a *UsageBatch, newTotals, batchTotals []*big.Int, _ *int) {
				a.Rows[6].FirstAttempt = 1
				bump(TotJobs, 1)(a, newTotals, batchTotals, nil)
			},
			"padding carries an adjustment": func(a *UsageBatch, newTotals, batchTotals []*big.Int, _ *int) {
				a.Rows[7].AdjDebit = 4
				bump(TotAdjDebit, 4)(a, newTotals, batchTotals, nil)
			},
			"padding row made active without a record": func(a *UsageBatch, _, _ []*big.Int, _ *int) {
				a.Rows[5].Active = 1
			},
		}
		for name, mutate := range padding {
			built := build(t, f, sample(f, 5))
			newTotals, batchTotals, count := clone(built.NewTotals), clone(built.BatchTotals), built.Count
			mutate(built.Assignment, newTotals, batchTotals, &count)
			rehash(f, built.Assignment, newTotals, batchTotals, count)
			if err := solved(t, f, built.Assignment); err == nil {
				t.Errorf("%s: %q was accepted", curve, name)
			}
		}
		// The harness itself must leave an unmodified batch valid.
		built := build(t, f, sample(f, testRows))
		rehash(f, built.Assignment, clone(built.NewTotals), clone(built.BatchTotals), built.Count)
		if err := solved(t, f, built.Assignment); err != nil {
			t.Fatalf("%s: rehash harness broke a valid batch: %v", curve, err)
		}
	}
}

func TestNativeBuilderRejectsBeforeProving(t *testing.T) {
	f, _ := FieldFor("bn254")
	cases := map[string]func(in *BatchIn){
		"record_0_units_do_not_follow_tariff":    func(in *BatchIn) { in.Records[0].Units++ },
		"record_0_charge_does_not_follow_tariff": func(in *BatchIn) { in.Records[0].Charge++ },
		"record_3_unknown_usage_has_value":       func(in *BatchIn) { in.Records[3].Units = 1 },
		"record_0_tariff_entry_missing":          func(in *BatchIn) { in.Records[0].Site = 200 },
		"record_0_record_field_out_of_range":     func(in *BatchIn) { in.Records[0].InTokens = 1 << 32 },
		"record_7_invalid_adjustment":            func(in *BatchIn) { in.Records[7].AdjDebit = 1 },
		"record_0_invalid_field_element":         func(in *BatchIn) { in.Records[0].Blinding = f.Modulus.String() },
		"duplicate_tariff_key":                   func(in *BatchIn) { in.Policy.Rows[1] = in.Policy.Rows[0] },
		"invalid_totals_length":                  func(in *BatchIn) { in.Prev.Totals = in.Prev.Totals[1:] },
		"batch_exceeds_capacity":                 func(in *BatchIn) { in.Records = append(in.Records, in.Records...) },
		"invalid_field_element":                  func(in *BatchIn) { in.Domain = "01" },
	}
	for want, mutate := range cases {
		in := sample(f, testRows)
		mutate(in)
		if _, err := f.Build(in, testRows, testTariff); err == nil || err.Error() != want {
			t.Errorf("want %q, got %v", want, err)
		}
	}
}

func TestGroth16RoundTripAndPublicBinding(t *testing.T) {
	for _, curve := range curves {
		f, _ := FieldFor(curve)
		cs, err := frontend.Compile(f.Curve.ScalarField(), r1cs.NewBuilder, New(testRows, testTariff))
		if err != nil {
			t.Fatal(err)
		}
		if cs.GetNbPublicVariables() != NumPublic+1 { // gnark counts the constant one wire
			t.Fatalf("%s: %d public variables", curve, cs.GetNbPublicVariables())
		}
		pk, vk, err := groth16.Setup(cs)
		if err != nil {
			t.Fatal(err)
		}
		built := build(t, f, sample(f, 5))
		full, err := frontend.NewWitness(built.Assignment, f.Curve.ScalarField())
		if err != nil {
			t.Fatal(err)
		}
		proof, err := groth16.Prove(cs, pk, full)
		if err != nil {
			t.Fatal(err)
		}
		public, _ := full.Public()
		if err = groth16.Verify(proof, vk, public); err != nil {
			t.Fatalf("%s: valid proof rejected: %v", curve, err)
		}
		// Every public input is bound: changing any one of them invalidates the proof.
		for index := 0; index < NumPublic; index++ {
			tampered := *built.Assignment
			fields := []*frontend.Variable{
				&tampered.Domain, &tampered.PolicyRoot, &tampered.SourceRoot, &tampered.PrevAcc,
				&tampered.NewAcc, &tampered.BatchCommitment, &tampered.GapFlag,
			}
			*fields[index] = new(big.Int).Add(built.Public[index], big.NewInt(1))
			other, err := frontend.NewWitness(&tampered, f.Curve.ScalarField(), frontend.PublicOnly())
			if err != nil {
				t.Fatal(err)
			}
			if groth16.Verify(proof, vk, other) == nil {
				t.Errorf("%s: proof accepted with altered %s", curve, PublicNames[index])
			}
		}
	}
}
