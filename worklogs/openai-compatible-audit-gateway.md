# OpenAI-compatible MVIA gateway

Branch `hackathon/openai-compatible-audit-gateway` starts at cumulative integration `b413677dfaa3b2603b299a272a729a66f7b68adb`. The branch inventory, PRs #1 through #6 and the shared admission/backend/portal contracts were checked. The working tree is isolated under `Developer/onegov3-openai-audit-gateway`.

This branch adds an optional gateway and a portal extension. It reuses fair-share receiving admission, the secure hybrid peer runtime, the audit outbox, the AES-GCM-SIV vault, the audit-genesis permissioned ledger and the existing Groth16 usage circuit. The dashboard snapshot and shared contracts retain their formats. New dependencies are confined to the optional profile.

The unmerged validator sidecar branch and physical execution PR #6 provide future integration seams. The shared audit and market state machines do not yet support confidential organisation-level financial settlement from a certified audit interval. The review should preserve purpose-limited storage, per-class routing, independently verified proof semantics, and the absence of permanent per-job identity. See the [branch guide](../submissions/fairshare/openai-audit/README.md) and [evidence](../submissions/fairshare/openai-audit/EVIDENCE.md).
