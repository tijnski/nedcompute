package circuit

import (
	"errors"
	"fmt"
	"math/big"

	"github.com/consensys/gnark-crypto/ecc"
	frbls "github.com/consensys/gnark-crypto/ecc/bls12-381/fr"
	posbls "github.com/consensys/gnark-crypto/ecc/bls12-381/fr/poseidon2"
	frbn "github.com/consensys/gnark-crypto/ecc/bn254/fr"
	posbn "github.com/consensys/gnark-crypto/ecc/bn254/fr/poseidon2"
	"github.com/consensys/gnark/frontend"
)

// Field is the native reference for one supported scalar field.
type Field struct {
	Curve    ecc.ID
	Name     string
	Modulus  *big.Int
	compress func(left, right *big.Int) *big.Int
}

// FieldFor returns the native hash for "bn254" or "bls12-381".
func FieldFor(name string) (*Field, error) {
	switch name {
	case "bn254":
		c := posbn.NewCompressor(posbn.NewDefaultPermutation())
		return &Field{ecc.BN254, name, frbn.Modulus(), func(l, r *big.Int) *big.Int {
			var a, b, out frbn.Element
			a.SetBigInt(l)
			b.SetBigInt(r)
			c.CompressField(&out, &a, &b)
			return out.BigInt(new(big.Int))
		}}, nil
	case "bls12-381":
		c := posbls.NewCompressor(posbls.NewDefaultPermutation())
		return &Field{ecc.BLS12_381, name, frbls.Modulus(), func(l, r *big.Int) *big.Int {
			var a, b, out frbls.Element
			a.SetBigInt(l)
			b.SetBigInt(r)
			c.CompressField(&out, &a, &b)
			return out.BigInt(new(big.Int))
		}}, nil
	}
	return nil, errors.New("unsupported_curve")
}

// Compress is the Poseidon2 width-2 feed-forward compression used by gnark.
func (f *Field) Compress(left, right *big.Int) *big.Int { return f.compress(left, right) }

// Tagged computes TH(tag; items) = MD(0; tag, len(items), items...).
func (f *Field) Tagged(tag int, items ...*big.Int) *big.Int {
	state := f.compress(big.NewInt(0), big.NewInt(int64(tag)))
	state = f.compress(state, big.NewInt(int64(len(items))))
	for _, item := range items {
		state = f.compress(state, item)
	}
	return state
}

// Element parses a canonical decimal field element. Reduction is never implicit.
func (f *Field) Element(text string) (*big.Int, error) {
	if text == "" || len(text) > 78 || (len(text) > 1 && text[0] == '0') {
		return nil, errors.New("invalid_field_element")
	}
	for _, ch := range text {
		if ch < '0' || ch > '9' {
			return nil, errors.New("invalid_field_element")
		}
	}
	value, _ := new(big.Int).SetString(text, 10)
	if value.Cmp(f.Modulus) >= 0 {
		return nil, errors.New("invalid_field_element")
	}
	return value, nil
}

// RecordIn is the circuit-visible projection of one private audit record.
type RecordIn struct {
	IsAdj        int    `json:"is_adj"`
	FirstAttempt int    `json:"first_attempt"`
	HasReceipt   int    `json:"has_receipt"`
	HasContent   int    `json:"has_content"`
	Outcome      int    `json:"outcome"`
	Source       int    `json:"source"`
	Class        int    `json:"class"`
	Relation     int    `json:"relation"`
	Tier         int    `json:"tier"`
	Site         int    `json:"site"`
	Model        int    `json:"model"`
	InTokens     uint64 `json:"in_tokens"`
	OutTokens    uint64 `json:"out_tokens"`
	Units        uint64 `json:"units"`
	Charge       uint64 `json:"charge"`
	AdjCredit    uint64 `json:"adj_credit"`
	AdjDebit     uint64 `json:"adj_debit"`
	RefPlus1     uint64 `json:"ref_plus1"`
	EvidenceHi   string `json:"evidence_hi"`
	EvidenceLo   string `json:"evidence_lo"`
	ContentC     string `json:"content_c"`
	Blinding     string `json:"blinding"`
}

// TariffRow is one entry of the governed tariff table.
type TariffRow struct {
	Site    int    `json:"site"`
	Model   int    `json:"model"`
	Tier    int    `json:"tier"`
	CoefIn  uint64 `json:"coef_in"`
	CoefOut uint64 `json:"coef_out"`
	Price   uint64 `json:"price"`
}

// PolicyIn is the authenticated policy: version tag, relation matrix and tariff.
type PolicyIn struct {
	Version   string      `json:"version"`
	Relations int         `json:"relations"`
	Rows      []TariffRow `json:"rows"`
}

// AccIn is an opening of a hidden accumulator.
type AccIn struct {
	NextSeq  uint64   `json:"next_seq"`
	Batches  uint64   `json:"batches"`
	Totals   []string `json:"totals"`
	Blinding string   `json:"blinding"`
}

// BatchIn is the complete private witness of one batch.
type BatchIn struct {
	Circuit          string     `json:"circuit"`
	Domain           string     `json:"domain"`
	Policy           PolicyIn   `json:"policy"`
	Prev             AccIn      `json:"prev"`
	GapCount         uint64     `json:"gap_count"`
	IntervalBlinding string     `json:"interval_blinding"`
	NewBlinding      string     `json:"new_blinding"`
	BatchBlinding    string     `json:"batch_blinding"`
	Records          []RecordIn `json:"records"`
}

// Built is a solved batch: the circuit assignment and every derived value.
type Built struct {
	Assignment  *UsageBatch
	Public      [NumPublic]*big.Int
	Count       int
	NewNextSeq  uint64
	NewBatches  uint64
	NewTotals   [NumTotals]*big.Int
	BatchTotals [NumTotals]*big.Int
	Leaves      []*big.Int
}

func bit(value int) bool { return value == 0 || value == 1 }

func fits(value uint64, bits int) bool { return bits >= 64 || value>>uint(bits) == 0 }

func u(value uint64) *big.Int { return new(big.Int).SetUint64(value) }

func shifted(value *big.Int, offset int) *big.Int { return new(big.Int).Lsh(value, uint(offset)) }

// Billable is the fixed accounting rule: completed or partial with known usage.
func Billable(r *RecordIn) int {
	if r.IsAdj == 0 && (r.Outcome == OutcomeCompleted || r.Outcome == OutcomePartial) && r.Source != SourceUnknown {
		return 1
	}
	return 0
}

// PackTariff packs one tariff entry into its committed field element.
func PackTariff(t TariffRow) (*big.Int, error) {
	if t.Site < 0 || t.Site >= 1<<BitsSite || t.Model < 0 || t.Model >= 1<<BitsModel || t.Tier < 0 || t.Tier > 2 ||
		!fits(t.CoefIn, BitsCoef) || !fits(t.CoefOut, BitsCoef) || !fits(t.Price, BitsPrice) {
		return nil, errors.New("invalid_tariff_entry")
	}
	out := big.NewInt(int64(t.Site | t.Model<<BitsSite | t.Tier<<offTariffTier))
	out.Add(out, shifted(u(t.CoefIn), offTariffIn))
	out.Add(out, shifted(u(t.CoefOut), offTariffOut))
	out.Add(out, shifted(u(t.Price), offTariffP))
	return out, nil
}

// PolicyRoot commits to the policy version, relation matrix and padded tariff table.
// Padding repeats the last entry, so no reserved key exists.
func (f *Field) PolicyRoot(p PolicyIn, capacity int) (*big.Int, []*big.Int, error) {
	version, err := f.Element(p.Version)
	if err != nil {
		return nil, nil, err
	}
	if p.Relations < 0 || p.Relations >= 1<<16 || len(p.Rows) == 0 || len(p.Rows) > capacity {
		return nil, nil, errors.New("invalid_policy")
	}
	seen := map[int]bool{}
	table := make([]*big.Int, capacity)
	for i := range table {
		row := p.Rows[min(i, len(p.Rows)-1)]
		if table[i], err = PackTariff(row); err != nil {
			return nil, nil, err
		}
		key := row.Site | row.Model<<BitsSite | row.Tier<<offTariffTier
		if i < len(p.Rows) {
			if seen[key] {
				return nil, nil, errors.New("duplicate_tariff_key")
			}
			seen[key] = true
		}
	}
	items := append([]*big.Int{version, big.NewInt(int64(p.Relations))}, table...)
	return f.Tagged(TagPolicy, items...), table, nil
}

// Pack returns the two committed integer words of a record at sequence seq.
func Pack(r *RecordIn, seq uint64) (*big.Int, *big.Int, error) {
	flags := []int{r.IsAdj, r.FirstAttempt, r.HasReceipt, r.HasContent}
	for _, flag := range flags {
		if !bit(flag) {
			return nil, nil, errors.New("invalid_record_flag")
		}
	}
	if r.Outcome < 0 || r.Outcome >= NumOutcomes || r.Source < 0 || r.Source >= NumSources ||
		r.Class < 0 || r.Class > 3 || r.Relation < 0 || r.Relation > 3 || r.Tier < 0 || r.Tier > 2 ||
		r.Site < 0 || r.Site >= 1<<BitsSite || r.Model < 0 || r.Model >= 1<<BitsModel ||
		!fits(r.InTokens, BitsTokens) || !fits(r.OutTokens, BitsTokens) || !fits(r.Units, BitsUnits) ||
		!fits(r.Charge, BitsAmount) || !fits(r.AdjCredit, BitsAmount) || !fits(r.AdjDebit, BitsAmount) {
		return nil, nil, errors.New("record_field_out_of_range")
	}
	first := u(seq)
	for _, part := range []struct {
		value  int
		offset int
	}{
		{r.IsAdj, offIsAdj}, {r.FirstAttempt, offFirst}, {r.HasReceipt, offReceipt},
		{Billable(r), offBillable}, {r.HasContent, offContent}, {r.Outcome, offOutcome},
		{r.Source, offSource}, {r.Class, offClass}, {r.Relation, offRelation}, {r.Tier, offTier},
		{r.Site, offSite}, {r.Model, offModel},
	} {
		first.Add(first, shifted(big.NewInt(int64(part.value)), part.offset))
	}
	first.Add(first, shifted(u(r.InTokens), offInTokens))
	first.Add(first, shifted(u(r.OutTokens), offOutTokens))
	first.Add(first, shifted(u(r.Units), offUnits))
	second := u(r.Charge)
	second.Add(second, shifted(u(r.AdjCredit), offAdjCredit))
	second.Add(second, shifted(u(r.AdjDebit), offAdjDebit))
	second.Add(second, shifted(u(r.RefPlus1), offRefPlus1))
	return first, second, nil
}

// Leaf is the hiding record commitment.
func (f *Field) Leaf(domain *big.Int, r *RecordIn, seq uint64) (*big.Int, error) {
	first, second, err := Pack(r, seq)
	if err != nil {
		return nil, err
	}
	items := []*big.Int{domain, first, second}
	for _, text := range []string{r.EvidenceHi, r.EvidenceLo, r.ContentC, r.Blinding} {
		value, err := f.Element(text)
		if err != nil {
			return nil, err
		}
		items = append(items, value)
	}
	if r.HasContent == 0 && items[5].Sign() != 0 {
		return nil, errors.New("content_commitment_without_content")
	}
	return f.Tagged(TagRecord, items...), nil
}

// SourceRoot commits to the exact ordered interval. leaves is padded with zeros.
func (f *Field) SourceRoot(domain *big.Int, firstSeq, gap uint64, count int, leaves []*big.Int, blinding *big.Int) *big.Int {
	items := append([]*big.Int{domain, u(firstSeq), u(gap), big.NewInt(int64(count))}, leaves...)
	return f.Tagged(TagSource, append(items, blinding)...)
}

// Acc is the hiding accumulator commitment.
func (f *Field) Acc(domain *big.Int, nextSeq, batches uint64, totals []*big.Int, blinding *big.Int) *big.Int {
	items := append([]*big.Int{domain, u(nextSeq), u(batches)}, totals...)
	return f.Tagged(TagAcc, append(items, blinding)...)
}

// BatchCommitment hides the totals of one batch.
func (f *Field) BatchCommitment(domain *big.Int, firstSeq, gap uint64, count int, totals []*big.Int, blinding *big.Int) *big.Int {
	items := append([]*big.Int{domain, u(firstSeq), u(gap), big.NewInt(int64(count))}, totals...)
	return f.Tagged(TagBatch, append(items, blinding)...)
}

func (f *Field) totals(text []string) ([]*big.Int, error) {
	if len(text) != NumTotals {
		return nil, errors.New("invalid_totals_length")
	}
	limit := pow2(BitsTotal)
	out := make([]*big.Int, NumTotals)
	for i, item := range text {
		value, err := f.Element(item)
		if err != nil || value.Cmp(limit) >= 0 {
			return nil, errors.New("total_out_of_range")
		}
		out[i] = value
	}
	return out, nil
}

// Build validates a batch natively and derives the full circuit assignment.
// Every rule checked here is also a circuit constraint; the native check only
// turns an unsatisfiable witness into a precise error.
func (f *Field) Build(in *BatchIn, rows, tariff int) (*Built, error) {
	if len(in.Records) > rows {
		return nil, errors.New("batch_exceeds_capacity")
	}
	domain, err := f.Element(in.Domain)
	if err != nil {
		return nil, err
	}
	policyRoot, table, err := f.PolicyRoot(in.Policy, tariff)
	if err != nil {
		return nil, err
	}
	prevTotals, err := f.totals(in.Prev.Totals)
	if err != nil {
		return nil, err
	}
	blindings := make([]*big.Int, 4)
	for i, text := range []string{in.Prev.Blinding, in.IntervalBlinding, in.NewBlinding, in.BatchBlinding} {
		if blindings[i], err = f.Element(text); err != nil {
			return nil, err
		}
	}
	if !fits(in.GapCount, BitsGap) {
		return nil, errors.New("gap_out_of_range")
	}
	firstSeq := in.Prev.NextSeq + in.GapCount
	count := len(in.Records)
	if firstSeq < in.Prev.NextSeq || firstSeq+uint64(count) < firstSeq || in.Prev.Batches+1 == 0 {
		return nil, errors.New("cursor_overflow")
	}

	a := New(rows, tariff)
	a.Domain, a.PolicyRoot = domain, policyRoot
	a.PolicyVersion, _ = f.Element(in.Policy.Version)
	a.Relations = in.Policy.Relations
	for i := range table {
		a.Tariff[i] = table[i]
	}
	a.PrevNextSeq, a.PrevBatches, a.PrevBlinding = in.Prev.NextSeq, in.Prev.Batches, blindings[0]
	a.GapCount, a.IntervalBlinding = in.GapCount, blindings[1]
	a.NewBlinding, a.BatchBlinding = blindings[2], blindings[3]
	for i := range prevTotals {
		a.PrevTotals[i] = prevTotals[i]
	}

	batch := make([]*big.Int, NumTotals)
	for i := range batch {
		batch[i] = big.NewInt(0)
	}
	batch[TotGapRecords].SetUint64(in.GapCount)
	add := func(index int, value uint64) { batch[index].Add(batch[index], u(value)) }
	leaves := make([]*big.Int, rows)
	for i := range a.Rows {
		row := &a.Rows[i]
		leaves[i] = big.NewInt(0)
		for j := range row.TariffSel {
			row.TariffSel[j] = 0
		}
		row.TariffSel[0] = 1
		for j := range row.Outcome {
			row.Outcome[j] = 0
		}
		for j := range row.Source {
			row.Source[j] = 0
		}
		if i >= count {
			row.Active, row.IsAdj, row.FirstAttempt, row.HasReceipt, row.Billable, row.HasContent = 0, 0, 0, 0, 0, 0
			row.Outcome[OutcomeNone], row.Source[SourceUnknown] = 1, 1
			row.Class, row.Relation, row.Tier, row.Site, row.Model = 0, 0, 0, 0, 0
			row.InTokens, row.OutTokens, row.Units, row.Charge = 0, 0, 0, 0
			row.AdjCredit, row.AdjDebit, row.RefPlus1, row.RemUnits, row.RemCharge = 0, 0, 0, 0, 0
			row.EvidenceHi, row.EvidenceLo, row.ContentC, row.Blinding = 0, 0, 0, 0
			continue
		}
		r := &in.Records[i]
		leaf, err := f.Leaf(domain, r, firstSeq+uint64(i))
		if err != nil {
			return nil, fmt.Errorf("record_%d_%w", i, err)
		}
		leaves[i] = leaf
		billable := Billable(r)
		known := r.Source != SourceUnknown
		adj := r.IsAdj == 1
		var remUnits, remCharge uint64
		switch {
		case adj && (r.Outcome != OutcomeNone || r.FirstAttempt+r.HasReceipt+r.HasContent != 0 || known):
			return nil, fmt.Errorf("record_%d_invalid_adjustment", i)
		case adj && r.AdjCredit != 0 && r.AdjDebit != 0:
			return nil, fmt.Errorf("record_%d_invalid_adjustment", i)
		case !adj && (r.Outcome == OutcomeNone || r.AdjCredit+r.AdjDebit+r.RefPlus1 != 0):
			return nil, fmt.Errorf("record_%d_invalid_attempt", i)
		case !known && (r.InTokens != 0 || r.OutTokens != 0 || r.Units != 0):
			return nil, fmt.Errorf("record_%d_unknown_usage_has_value", i)
		case billable == 0 && r.Charge != 0:
			return nil, fmt.Errorf("record_%d_charge_without_billable_event", i)
		}
		if known {
			index := -1
			for j, t := range in.Policy.Rows {
				if t.Site == r.Site && t.Model == r.Model && t.Tier == r.Tier {
					index = j
				}
			}
			if index < 0 {
				return nil, fmt.Errorf("record_%d_tariff_entry_missing", i)
			}
			row.TariffSel[0] = 0
			row.TariffSel[index] = 1
			t := in.Policy.Rows[index]
			work := new(big.Int).Mul(u(t.CoefIn), u(r.InTokens))
			work.Add(work, new(big.Int).Mul(u(t.CoefOut), u(r.OutTokens)))
			work.Add(work, big.NewInt(UnitScale-1))
			units, rem := new(big.Int).QuoRem(work, big.NewInt(UnitScale), new(big.Int))
			if units.Cmp(u(r.Units)) != 0 {
				return nil, fmt.Errorf("record_%d_units_do_not_follow_tariff", i)
			}
			remUnits = rem.Uint64()
			if billable == 1 {
				cost := new(big.Int).Mul(u(r.Units), u(t.Price))
				cost.Add(cost, big.NewInt(PriceUnit-1))
				charge, rem := new(big.Int).QuoRem(cost, big.NewInt(PriceUnit), new(big.Int))
				if charge.Cmp(u(r.Charge)) != 0 {
					return nil, fmt.Errorf("record_%d_charge_does_not_follow_tariff", i)
				}
				remCharge = rem.Uint64()
			}
		}
		row.Active, row.IsAdj, row.FirstAttempt, row.HasReceipt = 1, r.IsAdj, r.FirstAttempt, r.HasReceipt
		row.Billable, row.HasContent = billable, r.HasContent
		row.Outcome[r.Outcome], row.Source[r.Source] = 1, 1
		row.Class, row.Relation, row.Tier, row.Site, row.Model = r.Class, r.Relation, r.Tier, r.Site, r.Model
		row.InTokens, row.OutTokens, row.Units, row.Charge = r.InTokens, r.OutTokens, r.Units, r.Charge
		row.AdjCredit, row.AdjDebit, row.RefPlus1 = r.AdjCredit, r.AdjDebit, r.RefPlus1
		row.RemUnits, row.RemCharge = remUnits, remCharge
		row.EvidenceHi, _ = f.Element(r.EvidenceHi)
		row.EvidenceLo, _ = f.Element(r.EvidenceLo)
		row.ContentC, _ = f.Element(r.ContentC)
		row.Blinding, _ = f.Element(r.Blinding)

		if adj {
			add(TotAdjustments, 1)
			add(TotAdjCredit, r.AdjCredit)
			add(TotAdjDebit, r.AdjDebit)
			continue
		}
		add(TotAttempts, 1)
		add(TotJobs, uint64(r.FirstAttempt))
		add(TotReceipts, uint64(r.HasReceipt))
		add(TotCompleted+r.Outcome-OutcomeCompleted, 1)
		add(TotBillable, uint64(billable))
		if !known {
			add(TotUnknownUsage, 1)
		} else {
			add(TotUnitsMock+r.Source-SourceMockEstimate, r.Units)
		}
		add(TotInTokens, r.InTokens)
		add(TotOutTokens, r.OutTokens)
		add(TotCharge, r.Charge)
		if r.Outcome != OutcomeRejected && in.Policy.Relations>>(r.Class*4+r.Relation)&1 == 0 {
			add(TotPolicyExceptions, 1)
		}
	}

	out := &Built{Assignment: a, Count: count, Leaves: leaves}
	out.NewNextSeq, out.NewBatches = firstSeq+uint64(count), in.Prev.Batches+1
	limit := pow2(BitsTotal)
	newTotals := make([]*big.Int, NumTotals)
	for i := range batch {
		newTotals[i] = new(big.Int).Add(prevTotals[i], batch[i])
		if newTotals[i].Cmp(limit) >= 0 {
			return nil, errors.New("total_out_of_range")
		}
		out.NewTotals[i], out.BatchTotals[i] = newTotals[i], batch[i]
	}
	gapFlag := big.NewInt(0)
	if in.GapCount != 0 {
		gapFlag.SetInt64(1)
	}
	out.Public = [NumPublic]*big.Int{
		domain,
		policyRoot,
		f.SourceRoot(domain, in.Prev.NextSeq, in.GapCount, count, leaves, blindings[1]),
		f.Acc(domain, in.Prev.NextSeq, in.Prev.Batches, prevTotals, blindings[0]),
		f.Acc(domain, out.NewNextSeq, out.NewBatches, newTotals, blindings[2]),
		f.BatchCommitment(domain, in.Prev.NextSeq, in.GapCount, count, batch, blindings[3]),
		gapFlag,
	}
	a.SourceRoot, a.PrevAcc, a.NewAcc = out.Public[2], out.Public[3], out.Public[4]
	a.BatchCommitment, a.GapFlag = out.Public[5], out.Public[6]
	return out, nil
}

var _ frontend.Circuit = (*UsageBatch)(nil)
