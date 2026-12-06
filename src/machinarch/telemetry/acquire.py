"""Bounded UCI acquisition and offline verification."""

import hashlib
import http.client
import os
import ssl
import stat
import struct
import time
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import IO, Annotated, Final, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from pydantic import BaseModel, ConfigDict, Field

DATASET: Final = "metropt3"
ASSET: Final = "metropt3.train_apu"
SOURCE: Final = "https://archive.ics.uci.edu/dataset/791/metropt+3+dataset"
DOWNLOAD = "https://archive.ics.uci.edu/static/public/791/metropt+3+dataset.zip"
DOI: Final = "10.24432/C5VW3R"
CSV_MEMBER = "MetroPT3(AirCompressor).csv"
PDF_MEMBER = "Data Description_Metro.pdf"
ARCHIVE_LIMIT = 256 * 1024**2
EXPANDED_LIMIT = 256 * 1024**2
MANIFEST_LIMIT = 2 * 1024**2
CHUNK = 128 * 1024


class DatasetError(ValueError):
    """An operational, input, or integrity failure."""


class Manifest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class FileDigest(Manifest):
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    bytes: Annotated[int, Field(gt=0)]


class Provenance(Manifest):
    schema_version: Literal[1] = 1
    dataset: Literal["metropt3"] = DATASET
    asset: Literal["metropt3.train_apu"] = ASSET
    source: Literal["https://archive.ics.uci.edu/dataset/791/metropt+3+dataset"] = SOURCE
    doi: Literal["10.24432/C5VW3R"] = DOI
    license: Literal["CC BY 4.0"] = "CC BY 4.0"
    requested_url: str = DOWNLOAD
    final_url: str
    acquired_at: datetime
    hash_authority: Literal["locally_established"] = "locally_established"
    archive: FileDigest
    csv: FileDigest
    source_notes: FileDigest | None


def registry(root: Path) -> Path:
    """Resolve a local registry without accepting symlink or glob components."""
    raw = str(root)
    if (
        ".." in root.parts
        or any(char in raw for char in "*?[]\r\n")
        or raw.startswith(("//", "\\\\"))
    ):
        raise DatasetError("unsafe registry path")
    absolute = root.absolute()
    if any(part.is_symlink() or part.is_junction() for part in (absolute, *absolute.parents)):
        raise DatasetError("registry paths cannot traverse links")
    return absolute


def regular_file(path: Path) -> Path:
    if path.is_symlink() or not path.is_file():
        raise DatasetError(f"expected a regular local file: {path.name!r}")
    return path


@contextmanager
def staging(destination: Path) -> Iterator[Path]:
    registry(destination.parent).mkdir(parents=True, exist_ok=True)
    if destination.exists() or destination.is_symlink():
        raise DatasetError(f"dataset artifact already exists: {destination.name!r}")
    with TemporaryDirectory(prefix=".machinarch-", dir=destination.parent) as directory:
        folder = Path(directory)
        yield folder
        folder.rename(destination)


def write_manifest(path: Path, value: Manifest) -> None:
    payload = value.model_dump_json(indent=2).encode("utf-8") + b"\n"
    if len(payload) > MANIFEST_LIMIT:
        raise DatasetError("manifest exceeds size limit")
    path.write_bytes(payload)


def read_manifest(path: Path) -> bytes:
    with regular_file(path).open("rb") as stream:
        payload = stream.read(MANIFEST_LIMIT + 1)
    if len(payload) > MANIFEST_LIMIT:
        raise DatasetError("manifest exceeds size limit")
    return payload


def stream_digest(
    source: IO[bytes], limit: int, target: IO[bytes] | None = None, deadline: float | None = None
) -> FileDigest:
    digest = hashlib.sha256()
    size = 0
    read = getattr(source, "read1", source.read)
    while block := read(CHUNK):
        if deadline is not None and time.monotonic() >= deadline:
            raise DatasetError("download deadline reached")
        size += len(block)
        if size > limit:
            raise DatasetError(f"file exceeds {limit} bytes")
        digest.update(block)
        if target is not None:
            target.write(block)
    if not size:
        raise DatasetError("empty file")
    return FileDigest(sha256=digest.hexdigest(), bytes=size)


def hash_file(path: Path, limit: int) -> FileDigest:
    with regular_file(path).open("rb") as stream:
        return stream_digest(stream, limit)


def _official(url: str) -> bool:
    parts = urlsplit(url)
    return (
        parts.scheme == "https"
        and parts.netloc == "archive.ics.uci.edu"
        and parts.path.startswith("/static/public/791/")
        and not parts.query
        and not parts.fragment
    )


class OfficialRedirects(HTTPRedirectHandler):
    max_redirections = 2
    max_repeats = 1

    def redirect_request(
        self,
        req: Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: http.client.HTTPMessage,
        newurl: str,
    ) -> Request | None:
        if not _official(newurl):
            raise DatasetError("redirect rejected outside the UCI dataset origin")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(path: Path) -> tuple[str, FileDigest]:
    opener = build_opener(HTTPSHandler(context=ssl.create_default_context()), OfficialRedirects())
    request = Request(DOWNLOAD, headers={"User-Agent": "Machinarch/0.1"})
    for attempt in range(3):
        try:
            deadline = time.monotonic() + 120
            with opener.open(request, timeout=15) as response, path.open("wb") as output:
                final_url: str = response.geturl()
                if not _official(final_url) or response.status != 200:
                    raise DatasetError("unexpected UCI response")
                length = response.headers.get("Content-Length")
                if length is not None and (not length.isdecimal() or int(length) > ARCHIVE_LIMIT):
                    raise DatasetError("invalid archive Content-Length")
                result = stream_digest(response, ARCHIVE_LIMIT, output, deadline)
                if length is not None and result.bytes != int(length):
                    raise URLError("incomplete download")
                output.flush()
                os.fsync(output.fileno())
                return final_url, result
        except HTTPError as exc:
            retry = exc.code in {408, 429, 500, 502, 503, 504}
            exc.close()
            if attempt == 2 or not retry:
                raise DatasetError(f"UCI returned HTTP {exc.code}") from exc
        except (URLError, TimeoutError, ConnectionError, http.client.HTTPException) as exc:
            if attempt == 2:
                raise DatasetError(f"UCI download failed after 3 attempts: {exc}") from exc
        time.sleep(2**attempt)
    raise AssertionError("download attempts exhausted")


def _check_directory(path: Path) -> None:
    # The official archive needs no ZIP64. Bound the directory before ZipFile allocates it.
    with regular_file(path).open("rb") as stream:
        end = stream.seek(0, os.SEEK_END)
        stream.seek(max(0, end - 65_557))
        tail = stream.read()
    offset = tail.rfind(b"PK\x05\x06")
    if offset < 0 or len(tail) < offset + 22:
        raise DatasetError("missing ZIP end record")
    disk, directory_disk, disk_members, members, size, start, comment = struct.unpack_from(
        "<4H2IH", tail, offset + 4
    )
    if (
        disk
        or directory_disk
        or disk_members != members
        or not 1 <= members <= 2
        or size > 8192
        or start + size != end - len(tail) + offset
        or offset + 22 + comment != len(tail)
    ):
        raise DatasetError("unsupported ZIP directory")


def extract(path: Path, folder: Path) -> tuple[FileDigest, FileDigest | None]:
    _check_directory(path)
    outputs = {CSV_MEMBER: "source.csv", PDF_MEMBER: "source-notes.pdf"}
    found: dict[str, FileDigest] = {}
    remaining = EXPANDED_LIMIT
    with zipfile.ZipFile(path) as archive:
        for member in archive.infolist():
            kind = stat.S_IFMT(member.external_attr >> 16)
            if (
                member.filename not in outputs
                or member.filename in found
                or kind not in (0, stat.S_IFREG)
                or member.is_dir()
                or member.flag_bits & 1
                or member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or not 0 < member.file_size <= remaining
                or member.file_size > 250 * max(1, member.compress_size)
            ):
                raise DatasetError(f"unsafe ZIP member: {member.filename[:80]!r}")
            with (
                archive.open(member) as source,
                (folder / outputs[member.filename]).open("xb") as target,
            ):
                digest = stream_digest(source, min(remaining, member.file_size), target)
            if digest.bytes != member.file_size:
                raise DatasetError("ZIP member size mismatch")
            remaining -= digest.bytes
            found[member.filename] = digest
    if CSV_MEMBER not in found:
        raise DatasetError("archive is missing the MetroPT-3 CSV")
    return found[CSV_MEMBER], found.get(PDF_MEMBER)


def fetch(root: Path) -> Provenance:
    destination = registry(root / DATASET / "raw")
    if destination.exists():
        return verify_raw(root)
    with staging(destination) as folder:
        path = folder / "archive.zip"
        final_url, archive = download(path)
        csv, notes = extract(path, folder)
        provenance = Provenance(
            final_url=final_url,
            acquired_at=datetime.now(UTC),
            archive=archive,
            csv=csv,
            source_notes=notes,
        )
        write_manifest(folder / "provenance.json", provenance)
    return provenance


def verify_raw(root: Path) -> Provenance:
    folder = registry(root / DATASET / "raw")
    provenance = Provenance.model_validate_json(read_manifest(folder / "provenance.json"))
    if provenance.requested_url != DOWNLOAD or not _official(provenance.final_url):
        raise DatasetError("provenance URL differs from the UCI source")
    files = [
        ("archive.zip", ARCHIVE_LIMIT, provenance.archive),
        ("source.csv", EXPANDED_LIMIT, provenance.csv),
    ]
    if provenance.source_notes is not None:
        files.append(("source-notes.pdf", EXPANDED_LIMIT, provenance.source_notes))
    for name, limit, expected in files:
        if hash_file(folder / name, limit) != expected:
            raise DatasetError(f"integrity mismatch: {name}")
    return provenance
