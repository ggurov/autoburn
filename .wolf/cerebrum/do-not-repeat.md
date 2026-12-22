## Do-Not-Repeat

- Do not subtract a held reservation from a reading that already includes its
  debit; reconcile by baseline snapshot id first.
- Do not omit `interrupted` from dispatch dedupe states.
- Do not redact generic 32+ character tokens: it destroys commit SHAs in diffs
  and reports. Redact known secret prefixes and header values.
- Do not put a provider/GitHub secret in a URL, prompt, log, artifact or
  template context.
- Do not enable a real account without the provider's paid-fallback setting
  confirmed; do not spend real allowance during development.
- Do not call provider APIs from dashboard GET handlers; refresh only in the
  scheduler/CLI path.
- Do not edit migrations by guessing shifted line numbers; re-read the file and
  apply the exact block, then validate the schema with `executescript`.
