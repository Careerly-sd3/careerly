"""Start and verify a fresh, TLS-only loopback MySQL instance for tests."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import time

import mysql.connector


ROOT = Path(__file__).resolve().parents[1]


def run(args):
    # Never echo commands, credentials, generated keys, or raw subprocess errors.
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=90)


@contextmanager
def verified_admin(options, identity):
    with mysql.connector.connect(**options) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT @@server_uuid")
            if cursor.fetchone() != (identity,):
                raise RuntimeError("Temporary MySQL server UUID mismatch")
        yield connection


def initial_table_definitions():
    migration = (ROOT / "database/migrations/001_initial_schema.sql").read_text(encoding="utf-8")
    # The released migration contains a production USE statement.
    definitions = re.findall(r"^CREATE TABLE .*?;", migration, re.M | re.S)
    if len(definitions) != 6:
        raise RuntimeError("Unexpected initial schema definitions")
    return definitions


@contextmanager
def disposable_server(mysqld, openssl):
    # The new, uniquely named datadir is positive evidence of disposability.
    with tempfile.TemporaryDirectory(prefix='careerly-orm-disposable-') as directory:
        folder = Path(directory)
        data = folder / 'data'
        server_args = [str(mysqld), "--no-defaults", f"--basedir={mysqld.parent.parent}",
                       f"--datadir={data}"]
        run([*server_args, "--initialize-insecure"])
        identity = re.search(r"^server-uuid=(.+)$", (data / "auto.cnf").read_text(), re.M)
        if identity is None:
            raise RuntimeError("Temporary MySQL server UUID missing")
        identity = identity[1].strip()

        run([str(openssl), "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
             "-subj", "/CN=Careerly disposable CA",
             "-addext", "basicConstraints=critical,CA:TRUE",
             "-addext", "keyUsage=critical,keyCertSign,cRLSign",
             "-keyout", str(folder / "ca.key"), "-out", str(folder / "ca.pem")])
        run([str(openssl), "req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=localhost",
             "-keyout", str(folder / "server.key"), "-out", str(folder / "server.csr")])
        extensions = folder / "extensions.cnf"
        extensions.write_text(
            "subjectAltName=DNS:localhost,IP:127.0.0.1\n"
            "basicConstraints=critical,CA:FALSE\n"
            "extendedKeyUsage=serverAuth\n"
            "keyUsage=critical,digitalSignature,keyEncipherment\n",
            encoding="ascii",
        )
        run([str(openssl), "x509", "-req", "-in", str(folder / "server.csr"),
             "-CA", str(folder / "ca.pem"), "-CAkey", str(folder / "ca.key"), "-CAcreateserial",
             "-days", "1", "-extfile", str(extensions), "-out", str(folder / "server.pem")])
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0))
            port = reservation.getsockname()[1]
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        process = subprocess.Popen(
            [*server_args, "--bind-address=127.0.0.1", f"--port={port}", "--mysqlx=OFF",
             "--skip-log-bin", "--require-secure-transport=ON", f"--ssl-ca={folder / 'ca.pem'}",
             f"--ssl-cert={folder / 'server.pem'}", f"--ssl-key={folder / 'server.key'}",
             f"--log-error={folder / 'server.log'}"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags,
        )
        options = None
        try:
            deadline = time.monotonic() + 30
            while True:
                if process.poll() is not None:
                    raise RuntimeError('Temporary server stopped')
                try:
                    with socket.create_connection(('127.0.0.1', port), timeout=1):
                        break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError('Temporary server startup')
                    time.sleep(0.25)
            # No dotenv; root exists only in our new isolated datadir. Strict TLS
            # and UUID matching prevent any accidental use of another server.
            options = dict(host='127.0.0.1', port=port, user='root', password='', use_pure=True,
                           ssl_ca=str(folder/'ca.pem'), ssl_verify_cert=True,
                           ssl_verify_identity=True, ssl_disabled=False,
                           tls_versions=["TLSv1.2", "TLSv1.3"], connection_timeout=5)
            yield options, identity
        finally:
            if process.poll() is None:
                # Windows mysqld uses a supervising process. Graceful SQL shutdown
                # stops its child as well, unlike terminating only the supervisor.
                try:
                    if options is None:
                        raise RuntimeError("Temporary server did not reach readiness")
                    with verified_admin(options, identity) as admin:
                        with admin.cursor() as shutdown_cursor:
                            shutdown_cursor.execute('SHUTDOWN')
                except (mysql.connector.Error, RuntimeError):
                    pass
                try:
                    process.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    if os.name == 'nt':
                        subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
                    else:
                        process.terminate()
                    process.wait(timeout=10)
                # Allow Windows to release asynchronous file handles.
                time.sleep(1)
