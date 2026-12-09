package circuit

import (
	"math/big"

	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/std/permutation/poseidon2"
)

// Row is one position of the bounded batch. Inactive rows are forced to the
// all-zero record, so padding cannot carry usage, charges or counts.
type Row struct {
	Active       frontend.Variable
	IsAdj        frontend.Variable
	FirstAttempt frontend.Variable
	HasReceipt   frontend.Variable
	Billable     frontend.Variable
	HasContent   frontend.Variable
	Outcome      [NumOutcomes]frontend.Variable // one-hot
	Source       [NumSources]frontend.Variable  // one-hot
	Class        frontend.Variable
	Relation     frontend.Variable
	Tier         frontend.Variable
	Site         frontend.Variable
	Model        frontend.Variable
	InTokens     frontend.Variable
	OutTokens    frontend.Variable
	Units        frontend.Variable
	Charge       frontend.Variable
	AdjCredit    frontend.Variable
	AdjDebit     frontend.Variable
	RefPlus1     frontend.Variable
	RemUnits     frontend.Variable
	RemCharge    frontend.Variable
	TariffSel    []frontend.Variable // one-hot over the tariff table
	EvidenceHi   frontend.Variable
	EvidenceLo   frontend.Variable
	ContentC     frontend.Variable
	Blinding     frontend.Variable
}

// UsageBatch is the UsageBatchV1 relation.
//
// Public statement: under the governed policy/tariff commitment PolicyRoot and
// the domain Domain, the hidden ordered records committed by SourceRoot start
// exactly at the cursor committed in PrevAcc, follow the accounting rules, and
// advance the hidden running totals from PrevAcc to NewAcc exactly once.
// BatchCommitment hides this batch's own totals. GapFlag is one when the
// interval declares registered events that could not be proven.
type UsageBatch struct {
	Domain          frontend.Variable `gnark:",public"`
	PolicyRoot      frontend.Variable `gnark:",public"`
	SourceRoot      frontend.Variable `gnark:",public"`
	PrevAcc         frontend.Variable `gnark:",public"`
	NewAcc          frontend.Variable `gnark:",public"`
	BatchCommitment frontend.Variable `gnark:",public"`
	GapFlag         frontend.Variable `gnark:",public"`

	PolicyVersion frontend.Variable
	Relations     frontend.Variable
	Tariff        []frontend.Variable

	PrevNextSeq  frontend.Variable
	PrevBatches  frontend.Variable
	PrevTotals   [NumTotals]frontend.Variable
	PrevBlinding frontend.Variable

	GapCount         frontend.Variable
	IntervalBlinding frontend.Variable
	NewBlinding      frontend.Variable
	BatchBlinding    frontend.Variable

	Rows []Row
}

// New allocates an empty circuit for rows records and a tariff table of tariff entries.
func New(rows, tariff int) *UsageBatch {
	c := &UsageBatch{Tariff: make([]frontend.Variable, tariff), Rows: make([]Row, rows)}
	for i := range c.Rows {
		c.Rows[i].TariffSel = make([]frontend.Variable, tariff)
	}
	return c
}

type hasher struct {
	api  frontend.API
	perm *poseidon2.Permutation
}

// tagged computes TH(tag; items) = MD(0; tag, len(items), items...).
func (h hasher) tagged(tag int, items ...frontend.Variable) frontend.Variable {
	var state frontend.Variable = 0
	state = h.perm.Compress(state, tag)
	state = h.perm.Compress(state, len(items))
	for _, item := range items {
		state = h.perm.Compress(state, item)
	}
	return state
}

func pow2(n int) *big.Int { return new(big.Int).Lsh(big.NewInt(1), uint(n)) }

// ranged constrains 0 <= v < 2^bits. The widths used here are far below the
// field size, so the binary decomposition is unique.
func ranged(api frontend.API, v frontend.Variable, bits int) {
	api.ToBinary(v, bits)
}

// below constrains 0 <= v <= limit for a small constant limit.
func below(api frontend.API, v frontend.Variable, limit int64, bits int) {
	ranged(api, v, bits)
	ranged(api, api.Sub(limit, v), bits)
}

func oneHot(api frontend.API, flags []frontend.Variable) frontend.Variable {
	var sum, value frontend.Variable = 0, 0
	for index, flag := range flags {
		api.AssertIsBoolean(flag)
		sum = api.Add(sum, flag)
		value = api.Add(value, api.Mul(flag, index))
	}
	api.AssertIsEqual(sum, 1)
	return value
}

// quad expands a two-bit value into its four indicator variables.
func quad(api frontend.API, v frontend.Variable) [4]frontend.Variable {
	b := api.ToBinary(v, 2)
	both := api.Mul(b[0], b[1])
	return [4]frontend.Variable{
		api.Add(api.Sub(1, b[0], b[1]), both),
		api.Sub(b[0], both),
		api.Sub(b[1], both),
		both,
	}
}

// Define implements frontend.Circuit.
func (c *UsageBatch) Define(api frontend.API) error {
	perm, err := poseidon2.NewPoseidon2(api)
	if err != nil {
		return err
	}
	h := hasher{api, perm}

	// Authenticated policy: the prover cannot pick a convenient tariff or relation matrix.
	policyItems := append([]frontend.Variable{c.PolicyVersion, c.Relations}, c.Tariff...)
	api.AssertIsEqual(c.PolicyRoot, h.tagged(TagPolicy, policyItems...))
	relBits := api.ToBinary(c.Relations, 16)

	// Previous hidden state.
	ranged(api, c.GapCount, BitsGap)
	prevItems := []frontend.Variable{c.Domain, c.PrevNextSeq, c.PrevBatches}
	prevItems = append(prevItems, c.PrevTotals[:]...)
	prevItems = append(prevItems, c.PrevBlinding)
	api.AssertIsEqual(c.PrevAcc, h.tagged(TagAcc, prevItems...))

	firstSeq := api.Add(c.PrevNextSeq, c.GapCount)
	var batch [NumTotals]frontend.Variable
	for i := range batch {
		batch[i] = 0
	}
	batch[TotGapRecords] = c.GapCount
	var count frontend.Variable = 0
	leaves := make([]frontend.Variable, len(c.Rows))

	for i := range c.Rows {
		r := &c.Rows[i]
		for _, flag := range []frontend.Variable{
			r.Active, r.IsAdj, r.FirstAttempt, r.HasReceipt, r.Billable, r.HasContent,
		} {
			api.AssertIsBoolean(flag)
		}
		// Active rows form a prefix, so the batch is the canonical ordered interval.
		if i > 0 {
			api.AssertIsEqual(api.Mul(r.Active, api.Sub(1, c.Rows[i-1].Active)), 0)
		}
		count = api.Add(count, r.Active)

		outcome := oneHot(api, r.Outcome[:])
		source := oneHot(api, r.Source[:])
		class := quad(api, r.Class)
		relation := quad(api, r.Relation)
		tier := api.ToBinary(r.Tier, BitsTier)
		api.AssertIsEqual(api.Mul(tier[0], tier[1]), 0) // tier code 3 does not exist
		ranged(api, r.Site, BitsSite)
		ranged(api, r.Model, BitsModel)
		ranged(api, r.InTokens, BitsTokens)
		ranged(api, r.OutTokens, BitsTokens)
		ranged(api, r.Units, BitsUnits)
		ranged(api, r.Charge, BitsAmount)
		ranged(api, r.AdjCredit, BitsAmount)
		ranged(api, r.AdjDebit, BitsAmount)
		ranged(api, r.RefPlus1, BitsSeq)
		below(api, r.RemUnits, UnitScale-1, 20)
		below(api, r.RemCharge, PriceUnit-1, 7)

		// Injective packing of the committed integer fields.
		rest1 := api.Add(
			api.Mul(r.IsAdj, pow2(offIsAdj-BitsSeq)),
			api.Mul(r.FirstAttempt, pow2(offFirst-BitsSeq)),
			api.Mul(r.HasReceipt, pow2(offReceipt-BitsSeq)),
			api.Mul(r.Billable, pow2(offBillable-BitsSeq)),
			api.Mul(r.HasContent, pow2(offContent-BitsSeq)),
			api.Mul(outcome, pow2(offOutcome-BitsSeq)),
			api.Mul(source, pow2(offSource-BitsSeq)),
			api.Mul(r.Class, pow2(offClass-BitsSeq)),
			api.Mul(r.Relation, pow2(offRelation-BitsSeq)),
			api.Mul(r.Tier, pow2(offTier-BitsSeq)),
			api.Mul(r.Site, pow2(offSite-BitsSeq)),
			api.Mul(r.Model, pow2(offModel-BitsSeq)),
			api.Mul(r.InTokens, pow2(offInTokens-BitsSeq)),
			api.Mul(r.OutTokens, pow2(offOutTokens-BitsSeq)),
			api.Mul(r.Units, pow2(offUnits-BitsSeq)),
		)
		packed2 := api.Add(
			r.Charge,
			api.Mul(r.AdjCredit, pow2(offAdjCredit)),
			api.Mul(r.AdjDebit, pow2(offAdjDebit)),
			api.Mul(r.RefPlus1, pow2(offRefPlus1)),
		)
		inactive := api.Sub(1, r.Active)
		api.AssertIsEqual(api.Mul(inactive, rest1), 0)
		api.AssertIsEqual(api.Mul(inactive, packed2), 0)

		adj := api.Mul(r.Active, r.IsAdj)
		att := api.Sub(r.Active, adj)
		unknownUsage := r.Source[SourceUnknown]

		// An adjustment has outcome "none"; an attempt has a real outcome.
		api.AssertIsEqual(adj, api.Mul(r.Active, r.Outcome[OutcomeNone]))
		// Adjustments are not compute: no attempt flags and no usage.
		api.AssertIsEqual(api.Mul(adj, api.Add(
			r.FirstAttempt, r.HasReceipt, r.Billable, r.HasContent, api.Sub(1, unknownUsage),
		)), 0)
		// Attempts carry no adjustment amounts; an adjustment moves one direction.
		api.AssertIsEqual(api.Mul(att, api.Add(r.AdjCredit, r.AdjDebit, r.RefPlus1)), 0)
		api.AssertIsEqual(api.Mul(r.AdjCredit, r.AdjDebit), 0)
		// Unknown usage stays unknown. It can never be given a number.
		api.AssertIsEqual(api.Mul(unknownUsage, api.Add(r.InTokens, r.OutTokens, r.Units)), 0)
		// Billable is not a free choice: exactly the completed or partial attempts
		// with known usage are billed, and nothing else carries a charge.
		api.AssertIsEqual(r.Billable, api.Mul(
			api.Add(r.Outcome[OutcomeCompleted], r.Outcome[OutcomePartial]), api.Sub(1, unknownUsage),
		))
		api.AssertIsEqual(api.Mul(api.Sub(1, r.Billable), r.Charge), 0)
		// Without a retained content reference the content commitment is zero.
		api.AssertIsEqual(api.Mul(api.Sub(1, r.HasContent), r.ContentC), 0)

		// Select the authenticated tariff entry and split it into its fields.
		var selected, selectorSum frontend.Variable = 0, 0
		for j := range c.Tariff {
			api.AssertIsBoolean(r.TariffSel[j])
			selectorSum = api.Add(selectorSum, r.TariffSel[j])
			selected = api.Add(selected, api.Mul(r.TariffSel[j], c.Tariff[j]))
		}
		api.AssertIsEqual(selectorSum, 1)
		entry := api.ToBinary(selected, BitsTariff)
		entryKey := api.FromBinary(entry[:offTariffIn]...)
		coefIn := api.FromBinary(entry[offTariffIn:offTariffOut]...)
		coefOut := api.FromBinary(entry[offTariffOut:offTariffP]...)
		price := api.FromBinary(entry[offTariffP:]...)

		key := api.Add(
			r.Site, api.Mul(r.Model, pow2(BitsSite)), api.Mul(r.Tier, pow2(offTariffTier)),
		)
		known := api.Mul(r.Active, api.Sub(1, unknownUsage))
		api.AssertIsEqual(api.Mul(known, api.Sub(entryKey, key)), 0)
		// units = ceil((coef_in*in + coef_out*out) / UnitScale)
		work := api.Add(api.Mul(coefIn, r.InTokens), api.Mul(coefOut, r.OutTokens), UnitScale-1)
		api.AssertIsEqual(api.Mul(known, api.Sub(work, api.Mul(r.Units, UnitScale), r.RemUnits)), 0)
		// charge = ceil(units*price / PriceUnit)
		cost := api.Add(api.Mul(r.Units, price), PriceUnit-1)
		api.AssertIsEqual(api.Mul(r.Billable, api.Sub(cost, api.Mul(r.Charge, PriceUnit), r.RemCharge)), 0)

		// Placement policy: count placed attempts outside the allowed relation matrix.
		var allowed frontend.Variable = 0
		for rel := 0; rel < 4; rel++ {
			var bit frontend.Variable = 0
			for cls := 0; cls < 4; cls++ {
				bit = api.Add(bit, api.Mul(class[cls], relBits[cls*4+rel]))
			}
			allowed = api.Add(allowed, api.Mul(relation[rel], bit))
		}
		placed := api.Mul(att, api.Sub(1, r.Outcome[OutcomeRejected]))
		exception := api.Mul(placed, api.Sub(1, allowed))

		batch[TotAttempts] = api.Add(batch[TotAttempts], att)
		batch[TotJobs] = api.Add(batch[TotJobs], r.FirstAttempt)
		batch[TotReceipts] = api.Add(batch[TotReceipts], r.HasReceipt)
		batch[TotCompleted] = api.Add(batch[TotCompleted], r.Outcome[OutcomeCompleted])
		batch[TotPartial] = api.Add(batch[TotPartial], r.Outcome[OutcomePartial])
		batch[TotFailed] = api.Add(batch[TotFailed], r.Outcome[OutcomeFailed])
		batch[TotCancelled] = api.Add(batch[TotCancelled], r.Outcome[OutcomeCancelled])
		batch[TotRejected] = api.Add(batch[TotRejected], r.Outcome[OutcomeRejected])
		batch[TotUnknownOutcome] = api.Add(batch[TotUnknownOutcome], r.Outcome[OutcomeUnknown])
		batch[TotBillable] = api.Add(batch[TotBillable], r.Billable)
		batch[TotUnknownUsage] = api.Add(batch[TotUnknownUsage], api.Mul(att, unknownUsage))
		batch[TotUnitsMock] = api.Add(batch[TotUnitsMock], api.Mul(r.Source[SourceMockEstimate], r.Units))
		batch[TotUnitsProvider] = api.Add(
			batch[TotUnitsProvider], api.Mul(r.Source[SourceProviderReported], r.Units),
		)
		batch[TotUnitsMeasured] = api.Add(batch[TotUnitsMeasured], api.Mul(r.Source[SourceMeasured], r.Units))
		batch[TotInTokens] = api.Add(batch[TotInTokens], r.InTokens)
		batch[TotOutTokens] = api.Add(batch[TotOutTokens], r.OutTokens)
		batch[TotCharge] = api.Add(batch[TotCharge], r.Charge)
		batch[TotAdjustments] = api.Add(batch[TotAdjustments], adj)
		batch[TotAdjCredit] = api.Add(batch[TotAdjCredit], r.AdjCredit)
		batch[TotAdjDebit] = api.Add(batch[TotAdjDebit], r.AdjDebit)
		batch[TotPolicyExceptions] = api.Add(batch[TotPolicyExceptions], exception)

		// Hiding record commitment. The sequence number is derived, never supplied.
		packed1 := api.Add(firstSeq, i, api.Mul(rest1, pow2(BitsSeq)))
		leaf := h.tagged(TagRecord, c.Domain, packed1, packed2, r.EvidenceHi, r.EvidenceLo, r.ContentC, r.Blinding)
		leaves[i] = api.Mul(r.Active, leaf)
	}

	// The exact authenticated source interval: cursor, declared gap, count and every record in order.
	sourceItems := append([]frontend.Variable{c.Domain, c.PrevNextSeq, c.GapCount, count}, leaves...)
	sourceItems = append(sourceItems, c.IntervalBlinding)
	api.AssertIsEqual(c.SourceRoot, h.tagged(TagSource, sourceItems...))

	api.AssertIsBoolean(c.GapFlag)
	api.AssertIsEqual(c.GapFlag, api.Sub(1, api.IsZero(c.GapCount)))

	// Advance the hidden cursor and totals exactly once. Range checks keep every
	// running value far below the field size, so no sum can wrap.
	newNextSeq := api.Add(firstSeq, count)
	ranged(api, newNextSeq, BitsSeq)
	newBatches := api.Add(c.PrevBatches, 1)
	ranged(api, newBatches, BitsSeq)
	newItems := []frontend.Variable{c.Domain, newNextSeq, newBatches}
	batchItems := []frontend.Variable{c.Domain, c.PrevNextSeq, c.GapCount, count}
	for i := range batch {
		total := api.Add(c.PrevTotals[i], batch[i])
		ranged(api, total, BitsTotal)
		newItems = append(newItems, total)
		batchItems = append(batchItems, batch[i])
	}
	newItems = append(newItems, c.NewBlinding)
	batchItems = append(batchItems, c.BatchBlinding)
	api.AssertIsEqual(c.NewAcc, h.tagged(TagAcc, newItems...))
	api.AssertIsEqual(c.BatchCommitment, h.tagged(TagBatch, batchItems...))
	return nil
}
