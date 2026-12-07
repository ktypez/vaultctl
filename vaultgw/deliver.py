"""Raw-bytes delivery for non-HTTP consumers (``docs/gateway.md`` §7, §9).

Some consumers cannot speak HTTP: DB drivers, signers, CLIs that read a token
from a file or an fd. For those the gateway hands the value over **once**, as
raw bytes, without ever putting it in the environment, argv,
``/proc/<pid>/environ``, ``ps e`` or shell history:

* :func:`make_secret_fd` — an inheritable, seekable fd (``memfd`` on Linux)
  holding the value, read by the child as ``/proc/self/fd/<n>``.
* :func:`write_credential_file` — a ``0400`` file in a ``0700`` directory, read
  by the child via its path, removed when the child exits.

The child learns *where* to read (the fd number or the file path) through the
environment (``VAULTGW_CRED_FD`` / ``VAULTGW_CREDFILE``); it never learns the
value from the environment.

This is a deliberate, documented trade-off for the ``service`` and ``trusted``
tiers: the value *does* enter the consumer at read time. It is never true for
the ``agent`` tier, which uses the proxy and never receives a value (§2, §7).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from typing import Optional, Sequence

__all__ = ["make_secret_fd", "write_credential_file", "run_delivery",
           "FD_ENV", "CREDFILE_ENV"]

FD_ENV = "VAULTGW_CRED_FD"          # child finds the fd number here
CREDFILE_ENV = "VAULTGW_CREDFILE"   # child finds the 0400 file path here


def make_secret_fd(value: bytes) -> int:
    """Return an inheritable fd positioned at 0 holding ``value``.

    Uses ``memfd_create`` on Linux so the bytes live only in RAM and never touch
    the filesystem; falls back to an unlinked temp file elsewhere. The child
    reads it as ``/proc/self/fd/<fd>`` (or plain ``read`` on the fd number).
    """
    if hasattr(os, "memfd_create"):
        fd = os.memfd_create("vaultgw-secret", flags=0)
    else:  # pragma: no cover - non-Linux fallback
        fd, path = tempfile.mkstemp(prefix="vaultgw-secret-")
        os.unlink(path)  # anonymous; the fd keeps it alive
    try:
        try:
            os.fchmod(fd, 0o600)
        except OSError:
            pass
        os.write(fd, value)
        os.lseek(fd, 0, os.SEEK_SET)
        os.set_inheritable(fd, True)
    except BaseException:
        os.close(fd)
        raise
    return fd


def write_credential_file(value: bytes, directory: str,
                          name: str = "secret") -> str:
    """Write ``value`` to ``<directory>/<name>`` as ``0400``; return the path.

    ``directory`` is created ``0700`` if missing. The file is created with
    ``O_EXCL`` so an existing file is never silently overwritten.
    """
    os.makedirs(directory, mode=0o700, exist_ok=True)
    path = os.path.join(directory, name)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
    try:
        os.fchmod(fd, 0o400)
        os.write(fd, value)
    finally:
        os.close(fd)
    return path


def run_delivery(argv: Sequence[str], value: bytes, *,
                 use_credfile: bool = False,
                 credfile_name: str = "secret",
                 cwd: Optional[str] = None,
                 env: Optional[dict] = None) -> int:
    """Spawn ``argv`` with ``value`` delivered via an fd or a credential file.

    Returns the child's exit code. The environment the child sees carries only
    the fd number or the file path, never the value; a credential file and its
    directory are removed when the child exits.

    ``value`` is a ``str`` or ``bytes``. In fd mode the parent's copy of the fd
    is closed once the child is running (the child holds its own).
    """
    if isinstance(value, str):
        value = value.encode("utf-8")
    child_env = dict(os.environ if env is None else env)
    fd: Optional[int] = None
    cleanup_dir: Optional[str] = None
    pass_fds: tuple = ()
    if use_credfile:
        cleanup_dir = tempfile.mkdtemp(prefix="vaultgw-cred-")
        os.chmod(cleanup_dir, 0o700)
        path = write_credential_file(value, cleanup_dir, credfile_name)
        child_env[CREDFILE_ENV] = path
    else:
        fd = make_secret_fd(value)
        child_env[FD_ENV] = str(fd)
        pass_fds = (fd,)
    try:
        proc = subprocess.run(list(argv), env=child_env, cwd=cwd,
                              pass_fds=pass_fds)
        return proc.returncode
    finally:
        if fd is not None:
            os.close(fd)
        if cleanup_dir is not None:
            shutil.rmtree(cleanup_dir, ignore_errors=True)
