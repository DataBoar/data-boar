"""Language-neutral Plugin SDK helpers (#865 / #1116)."""

from core.sdk.metadata_projection import (
    MetadataProjectionError,
    build_metadata_projection,
    is_session_token,
    new_projection_session_id,
    sdk_envelope_fields,
)
from core.sdk.mutual_attestation import (
    AttestationPayload,
    MeshRole,
    SafeHoldReason,
    generate_keypair,
    make_challenge,
    make_response,
    new_nonce,
    run_mutual_handshake,
    trust_is_acceptable_for_guest,
    verify_response,
)

__all__ = [
    "MetadataProjectionError",
    "build_metadata_projection",
    "is_session_token",
    "new_projection_session_id",
    "sdk_envelope_fields",
    "AttestationPayload",
    "MeshRole",
    "SafeHoldReason",
    "generate_keypair",
    "make_challenge",
    "make_response",
    "new_nonce",
    "run_mutual_handshake",
    "trust_is_acceptable_for_guest",
    "verify_response",
]
