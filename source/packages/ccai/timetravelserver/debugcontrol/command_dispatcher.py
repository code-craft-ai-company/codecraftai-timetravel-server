import json
import socket
from typing import Any, Dict, Optional


class CommandError(Exception):
    """Raised when a remote command returns an error status."""
    pass


class CommandTimeoutError(Exception):
    """Raised when a command times out."""
    pass


class CommandDispatcher:
    """
        Sends one remote control command to a pod (pod spec F5.1): a JSON line
        ``{"command", "params", "token"}`` answered by ``{"status": "ok", "data": {...}}`` or
        ``{"status": "error", "message": "..."}``.
    """

    def __init__(self, credential_token: Optional[str] = None, timeout_seconds: float = 10.0):
        """
            :param credential_token: The token sent to a process that has no control credential of
                                     its own (processes registered before per-process control
                                     credentials existed).  Processes registered with an
                                     ``instance_credential`` are always sent that credential:
                                     callers pass ``token=process.control_credential``, which
                                     decrypts the stored (encrypted) credential.  The token is
                                     never logged or put in an error message.
            :param timeout_seconds: The connect and read timeout of one command.
        """
        self.credential_token = credential_token
        self.timeout_seconds = timeout_seconds

    def dispatch(self, remote_address: str, command: str, params: Optional[Dict[str, Any]] = None,
                 *, token: Optional[str] = None) -> Dict[str, Any]:
        """
            Send a command and return the ``data`` object of an ``ok`` response.

            :param remote_address: The pod's remote control address, ``host:port``.
            :param command: The command name.
            :param params: The command parameters.
            :param token: The credential to present; defaults to the dispatcher's credential_token.

            :returns: The response's ``data`` dict.
        """
        if params is None:
            params = {}

        if token is None:
            token = self.credential_token

        try:
            host, port_str = remote_address.rsplit(":", 1)
            port = int(port_str)
        except ValueError:
            raise ValueError(f"Invalid remote address format: {remote_address}. Expected 'host:port'.")

        if host.startswith("[") and host.endswith("]"):
            host = host[1:-1]

        request = {
            "command": command,
            "params": params,
            "token": token,
        }

        request_json = json.dumps(request) + "\n"

        try:
            with socket.create_connection((host, port), timeout=self.timeout_seconds) as sock:
                # Wrap socket in makefile for line-based I/O
                with sock.makefile("rw", encoding="utf-8") as f:
                    # Write request
                    f.write(request_json)
                    f.flush()

                    # Read response
                    response_json = f.readline()

                    if not response_json:
                        raise CommandError("Connection closed without response.")

                    try:
                        response = json.loads(response_json)
                    except json.JSONDecodeError as e:
                        raise CommandError(f"Invalid JSON response: {e}")

                    if not isinstance(response, dict):
                        raise CommandError(f"Unexpected response: {response!r}")

                    if response.get("status") == "error":
                        raise CommandError(response.get("message", "Unknown remote error"))

                    if response.get("status") != "ok":
                        raise CommandError(f"Unexpected response status: {response.get('status')}")

                    data = response.get("data", {})
                    if data is None:
                        data = {}
                    return data

        except socket.timeout:
            raise CommandTimeoutError(f"Command '{command}' to {remote_address} timed out.")
        except ConnectionRefusedError:
            raise ConnectionError(f"Connection to {remote_address} refused.")
        except Exception as e:
            if isinstance(e, (CommandError, CommandTimeoutError, ConnectionError, ValueError)):
                raise e
            raise CommandError(f"Error during command dispatch: {e}")

    def close(self) -> None:
        """Close any pooled connections."""
        # Currently no connection pooling is implemented.
        pass
