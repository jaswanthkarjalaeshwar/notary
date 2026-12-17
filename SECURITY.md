# Security policy

Please report vulnerabilities through GitHub private vulnerability reporting on this repository ("Report a vulnerability" under the Security tab). Do not open a public issue for security problems.

In scope: anything that lets analysed content cause notary to execute code, read files outside the repository, leak secrets into reports, write outside the requested output paths, or produce a verified status or ready decision without the evidence the rules require.

notary's design and its known limits are described in `docs/security/threat-model.md`. Supported version: the latest release.
