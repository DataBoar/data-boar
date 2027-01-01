# Object storage local proof: MinIO and Garage (issue #2519)

**Date:** 2027-01-01 (operator workstation, America/Sao_Paulo). Synthetic data only.

This document is **evidence of what was run**, not a legal conclusion.

## Products under test

| Field | MinIO | Garage |
| ----- | ----- | ------ |
| Version | `2025-05-24T17-08-30Z` (`commit-id=ecde75f9112f`, AGPL-3.0, community edition) | `v2.1.0` |
| Image | `docker.io/bitnamilegacy/minio` | `docker.io/dxflrs/garage` |
| Digest | `sha256:451fe6858cb770cc9d0e77ba811ce287420f781c7c1b806a386f6896471a349c` | `sha256:850490b7aef237f30859c7deeae8a7c99121cccbdf13dc57d6d10ae6e3e3694d` |
| TLS | Own certificate in the server | Caddy in front of it |

The MinIO project is archived, and its own images and binaries are no longer served. This image is the last public build found that needs no account; it gets no security updates, so use it for tests only. AIStor, the vendor's current product, was **not** tested.

Scans ran with `uv run python main.py --config …` on Podman 5.4.2, in an unreleased branch, and the containers were removed at the end.

## Results

| Case | MinIO | Garage |
| ---- | ----- | ------ |
| HTTP with both flags, `path` and `virtual` | complete, all findings | complete, all findings |
| HTTPS with a local CA in `SSL_CERT_FILE`, `path` and `virtual` | complete, all findings | complete, all findings |
| HTTPS without that CA | `unreachable` | `unreachable` |
| Names with space, `+`, accent, `%41`, `&=`, `'()!*`, `:;,@$`, emoji; ZIP; empty object | read | read |
| Listing in more than one page | 2303 of 2303 objects read | 2 pages read |
| Bucket name with dots (`path`), empty bucket | complete | not run |
| `http://` without one or both flags | `config_error` | `config_error` |
| `http://` to a public address or to `169.254.169.254` | `scope_violation` | `scope_violation` |
| `https://` to loopback without `allow_private_networks` | `scope_violation` | `scope_violation` |
| Wrong secret or unknown key ID | `auth_failed` | `permission_denied` (Garage answers `AccessDenied`) |
| User that may not list | `permission_denied` | `permission_denied` |
| User that may list and not read | partial, `download_failed` for each object | not run |
| Bucket that does not exist | `not_found` | `not_found` |
| Wrong `region` | read (this MinIO accepts any) | `config_error` |

The secret did not appear in the logs nor in the SQLite database.

## Defects found and fixed

All of them concern objects stored with a `Content-Encoding`:

- A `gzip` object was never read (`size_mismatch`): its decoded size was compared with the stored size.
- One object labelled `gzip` with other content ended the whole target.
- An object with an encoding the client does not know could be scanned in compressed form and counted as read.

Now `gzip` and `deflate` objects are decoded within `max_object_bytes`, and what cannot be decoded in full is an `extract_failed` of that object only. The fix was repeated against the same MinIO. Tests: `tests/test_object_storage_content_encoding.py`.

## Not proven

AIStor, Cloudflare R2, distributed or multi-node servers, session tokens, throttling, multipart or large objects, performance.
