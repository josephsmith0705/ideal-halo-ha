"""Pure-Python AWS Cognito SRP (USER_SRP_AUTH) client, no boto3 required."""

from __future__ import annotations

import base64
import datetime
import hashlib
import hmac
import secrets

# 3072-bit group from RFC 5054, as used by amazon-cognito-identity-js.
N_HEX = (
    "FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD1"
    "29024E088A67CC74020BBEA63B139B22514A08798E3404DD"
    "EF9519B3CD3A431B302B0A6DF25F14374FE1356D6D51C245"
    "E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7ED"
    "EE386BFB5A899FA5AE9F24117C4B1FE649286651ECE45B3D"
    "C2007CB8A163BF0598DA48361C55D39A69163FA8FD24CF5F"
    "83655D23DCA3AD961C62F356208552BB9ED529077096966D"
    "670C354E4ABC9804F1746C08CA18217C32905E462E36CE3B"
    "E39E772C180E86039B2783A2EC07A28FB5C55DF06F4C52C9"
    "DE2BCBF6955817183995497CEA956AE515D2261898FA0510"
    "15728E5A8AAAC42DAD33170D04507A33A85521ABDF1CBA64"
    "ECFB850458DBEF0A8AEA71575D060C7DB3970F85A6E1E4C7"
    "ABF5AE8CDB0933D71E8C94E04A25619DCEE3D2261AD2EE6B"
    "F12FFA06D98A0864D87602733EC86A64521F2B18177B200C"
    "BBE117577A615D6C770988C0BAD946E208E24FA074E5AB31"
    "43DB5BFCE0FD108E4B82D120A93AD2CAFFFFFFFFFFFFFFFF"
)
G_HEX = "2"
INFO_BITS = b"Caldera Derived Key"

N = int(N_HEX, 16)
G = int(G_HEX, 16)

_WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def pad_hex(value: int | str) -> str:
    """Hex-encode with the sign-padding Cognito applies before hashing."""
    h = value if isinstance(value, str) else f"{value:x}"
    if len(h) % 2 == 1:
        h = "0" + h
    elif h[0] in "89abcdefABCDEF":
        h = "00" + h
    return h


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hex_hash(hex_string: str) -> str:
    return _sha256_hex(bytes.fromhex(hex_string))


K = int(_hex_hash("00" + N_HEX + "0" + G_HEX), 16)


def calculate_u(large_a: int, large_b: int) -> int:
    return int(_hex_hash(pad_hex(large_a) + pad_hex(large_b)), 16)


def compute_hkdf(ikm: bytes, salt: bytes) -> bytes:
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    return hmac.new(prk, INFO_BITS + b"\x01", hashlib.sha256).digest()[:16]


def cognito_timestamp(now: datetime.datetime) -> str:
    """Format like 'Thu Dec 3 06:24:49 UTC 2026' (day not zero-padded)."""
    return (
        f"{_WEEKDAYS[now.weekday()]} {_MONTHS[now.month - 1]} {now.day:d} "
        f"{now.hour:02d}:{now.minute:02d}:{now.second:02d} UTC {now.year:d}"
    )


class SrpClient:
    """Client side of Cognito's SRP handshake for one login attempt."""

    def __init__(
        self,
        pool_id: str,
        username: str,
        password: str,
        small_a: int | None = None,
    ) -> None:
        self._pool_name = pool_id.split("_", 1)[1]
        self.username = username
        self._password = password
        self._small_a = small_a if small_a is not None else secrets.randbits(1024) % N
        self.large_a = pow(G, self._small_a, N)
        if self.large_a % N == 0:
            raise ValueError("Safety check for A failed")

    @property
    def srp_a_hex(self) -> str:
        return f"{self.large_a:x}"

    def password_key(self, user_id_for_srp: str, srp_b_hex: str, salt_hex: str) -> bytes:
        large_b = int(srp_b_hex, 16)
        if large_b % N == 0:
            raise ValueError("Safety check for B failed")
        u = calculate_u(self.large_a, large_b)
        if u == 0:
            raise ValueError("U cannot be zero")

        identity = f"{self._pool_name}{user_id_for_srp}:{self._password}".encode()
        x = int(_hex_hash(pad_hex(salt_hex) + _sha256_hex(identity)), 16)
        s = pow(large_b - K * pow(G, x, N), self._small_a + u * x, N)
        return compute_hkdf(bytes.fromhex(pad_hex(s)), bytes.fromhex(pad_hex(u)))

    def process_challenge(
        self,
        challenge_parameters: dict[str, str],
        now: datetime.datetime | None = None,
    ) -> dict[str, str]:
        """Build the ChallengeResponses for RespondToAuthChallenge (PASSWORD_VERIFIER)."""
        user_id = challenge_parameters["USER_ID_FOR_SRP"]
        secret_block = challenge_parameters["SECRET_BLOCK"]
        timestamp = cognito_timestamp(now or datetime.datetime.now(datetime.timezone.utc))

        key = self.password_key(user_id, challenge_parameters["SRP_B"], challenge_parameters["SALT"])
        message = (
            self._pool_name.encode()
            + user_id.encode()
            + base64.b64decode(secret_block)
            + timestamp.encode()
        )
        signature = base64.b64encode(hmac.new(key, message, hashlib.sha256).digest()).decode()
        return {
            "USERNAME": challenge_parameters.get("USERNAME", self.username),
            "PASSWORD_CLAIM_SECRET_BLOCK": secret_block,
            "TIMESTAMP": timestamp,
            "PASSWORD_CLAIM_SIGNATURE": signature,
        }
