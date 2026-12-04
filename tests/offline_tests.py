"""Run the legacy unittest suite with synthetic settings and network blocked."""
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch


@contextmanager
def safe_test_environment(*, offline):
    def blocked(*args, **kwargs):
        raise AssertionError("Offline tests cannot open network connections")

    config_prefixes = ("MYSQL_", "GOOGLE_", "GEMINI_", "AI_")
    environment = {
        name: "" for name in os.environ if name.upper().startswith(config_prefixes)
    }
    environment.update(SECRET_KEY="synthetic-test-key", SECURE_COOKIES="1",
                       PYTHON_DOTENV_DISABLED="1")
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, environment))
        stack.enter_context(patch("dotenv.load_dotenv", return_value=False))
        if offline:
            for method in ("connect", "connect_ex", "sendto"):
                stack.enter_context(patch.object(socket.socket, method, blocked))
            for lookup in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr", "getnameinfo"):
                stack.enter_context(patch.object(socket, lookup, blocked))
        yield


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with safe_test_environment(offline=True):
        result = unittest.TextTestRunner(verbosity=1).run(
            unittest.defaultTestLoader.discover("tests")
        )
    raise SystemExit(not result.wasSuccessful())
