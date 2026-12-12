from django.contrib.auth.hashers import BCryptSHA256PasswordHasher


class BookMyLookBCryptHasher(BCryptSHA256PasswordHasher):
    """BCrypt-SHA256 password hasher pinned to work factor 12."""

    rounds = 12
