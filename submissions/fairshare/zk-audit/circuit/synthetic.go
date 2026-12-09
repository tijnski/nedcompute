package circuit

import (
	"math/big"
	"math/rand"
)

// SyntheticPolicy is a fictional tariff used by tests, vectors and benchmarks.
func SyntheticPolicy(entries int) PolicyIn {
	policy := PolicyIn{Version: "7", Relations: 0x13FF}
	for i := 0; i < entries; i++ {
		policy.Rows = append(policy.Rows, TariffRow{
			Site: 1 + i/6, Model: 1 + (i/3)%2, Tier: i % 3,
			CoefIn: uint64(20_000 * (1 + (i/3)%2*2)), CoefOut: uint64(200_000 * (1 + (i/3)%2*2)),
			Price: uint64(15 + 5*(i%3) + i/6),
		})
	}
	return policy
}

// ZeroAcc is the public opening of a stream's genesis accumulator.
func ZeroAcc() AccIn {
	acc := AccIn{Blinding: "0", Totals: make([]string, NumTotals)}
	for i := range acc.Totals {
		acc.Totals[i] = "0"
	}
	return acc
}

func (f *Field) randomElement(rng *rand.Rand) string {
	return new(big.Int).Rand(rng, f.Modulus).String()
}

// Synthetic builds a deterministic, valid batch with a mix of every record kind.
// It is test and benchmark material only; the blindings are not secret.
func (f *Field) Synthetic(circuitID string, active, tariff int, seed int64) *BatchIn {
	rng := rand.New(rand.NewSource(seed))
	policy := SyntheticPolicy(min(tariff, 12))
	in := &BatchIn{
		Circuit: circuitID, Domain: f.randomElement(rng), Policy: policy, Prev: ZeroAcc(),
		IntervalBlinding: f.randomElement(rng), NewBlinding: f.randomElement(rng),
		BatchBlinding: f.randomElement(rng),
	}
	limb := new(big.Int).Lsh(big.NewInt(1), 128)
	for i := 0; i < active; i++ {
		t := policy.Rows[rng.Intn(len(policy.Rows))]
		r := RecordIn{
			FirstAttempt: 1, HasReceipt: 1, Outcome: OutcomeCompleted, Source: SourceMockEstimate,
			Class: rng.Intn(3), Relation: rng.Intn(2), Tier: t.Tier, Site: t.Site, Model: t.Model,
			InTokens: uint64(1 + rng.Intn(4000)), OutTokens: uint64(rng.Intn(257)),
			EvidenceHi: new(big.Int).Rand(rng, limb).String(), EvidenceLo: new(big.Int).Rand(rng, limb).String(),
			ContentC: "0", Blinding: f.randomElement(rng),
		}
		switch i % 8 {
		case 3: // a retry that failed without a receipt and without known usage
			r.FirstAttempt, r.HasReceipt, r.Outcome, r.Source = 0, 0, OutcomeFailed, SourceUnknown
		case 5: // refused before placement
			r.HasReceipt, r.Outcome, r.Source, r.Site, r.Model = 0, OutcomeRejected, SourceUnknown, 0, 0
		case 6: // ambiguous outcome keeps its liability; usage is unknown, not zero
			r.HasReceipt, r.Outcome, r.Source = 0, OutcomeUnknown, SourceUnknown
		case 7: // an explicit accounting adjustment that refunds an earlier charge
			r = RecordIn{
				IsAdj: 1, Outcome: OutcomeNone, Source: SourceUnknown, AdjCredit: uint64(1 + rng.Intn(5)),
				RefPlus1: uint64(i), EvidenceHi: r.EvidenceHi, EvidenceLo: r.EvidenceLo, ContentC: "0",
				Blinding: r.Blinding,
			}
		case 2:
			r.Source = SourceProviderReported
			r.HasContent, r.ContentC = 1, f.randomElement(rng)
		}
		if r.Source == SourceUnknown {
			r.InTokens, r.OutTokens = 0, 0
		} else {
			work := t.CoefIn*r.InTokens + t.CoefOut*r.OutTokens + UnitScale - 1
			r.Units = work / UnitScale
			if Billable(&r) == 1 {
				r.Charge = (r.Units*t.Price + PriceUnit - 1) / PriceUnit
			}
		}
		in.Records = append(in.Records, r)
	}
	return in
}
