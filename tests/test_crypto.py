import pytest

from gafibot.security.crypto import CIPHER_PREFIX, DataCipher, DataCipherError


TEST_KEY = "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
WRONG_KEY = "MTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTE="


def test_cipher_round_trips_utf8_text():
    cipher = DataCipher(TEST_KEY)
    encrypted = cipher.encrypt("Olá, GafiBot! 🔐")

    assert encrypted.startswith(CIPHER_PREFIX)
    assert "GafiBot" not in encrypted
    assert cipher.decrypt(encrypted) == "Olá, GafiBot! 🔐"


def test_cipher_preserves_legacy_plaintext_until_migration():
    cipher = DataCipher(TEST_KEY)

    assert cipher.decrypt("legacy value") == "legacy value"
    encrypted = cipher.encrypt("legacy value")
    assert cipher.decrypt(encrypted) == "legacy value"


def test_cipher_rejects_wrong_keys_and_tampered_values():
    encrypted = DataCipher(TEST_KEY).encrypt("secret")

    with pytest.raises(DataCipherError):
        DataCipher(WRONG_KEY).decrypt(encrypted)

    tampered = encrypted[:-2] + "xx"
    with pytest.raises(DataCipherError):
        DataCipher(TEST_KEY).decrypt(tampered)


def test_cipher_rejects_invalid_keys():
    with pytest.raises(ValueError, match="valid Fernet key"):
        DataCipher("not-a-valid-key")
