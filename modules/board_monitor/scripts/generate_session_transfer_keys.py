"""Generate RSA keys used for encrypted seller-session transfer.

Keep the private key secret. Store SESSION_TRANSFER_PRIVATE_KEY_B64 only in the host's
environment settings. The public key is safe to share with users.
"""
from __future__ import annotations

import base64
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


def main() -> None:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    private_path = Path("board_monitor_transfer_private.pem")
    public_path = Path("board_monitor_transfer_public.pem")
    private_path.write_bytes(private_pem)
    public_path.write_bytes(public_pem)
    try:
        private_path.chmod(0o600)
    except OSError:
        pass
    encoded = base64.urlsafe_b64encode(private_pem).decode("ascii").rstrip("=")
    print("Set this secret in the hosting environment (never share it):")
    print("SESSION_TRANSFER_PRIVATE_KEY_B64=" + encoded)
    print("\nPublic key file (safe to share):", public_path.resolve())
    print("Private key file (keep offline and secure):", private_path.resolve())


if __name__ == "__main__":
    main()
