# Privacy, authorization, and data-minimization boundaries

This document defines a conservative boundary for the Bridge and its legacy components. It is a policy and review checklist, not authorization to deploy or collect data.

## Prohibited collection and processing
- Do not collect passwords, cookies, session tokens, private credentials, or authentication secrets from users.
- Do not covertly track people, collect location/fingerprints, or identify individuals from images.
- Do not collect, store, or derive biometric identifiers (including face embeddings) from third-party or non-consenting subjects.
- Do not infer sensitive traits, psychological state, or profiles from text or behavior without a valid, explicit, informed, and appropriately scoped consent process.
- Do not activate legacy components with unclear provenance, permissions, or outbound data flows.

## Bridge data minimization
- Accept only the explicitly configured owner and private-chat context; reject other contexts.
- Keep payloads encrypted at rest and avoid message contents, credentials, and identifiers in routine logs.
- Restrict Hub grants to the minimum scopes required; revoke unused pairings and credentials.
- Treat delivery-unknown as quarantine; never resolve it by blind replay.
- Define retention and deletion before any real-data test; use synthetic data for test cases.

## Review gates before any live test
1. Identify the feature, data fields, purpose, and destination.
2. Confirm authorization and informed consent from all test participants; use synthetic data wherever possible.
3. Review source code for data collection, subprocess use, and network egress.
4. Verify secrets are stored only in appropriate secret stores and access is limited.
5. Use an isolated test bot, non-production D1, and test Hub; no real user data.
6. Document retention, deletion, rollback, and the test result.
7. Stop if any boundary cannot be verified.

## Reporting
Record the reviewer, scope, test environment, data categories, approvals, results, and any remaining risks. Do not paste secrets or sensitive data into reports.

These controls do not certify the repository or any deployment as safe; review and testing are still required.
