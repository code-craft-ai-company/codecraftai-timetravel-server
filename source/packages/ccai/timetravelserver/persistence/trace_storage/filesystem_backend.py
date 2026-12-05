import datetime
import re
from typing import List, Optional
from pathlib import Path

from .backend_abc import TraceStorageBackend

# A session id becomes part of a file name, so it is limited to a safe opaque id (the same
# alphabet the pod uses for capture ids).  Anything else -- path separators, '..', drive
# letters -- is refused before a path is built from it.
SESSION_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class FilesystemTraceStorage(TraceStorageBackend):
    """
        Stores trace data as files under a base directory.

        Every reference handed out is a path inside ``base_dir``; every reference received is
        resolved and must lie inside ``base_dir``, so callers can not read, append to, finalize
        or delete files elsewhere on the host.
    """

    def __init__(self, base_dir: str):
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.temp_dir = self.base_dir / "temp"
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self.final_dir = self.base_dir / "final"
        self.final_dir.mkdir(parents=True, exist_ok=True)
        self._resolved_base = self.base_dir.resolve()

    def _contained_path(self, reference: str) -> Optional[Path]:
        """
            Resolve a reference and return it only when it lies inside the base directory.

            :param reference: The reference to resolve.

            :returns: The resolved path, or None when the reference points outside the store.
        """
        rtnval = None
        resolved = Path(reference).resolve()
        if resolved != self._resolved_base and self._resolved_base in resolved.parents:
            rtnval = resolved
        return rtnval

    def write(self, data: bytes, session_id: str) -> str:
        if not isinstance(session_id, str) or SESSION_ID_PATTERN.match(session_id) is None:
            raise ValueError(f"Invalid trace session id: {session_id!r}")
        temp_path = self.temp_dir / f"{session_id}.trace.tmp"
        with open(temp_path, "wb") as f:
            f.write(data)
        return str(temp_path)

    def append(self, reference: str, data: bytes) -> bool:
        ref_path = self._contained_path(reference)
        if ref_path is None or not ref_path.exists():
            return False
        with open(ref_path, "ab") as f:
            f.write(data)
        return True

    def finalize(self, reference: str) -> str:
        ref_path = self._contained_path(reference)
        if ref_path is None or not ref_path.exists():
            raise FileNotFoundError(f"Reference not found: {reference}")

        final_filename = ref_path.name.replace(".tmp", "")
        final_path = self.final_dir / final_filename

        # Atomic rename
        ref_path.rename(final_path)
        return str(final_path)

    def read(self, reference: str) -> bytes:
        ref_path = self._contained_path(reference)
        if ref_path is None or not ref_path.exists():
            raise FileNotFoundError(f"Reference not found: {reference}")
        with open(ref_path, "rb") as f:
            return f.read()

    def list_references(self) -> List[str]:
        refs = []
        for p in self.final_dir.rglob("*.trace"):
            if p.is_file():
                refs.append(str(p))
        return refs

    def delete(self, reference: str) -> bool:
        ref_path = self._contained_path(reference)
        if ref_path is not None and ref_path.exists() and ref_path.is_file():
            ref_path.unlink()
            return True
        return False

    def exists(self, reference: str) -> bool:
        ref_path = self._contained_path(reference)
        return ref_path is not None and ref_path.exists()

    def list_expired(self, cutoff_time: datetime.datetime) -> List[str]:
        """
            Returns references that were modified before cutoff_time.

            :param cutoff_time: The cutoff.  An aware datetime is compared as is; a naive
                                datetime is taken as UTC, the convention of the server's
                                ``datetime.utcnow()`` timestamps.
        """
        if cutoff_time.tzinfo is None:
            cutoff_time = cutoff_time.replace(tzinfo=datetime.timezone.utc)

        refs = []
        for p in self.final_dir.rglob("*.trace"):
            if p.is_file():
                mtime = datetime.datetime.fromtimestamp(p.stat().st_mtime, tz=datetime.timezone.utc)
                if mtime < cutoff_time:
                    refs.append(str(p))
        return refs
