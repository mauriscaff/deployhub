from app.core.crypto import SecretCipher


def test_secret_cipher_roundtrip() -> None:
    cipher = SecretCipher("dev-only-change-me-32-byte-key!!")

    encrypted = cipher.encrypt("super-secret")

    assert encrypted != "super-secret"
    assert cipher.decrypt(encrypted) == "super-secret"
