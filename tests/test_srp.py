"""Check our SRP maths against pycognito (independent implementation) and the traffic shape seen in the Halo app."""

from __future__ import annotations

import datetime
from unittest.mock import MagicMock

import pytest

from custom_components.ideal_halo.const import COGNITO_USER_POOL_ID
from custom_components.ideal_halo.srp import K, N, N_HEX, SrpClient, cognito_timestamp

pycognito_srp = pytest.importorskip("pycognito.aws_srp")

# Arbitrary but valid server values; no real handshake data is kept in the repo.
SERVER_USER_ID = "00000000-0000-4000-8000-000000000001"
SERVER_SALT = "00112233445566778899aabbccddeeff"
SERVER_SRP_B = f"{pow(2, 0x1234567890ABCDEF1234567890ABCDEF, N):x}"


def _reference(password: str, small_a: int):
    ref = pycognito_srp.AWSSRP(
        username="user@example.com",
        password=password,
        pool_id=COGNITO_USER_POOL_ID,
        client_id="unused",
        client=MagicMock(),
    )
    ref.small_a_value = small_a
    ref.large_a_value = pow(ref.val_g, small_a, ref.big_n)
    return ref


def test_group_parameters_match_reference():
    assert N_HEX == pycognito_srp.N_HEX
    assert K == pycognito_srp.hex_to_long(
        pycognito_srp.hex_hash("00" + pycognito_srp.N_HEX + "0" + pycognito_srp.G_HEX)
    )


@pytest.mark.parametrize("small_a", [3, 2**200 + 12345, 2**1023 + 98765])
def test_password_key_matches_reference_for_captured_challenge(small_a):
    ref = _reference("correct horse battery staple", small_a)
    ours = SrpClient(COGNITO_USER_POOL_ID, "user@example.com", "correct horse battery staple", small_a)

    assert ours.srp_a_hex == f"{ref.large_a_value:x}"
    assert ours.password_key(SERVER_USER_ID, SERVER_SRP_B, SERVER_SALT) == (
        ref.get_password_authentication_key(
            SERVER_USER_ID, "correct horse battery staple", int(SERVER_SRP_B, 16), SERVER_SALT
        )
    )


def test_timestamp_matches_captured_format():
    now = datetime.datetime(2026, 12, 3, 6, 24, 49, tzinfo=datetime.timezone.utc)
    assert cognito_timestamp(now) == "Thu Dec 3 06:24:49 UTC 2026"
    assert cognito_timestamp(now) == pycognito_srp.AWSSRP.get_cognito_formatted_timestamp(now)


def test_challenge_response_has_captured_shape():
    client = SrpClient(COGNITO_USER_POOL_ID, "user@example.com", "pw", small_a=7)
    response = client.process_challenge(
        {
            "SALT": SERVER_SALT,
            "SRP_B": SERVER_SRP_B,
            "SECRET_BLOCK": "AAAA",
            "USERNAME": SERVER_USER_ID,
            "USER_ID_FOR_SRP": SERVER_USER_ID,
        }
    )
    assert set(response) == {
        "USERNAME",
        "PASSWORD_CLAIM_SECRET_BLOCK",
        "TIMESTAMP",
        "PASSWORD_CLAIM_SIGNATURE",
    }
    assert response["USERNAME"] == SERVER_USER_ID
    assert len(response["PASSWORD_CLAIM_SIGNATURE"]) == 44  # base64 of 32 bytes, as captured


def test_rejects_b_multiple_of_n():
    client = SrpClient(COGNITO_USER_POOL_ID, "u", "p", small_a=5)
    with pytest.raises(ValueError):
        client.password_key("id", f"{N:x}", SERVER_SALT)
