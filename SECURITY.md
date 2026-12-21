# Security Policy

## Supported Versions

Security fixes are released for the latest minor release series of `trishul-smi`:

| Version | Supported |
| ------- | --------- |
| 0.6.x   | Yes       |
| < 0.6   | No        |

## Reporting a Vulnerability

Please **do not** report security vulnerabilities through public GitHub issues.

Instead, report them privately using GitHub's Private Vulnerability Reporting feature:

- https://github.com/tosumitdhaka/trishul-smi/security/advisories/new

Include as much of the following information as possible to help us reproduce and triage the issue quickly:

- The affected `trishul-smi` version and Python version
- A description of the vulnerability and its potential impact
- Minimal reproduction steps or a proof-of-concept input (e.g., crafted MIB, ZIP archive, or URL)
- Any suggested mitigation or patch, if available

## Response Timeline

- **Acknowledgment:** Within 72 hours of receiving a report
- **Assessment & Plan:** Within 7 days, including severity assessment and expected fix timeline
- **Fix & Disclosure:** Coordinated disclosure once a patched release is published on PyPI

Thank you for helping keep `trishul-smi` and its users safe.

## Hardening Measures

- **SSRF & DNS rebinding protection (`HttpReader`)**: URLs and redirect hops are validated against private/loopback/link-local IP ranges using a single DNS resolution, and the validated IP is pinned on the outbound request while preserving the `Host` header and TLS SNI (`sni_hostname`).
- **TOCTOU-safe file validation (`validate_mib`)**: Input files are opened once with `os.open(..., O_NONBLOCK)`, checked with `os.fstat(fd)` for regular-file type, and read with a bounded `max_mib_size + 1` cap.
- **Symlink containment (`_locate_local_source_path`)**: Both recorded source paths and fallback stem matches must resolve inside the configured local `--mib-dir` roots before being read or modified by `tsmi lint --fix`.

