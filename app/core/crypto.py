import base64
import hashlib

from cryptography.fernet import Fernet


class SecretCipher:
    def __init__(self, encryption_key: str) -> None:
        digest = hashlib.sha256(encryption_key.encode("utf-8")).digest()
        self.fernet = Fernet(base64.urlsafe_b64encode(digest))

    def encrypt(self, value: str) -> str:
        return self.fernet.encrypt(value.encode("utf-8")).decode("ascii")

    def decrypt(self, value: str) -> str:
        return self.fernet.decrypt(value.encode("ascii")).decode("utf-8")
