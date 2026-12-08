"""
    .. module:: ccai.timetravelserver.persistence.control_credential_protection
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Encryption at rest of the per-process remote control credential (MYT-288,
               decision D78).

    Every registered process stores the credential the server presents to its remote control
    server (``RegisteredProcess.control_credential``, the pod's ``instance_credential``).  Anyone
    who can read the database could otherwise use those credentials to drive every registered
    pod, so they are stored encrypted with an authenticated cipher (``cryptography`` Fernet:
    AES-128-CBC with an HMAC-SHA256 tag; a changed or foreign ciphertext is refused).

    Secure by default (decision D2): the server does not start unless the key setting
    ``TIMETRAVEL_CONTROL_CREDENTIAL_KEY`` is configured or plaintext storage is allowed
    explicitly with ``allow_plaintext_control_credentials``
    (``TIMETRAVEL_ALLOW_PLAINTEXT_CONTROL_CREDENTIALS``); see
    :func:`establish_control_credential_protection`, which the service entry point calls at
    startup.

    The key setting is one or more Fernet keys separated by commas.  The first key encrypts; every
    key decrypts, so a key is rotated by putting the new key first and keeping the old one until
    the next startup has re-encrypted the stored credentials with the new key.  A key is made
    with ``python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"``.

    Stored values: an encrypted credential is stored as ``enc:v1:<fernet token>``; any other
    value is a plaintext credential written before encryption existed (or with the plaintext
    opt-out).  Plaintext values are still read, and the startup pass re-encrypts them as soon as a
    key is configured; the schema migration does not need the key, so ``alembic upgrade`` works
    without any server configuration.

    The credential is never logged and never part of an error message.
"""

import logging
import os
import threading

from typing import Any, Callable, List, Optional

from ccai.errors.exceptions import ConfigurationError


logger = logging.getLogger(__name__)

# The server secret that holds the key(s); read from the environment so that it is never stored
# in the database it protects (and never shown by the server configuration API).
CONTROL_CREDENTIAL_KEY_VARIABLE = "TIMETRAVEL_CONTROL_CREDENTIAL_KEY"

# The explicit opt-out (decision D2): a server configuration key, overridden by the environment
# variable so that a server can be started without a key before any configuration is stored.
ALLOW_PLAINTEXT_SETTING = "allow_plaintext_control_credentials"
ALLOW_PLAINTEXT_VARIABLE = "TIMETRAVEL_ALLOW_PLAINTEXT_CONTROL_CREDENTIALS"

ENCRYPTED_PREFIX = "enc:v1:"


class ControlCredentialCipher:
    """
        Encrypts and decrypts control credentials with one or more Fernet keys; the first key
        encrypts, every key decrypts.
    """

    def __init__(self, keys: List[str]):
        """
            :param keys: The Fernet keys (url-safe base64 of 32 bytes), primary first.

            :raises ConfigurationError: When there is no key or a key is not a Fernet key.
        """
        # Imported here so that the models (and ``alembic upgrade``) do not need the package.
        from cryptography.fernet import Fernet, MultiFernet

        if len(keys) == 0:
            raise ConfigurationError("{} names no key.".format(CONTROL_CREDENTIAL_KEY_VARIABLE))

        fernets = []
        for index, key in enumerate(keys):
            try:
                fernets.append(Fernet(key.encode("ascii")))
            except (ValueError, UnicodeEncodeError):
                # The key itself is never part of the message.
                err_msg_lines = [
                    "Key {} of {} is not a Fernet key (url-safe base64 of 32 bytes).".format(
                        index + 1, CONTROL_CREDENTIAL_KEY_VARIABLE),
                    "Make one with: python -c \"from cryptography.fernet import Fernet; "
                    "print(Fernet.generate_key().decode())\"",
                ]
                err_msg = os.linesep.join(err_msg_lines)
                raise ConfigurationError(err_msg) from None

        self._multi = MultiFernet(fernets)
        self._key_count = len(fernets)
        return

    @classmethod
    def from_setting(cls, value: str) -> "ControlCredentialCipher":
        """
            The cipher for a ``TIMETRAVEL_CONTROL_CREDENTIAL_KEY`` value: keys separated by commas.

            :raises ConfigurationError: When the value names no usable key.
        """
        keys = [part.strip() for part in value.split(",") if part.strip()]
        rtnval = cls(keys)
        return rtnval

    @property
    def has_retired_keys(self) -> bool:
        """
            Whether keys other than the primary one are configured (a rotation is in progress).
        """
        rtnval = self._key_count > 1
        return rtnval

    def encrypt(self, plaintext: str) -> str:
        """
            The stored form of a credential: ``enc:v1:<fernet token>`` under the primary key.
        """
        token = self._multi.encrypt(plaintext.encode("utf-8"))
        rtnval = ENCRYPTED_PREFIX + token.decode("ascii")
        return rtnval

    def decrypt(self, stored: str) -> str:
        """
            The credential of an encrypted stored value.

            :raises ConfigurationError: When no configured key decrypts the value (a wrong or
                                        missing key, or a value that was changed).
        """
        from cryptography.fernet import InvalidToken

        token = stored[len(ENCRYPTED_PREFIX):].encode("ascii")
        try:
            rtnval = self._multi.decrypt(token).decode("utf-8")
        except InvalidToken:
            err_msg_lines = [
                "A stored control credential can not be decrypted with the keys of {}.".format(
                    CONTROL_CREDENTIAL_KEY_VARIABLE),
                "It was encrypted with a key that is no longer configured, or it was changed.",
                "Configure the key it was encrypted with (keys are separated by commas; the first one encrypts).",
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise ConfigurationError(err_msg) from None
        return rtnval


_cipher_lock = threading.Lock()
_active_cipher: Optional[ControlCredentialCipher] = None


def configure_control_credential_cipher(cipher: Optional[ControlCredentialCipher]) -> None:
    """
        Set the cipher that :func:`protect_control_credential` and
        :func:`reveal_control_credential` use; ``None`` stores credentials in plaintext.

        The service entry point configures it through
        :func:`establish_control_credential_protection`; tests call this directly.
    """
    global _active_cipher
    with _cipher_lock:
        _active_cipher = cipher
    return


def get_control_credential_cipher() -> Optional[ControlCredentialCipher]:
    """
        The configured cipher, or ``None`` when credentials are stored in plaintext.
    """
    with _cipher_lock:
        rtnval = _active_cipher
    return rtnval


def is_encrypted_control_credential(stored: Optional[str]) -> bool:
    """
        Whether a stored value is an encrypted credential.
    """
    rtnval = stored is not None and stored.startswith(ENCRYPTED_PREFIX)
    return rtnval


def protect_control_credential(plaintext: Optional[str]) -> Optional[str]:
    """
        The value to store for a credential: encrypted with the configured cipher, or the
        plaintext when no cipher is configured (plaintext opt-out).
    """
    rtnval = plaintext
    if plaintext is not None:
        cipher = get_control_credential_cipher()
        if cipher is not None:
            rtnval = cipher.encrypt(plaintext)
    return rtnval


def reveal_control_credential(stored: Optional[str]) -> Optional[str]:
    """
        The credential of a stored value; a plaintext value (stored before encryption existed or
        with the plaintext opt-out) is returned as is.

        :raises ConfigurationError: When the value is encrypted and no cipher is configured or
                                    no configured key decrypts it.
    """
    rtnval = stored
    if is_encrypted_control_credential(stored):
        cipher = get_control_credential_cipher()
        if cipher is None:
            err_msg_lines = [
                "A stored control credential is encrypted but {} is not configured.".format(
                    CONTROL_CREDENTIAL_KEY_VARIABLE),
                "Configure the key it was encrypted with.",
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise ConfigurationError(err_msg)
        rtnval = cipher.decrypt(stored)
    return rtnval


def parse_bool_setting(value: Optional[str]) -> Optional[bool]:
    """
        A boolean environment setting: ``true``/``1``/``yes`` or ``false``/``0``/``no`` (case
        ignored); ``None`` for an unset or empty variable.

        :raises ConfigurationError: For any other value.
    """
    rtnval = None
    if value is not None and value.strip() != "":
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes"):
            rtnval = True
        elif lowered in ("false", "0", "no"):
            rtnval = False
        else:
            raise ConfigurationError("{} must be true or false.".format(ALLOW_PLAINTEXT_VARIABLE))
    return rtnval


def establish_control_credential_protection(session_factory: Callable[[], Any], *, key: Optional[str],
                                            allow_plaintext: bool) -> Optional[ControlCredentialCipher]:
    """
        Configure how control credentials are stored, at server startup (decision D78/D2).

        * With a key: every stored credential is checked to decrypt with the configured keys,
          plaintext credentials stored before 1.5.0 (or under the opt-out) are encrypted, and
          during a key rotation every credential is re-encrypted with the primary key.  Then the
          cipher is configured.
        * Without a key but with the explicit opt-out: credentials are stored in plaintext.  A
          database that already holds encrypted credentials is refused, since they could not be
          read.
        * Without either: ConfigurationError naming the key setting and the opt-out.

        :param session_factory: Creates a database session.
        :param key: The value of ``TIMETRAVEL_CONTROL_CREDENTIAL_KEY``, or ``None``/empty.
        :param allow_plaintext: The opt-out ``allow_plaintext_control_credentials``.

        :returns: The configured cipher, or ``None`` with the plaintext opt-out.

        :raises ConfigurationError: When neither a key nor the opt-out is configured, the key is
                                    not usable, or stored credentials can not be read with it.
    """
    from ccai.timetravelserver.persistence.models import RegisteredProcess

    cipher = None
    if key is not None and key.strip() != "":
        cipher = ControlCredentialCipher.from_setting(key)
    elif not allow_plaintext:
        err_msg_lines = [
            "No key is configured for encrypting the stored remote control credentials.",
            "Set {} to a Fernet key (make one with: python -c \"from cryptography.fernet import Fernet; "
            "print(Fernet.generate_key().decode())\"),".format(CONTROL_CREDENTIAL_KEY_VARIABLE),
            "or store them in plaintext explicitly with the server setting {} (or the environment "
            "variable {}=true).".format(ALLOW_PLAINTEXT_SETTING, ALLOW_PLAINTEXT_VARIABLE),
        ]
        err_msg = os.linesep.join(err_msg_lines)
        raise ConfigurationError(err_msg)

    session = session_factory()
    try:
        processes = session.query(RegisteredProcess).filter(
            RegisteredProcess.stored_control_credential.isnot(None)).all()

        encrypted_count = 0
        for process in processes:
            stored = process.stored_control_credential
            if cipher is None:
                if is_encrypted_control_credential(stored):
                    err_msg_lines = [
                        "The database holds encrypted remote control credentials, but {} is not configured.".format(
                            CONTROL_CREDENTIAL_KEY_VARIABLE),
                        "Configure the key they were encrypted with; {} alone can not read them.".format(
                            ALLOW_PLAINTEXT_SETTING),
                    ]
                    err_msg = os.linesep.join(err_msg_lines)
                    raise ConfigurationError(err_msg)
            elif is_encrypted_control_credential(stored):
                # Decrypting proves the configured keys can read it (ConfigurationError otherwise).
                plaintext = cipher.decrypt(stored)
                if cipher.has_retired_keys:
                    process.stored_control_credential = cipher.encrypt(plaintext)
                    encrypted_count += 1
            else:
                process.stored_control_credential = cipher.encrypt(stored)
                encrypted_count += 1

        session.commit()
    finally:
        session.close()

    if cipher is None:
        logger.warning("Remote control credentials are stored in plaintext (%s is set).", ALLOW_PLAINTEXT_SETTING)
    elif encrypted_count > 0:
        logger.info("Encrypted %d stored remote control credential(s) with the primary key.", encrypted_count)

    configure_control_credential_cipher(cipher)
    return cipher
