// Package circuit defines the UsageBatchV1 relation and its native reference.
//
// The layout constants in this file are the versioned wire contract shared by
// the circuit, the native Go reference and the Python integration
// (tooling/inferentienet/confidential_audit/fieldhash.py). Changing any of them
// is a protocol change that needs a new circuit identifier, setup and
// verification key.
package circuit

// Version is part of every circuit identifier.
const Version = "usage-batch-v1"

// Domain-separation tags. Every hash is TH(tag; x_1..x_n) =
// MD(0; tag, n, x_1, ..., x_n) over the Poseidon2 width-2 compression.
const (
	TagRecord = 1
	TagSource = 2
	TagPolicy = 3
	TagAcc    = 4
	TagBatch  = 5
	// TagContent is used natively only (job-manifest/content-reference commitment).
	TagContent = 6
)

// Bit widths of the committed integer fields.
const (
	BitsSeq      = 64
	BitsTokens   = 32
	BitsUnits    = 40
	BitsAmount   = 60
	BitsSite     = 8
	BitsModel    = 8
	BitsTier     = 2
	BitsClass    = 2
	BitsRelation = 2
	BitsCoef     = 24
	BitsPrice    = 24
	BitsGap      = 32
	BitsTotal    = 80
	BitsTariff   = BitsSite + BitsModel + BitsTier + 2*BitsCoef + BitsPrice
)

// Accounting constants copied from the existing market rules.
const (
	// UnitScale is the fixed-point denominator of the tariff coefficients:
	// units = ceil((coef_in*in + coef_out*out) / UnitScale), the integer form of
	// onchain_market.market.accounting_units.
	UnitScale = 1_000_000
	// PriceUnit matches onchain_market.market.PRICE_UNIT:
	// charge = ceil(units*price / PriceUnit).
	PriceUnit = 100
)

// Outcome codes. Zero is reserved for adjustment rows.
const (
	OutcomeNone = iota
	OutcomeCompleted
	OutcomePartial
	OutcomeFailed
	OutcomeCancelled
	OutcomeRejected
	OutcomeUnknown
	NumOutcomes
)

// Measurement-source codes. Zero means the usage is unknown, which is not zero usage.
const (
	SourceUnknown = iota
	SourceMockEstimate
	SourceProviderReported
	SourceMeasured
	NumSources
)

// Indices of the aggregate totals in an accumulator or batch commitment.
const (
	TotAttempts = iota
	TotJobs
	TotReceipts
	TotCompleted
	TotPartial
	TotFailed
	TotCancelled
	TotRejected
	TotUnknownOutcome
	TotBillable
	TotUnknownUsage
	TotUnitsMock
	TotUnitsProvider
	TotUnitsMeasured
	TotInTokens
	TotOutTokens
	TotCharge
	TotAdjustments
	TotAdjCredit
	TotAdjDebit
	TotPolicyExceptions
	TotGapRecords
	NumTotals
)

// TotalNames is the stable, ordered naming of the totals vector.
var TotalNames = [NumTotals]string{
	"attempts", "logical_jobs", "receipts", "completed", "partial", "failed", "cancelled", "rejected",
	"unknown_outcome", "billable", "unknown_usage_attempts", "units_mock_token_estimate",
	"units_provider_reported", "units_independently_measured", "input_tokens", "output_tokens",
	"charge", "adjustments", "adjustment_credit", "adjustment_debit", "policy_exceptions", "gap_records",
}

// PublicNames is the ordered public statement of the proof.
var PublicNames = []string{
	"domain", "policy_root", "source_root", "prev_acc", "new_acc", "batch_commitment", "gap_flag",
}

// NumPublic is the exact number of public inputs every verifier must receive.
const NumPublic = 7

// Bit offsets inside the first packed record word (seq occupies bits 0..63).
const (
	offIsAdj      = BitsSeq
	offFirst      = offIsAdj + 1
	offReceipt    = offFirst + 1
	offBillable   = offReceipt + 1
	offContent    = offBillable + 1
	offOutcome    = offContent + 1
	offSource     = offOutcome + 3
	offClass      = offSource + 2
	offRelation   = offClass + BitsClass
	offTier       = offRelation + BitsRelation
	offSite       = offTier + BitsTier
	offModel      = offSite + BitsSite
	offInTokens   = offModel + BitsModel
	offOutTokens  = offInTokens + BitsTokens
	offUnits      = offOutTokens + BitsTokens
	packed1Bits   = offUnits + BitsUnits
	offAdjCredit  = BitsAmount
	offAdjDebit   = 2 * BitsAmount
	offRefPlus1   = 3 * BitsAmount
	packed2Bits   = offRefPlus1 + BitsSeq
	offTariffTier = BitsSite + BitsModel
	offTariffIn   = offTariffTier + BitsTier
	offTariffOut  = offTariffIn + BitsCoef
	offTariffP    = offTariffOut + BitsCoef
)
