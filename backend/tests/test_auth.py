import time

import pytest

import auth


def test_jwt_round_trip_and_expiration():
    token = auth._create_jwt({"sub": "person@example.com", "exp": time.time() + 60})
    assert auth._decode_jwt(token)["sub"] == "person@example.com"

    expired = auth._create_jwt({"sub": "person@example.com", "exp": time.time() - 1})
    with pytest.raises(ValueError):
        auth._decode_jwt(expired)


def test_password_hash_verifies_and_is_salted():
    first = auth._hash_password("a-strong-test-password")
    second = auth._hash_password("a-strong-test-password")
    assert first != second
    assert auth._verify_password("a-strong-test-password", first)
    assert not auth._verify_password("incorrect-password", first)
