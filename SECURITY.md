# Security

This is an offline reference implementation on synthetic data. It has no network access, no accounts and no secrets, and it handles no real records.

Please report a problem through a private GitHub security advisory on this repository. Useful reports name the commit, the exact input and the observed result.

What the code defends against, and what it does not, is described in [docs/threat-model.md](docs/threat-model.md) and [docs/known-limitations.md](docs/known-limitations.md). Two of those limits matter most. The CLI audit hook is an in-process guard, not a sandbox. The workspace is assumed private and cooperative.

The repository runs two scans in CI: a privacy scan (`tests/privacy_scan.py`) and a credential-scan gate (`tests/credential_gate.py`, detect-secrets with default filters and with all default filters disabled, each against a reviewed baseline). They check what those tools detect. They are not a claim of a complete secret or privacy audit.
