"""JWT validator for JumpCloud RS256 access tokens."""

from __future__ import annotations

from jose import JWTError, jwt

from open_agent_tag.api.auth.jwks import JWKSCache


class JWTValidator:
    """Validates JumpCloud JWT access tokens using RS256 + JWKS.

    Verifies:
    - RS256 signature against JumpCloud's public JWKS keys
    - ``iss`` claim matches the configured issuer
    - ``aud`` claim matches the configured audience
    - ``exp`` claim (token not expired)
    - ``sub`` claim is present
    """

    def __init__(
        self,
        jwks_cache: JWKSCache,
        issuer: str = "https://oauth.id.jumpcloud.com/",
        audience: str = "open-agent-tag-api",
    ):
        self.jwks_cache = jwks_cache
        self.issuer = issuer
        self.audience = audience

    async def validate(self, token: str) -> dict:
        """Validate a JWT access token and return its verified claims.

        Args:
            token: The raw JWT string from the ``Authorization: Bearer`` header.

        Returns:
            dict of verified claims: ``sub``, ``email``, ``name``, ``groups``, etc.

        Raises:
            JWTError: if the token is invalid, expired, has wrong audience/issuer,
                      or is missing required claims.
            KeyError: if the key ID (kid) is not found in JWKS even after refresh.
        """
        # Step 1: Decode the header (no signature check) to extract kid
        try:
            unverified_header = jwt.get_unverified_header(token)
        except JWTError as exc:
            raise JWTError(f"Failed to decode token header: {exc}") from exc

        kid = unverified_header.get("kid")
        if not kid:
            raise JWTError("Token header is missing 'kid'")

        # Step 2: Retrieve the matching public key from the JWKS cache
        key = await self.jwks_cache.get_key(kid)

        # Step 3: Verify signature + all standard claims
        payload = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            audience=self.audience,
            issuer=self.issuer,
            options={
                "verify_exp": True,
                "verify_aud": True,
                "verify_iss": True,
                "verify_sub": True,
            },
        )

        # Step 4: Ensure sub is non-empty (jose only checks it exists for verify_sub)
        if not payload.get("sub"):
            raise JWTError("Token is missing a non-empty 'sub' claim")

        return payload
