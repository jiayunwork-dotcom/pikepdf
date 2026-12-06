# SPDX-License-Identifier: MPL-2.0
"""Guarded-page merging on top of :mod:`pikepdf`.

A "guarded" PDF keeps a per-page record of two permission bits:

* ``extract``       -- content may be copied/extracted;
* ``print_highres`` -- the page may be printed at high resolution.

Pages imported from an ordinary (non-guarded) source inherit that source's
current :attr:`pikepdf.Pdf.allow` values, regardless of whether it was opened
with the owner or the user password.  Pages imported from another guarded
document inherit the source page's own recorded bits.

When a guarded document is saved and at least one remaining page denies one of
the two permissions, the caller is required to supply an AES-256
(``R=6``) :class:`pikepdf.Encryption` whose ``allow`` denies the same
permissions (it may deny more).  Otherwise the save is rejected with
:class:`ValueError` before any output is produced.

Documents created without ``guarded_pages=True`` keep the stock pikepdf
behaviour -- this module does not monkey-patch anything.
"""

from __future__ import annotations

import io
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO, NamedTuple

from pikepdf import Encryption, Permissions
from pikepdf._core import Pdf as _NativePdf
from pikepdf._io import atomic_overwrite, check_stream_is_usable

__all__ = ["PagePermission", "GuardedPdf", "Pdf", "Encryption", "Permissions"]


class PagePermission(NamedTuple):
    """The two permission bits recorded for a single guarded page."""

    extract: bool
    print_highres: bool

    @classmethod
    def allow_all(cls) -> PagePermission:
        return cls(True, True)


class _GuardedPages:
    """Restricted view onto a guarded document's pages.

    Reading works exactly like the underlying ``PageList``.  Deleting pages
    with ``del`` (index or slice) is allowed and keeps the permission table in
    sync.  Every other mutating operation raises :class:`ValueError`.
    """

    _BLOCKED = (
        "append",
        "clear",
        "extend",
        "insert",
        "pop",
        "remove",
        "reverse",
        "sort",
    )

    def __init__(self, owner: GuardedPdf) -> None:
        self._owner = owner

    @property
    def _pages(self):
        return self._owner._native.pages

    # -- read side: behave like pikepdf.PageList -------------------------
    def __getitem__(self, index: int | slice):
        return self._pages[index]

    def __iter__(self):
        return iter(self._pages)

    def __len__(self) -> int:
        return len(self._pages)

    def __contains__(self, item) -> bool:
        return item in self._pages

    def __eq__(self, other) -> bool:
        if isinstance(other, _GuardedPages):
            other = other._pages
        return self._pages == other

    def index(self, page) -> int:
        return self._pages.index(page)

    def p(self, pnum: int):
        return self._pages.p(pnum)

    # -- the only permitted mutation: deletion ---------------------------
    def __delitem__(self, index: int | slice) -> None:
        # Delegate index/slice semantics (including native error behaviour)
        # to the real PageList, then drop the same entries from the table.
        del self._pages[index]
        del self._owner._perms[index]

    # -- every other mutation is rejected --------------------------------
    def __setitem__(self, index, value) -> None:
        raise ValueError(
            "guarded PDFs do not allow replacing pages; only deletion "
            "(del dst.pages[...]) and import_pages() are permitted"
        )

    def __getattr__(self, name: str):
        if name in type(self)._BLOCKED:
            raise ValueError(
                f"guarded PDFs do not allow pages.{name}(); only deletion "
                "(del dst.pages[...]) and import_pages() are permitted"
            )
        return getattr(self._pages, name)


class GuardedPdf:
    """A pikepdf PDF wrapper that tracks per-page permission bits."""

    def __init__(self, native: _NativePdf) -> None:
        self._native = native
        self._perms: list[PagePermission] = []
        self._pages_view = _GuardedPages(self)

    # ------------------------------------------------------------------ #
    # Construction
    # ------------------------------------------------------------------ #
    @classmethod
    def new(cls) -> GuardedPdf:
        """Create a new empty guarded document."""
        return cls(_NativePdf.new())

    def close(self) -> None:
        self._native.close()

    def __enter__(self) -> GuardedPdf:
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    # ------------------------------------------------------------------ #
    # Transparent passthrough to the underlying pikepdf.Pdf
    # ------------------------------------------------------------------ #
    @property
    def pages(self) -> _GuardedPages:
        return self._pages_view

    @property
    def native(self) -> _NativePdf:
        """The wrapped :class:`pikepdf.Pdf` (read-only escape hatch)."""
        return self._native

    def __getattr__(self, name: str):
        return getattr(self._native, name)

    # ------------------------------------------------------------------ #
    # Permission table
    # ------------------------------------------------------------------ #
    def page_permissions(self) -> tuple[bool, bool]:
        """Return ``(extract, print_highres)`` for the current page order.

        Each component is ``True`` only when *every* remaining page allows
        it.  An empty document yields ``(True, True)``.
        """
        if not self._perms:
            return (True, True)
        extract = all(p.extract for p in self._perms)
        highres = all(p.print_highres for p in self._perms)
        return (extract, highres)

    def _permission_for(self, src, index: int) -> PagePermission:
        if isinstance(src, GuardedPdf):
            return src._perms[index]
        allow = src.allow
        return PagePermission(
            extract=bool(allow.extract),
            print_highres=bool(allow.print_highres),
        )

    # ------------------------------------------------------------------ #
    # Importing
    # ------------------------------------------------------------------ #
    def import_pages(self, src, indices: tuple[int, ...]) -> None:
        """Append selected pages from *src* in the given order.

        Mirrors the copy semantics of ``pikepdf.Pdf.pages.append``: pages are
        copied into this document, so closing or mutating *src* afterwards
        does not affect the imported pages or their recorded permissions.

        Raises :class:`ValueError` for any invalid argument; on failure the
        destination's page order and permissions are unchanged.
        """
        if not isinstance(src, (GuardedPdf, _NativePdf)):
            raise ValueError(
                "src must be an open pikepdf.Pdf (or a GuardedPdf)"
            )
        if not isinstance(indices, tuple) or len(indices) == 0:
            raise ValueError("indices must be a non-empty tuple of integers")

        source_pages = (
            src._native.pages if isinstance(src, GuardedPdf) else src.pages
        )
        n_source = len(source_pages)

        # Validate everything up front so a bad index leaves no trace.
        for index in indices:
            # bool is a subclass of int -- reject it explicitly.
            if isinstance(index, bool) or not isinstance(index, int):
                raise ValueError(
                    "each index must be an int (booleans are not accepted)"
                )
            if index < 0 or index >= n_source:
                raise ValueError(
                    f"page index {index} out of range for source of "
                    f"{n_source} page(s)"
                )

        perms_to_add = [self._permission_for(src, i) for i in indices]

        native_pages = self._native.pages
        appended = 0
        try:
            for index in indices:
                # pages.append copies foreign pages into this Pdf; repeated
                # indices produce independent copies, one per occurrence.
                native_pages.append(source_pages[index])
                appended += 1
        except Exception:
            # Roll back any pages appended before the failure, restoring
            # both the page order and the permission table.
            for _ in range(appended):
                del native_pages[len(native_pages) - 1]
            raise

        self._perms.extend(perms_to_add)

    # ------------------------------------------------------------------ #
    # Forbidden structural operations
    # ------------------------------------------------------------------ #
    def add_blank_page(self, *args, **kwargs):
        raise ValueError(
            "add_blank_page() is not allowed on a guarded PDF; pages may "
            "only enter through import_pages() or leave through deletion"
        )

    # ------------------------------------------------------------------ #
    # Saving
    # ------------------------------------------------------------------ #
    @staticmethod
    def _check_encryption(perms: tuple[bool, bool], encryption: Any) -> None:
        extract, highres = perms
        if extract and highres:
            return  # nothing to enforce; stock save rules apply

        if not isinstance(encryption, Encryption):
            raise ValueError(
                "this document contains restricted pages: save with "
                "pikepdf.Encryption(R=6, aes=True, allow=...) denying the "
                "restricted permission(s)"
            )
        if encryption.R != 6 or encryption.aes is not True:
            raise ValueError(
                "restricted pages require Encryption(R=6, aes=True)"
            )
        if not extract and encryption.allow.extract:
            raise ValueError(
                "encryption.allow.extract must be False because an imported "
                "page forbids content extraction"
            )
        if not highres and encryption.allow.print_highres:
            raise ValueError(
                "encryption.allow.print_highres must be False because an "
                "imported page forbids high-resolution printing"
            )

    @staticmethod
    def _emit(dest: Path | str | BinaryIO, data: bytes) -> None:
        """Write rendered bytes, atomically for paths."""
        if hasattr(dest, "write"):
            check_stream_is_usable(dest)
            dest.write(data)
            return
        if not isinstance(dest, str | bytes | Path):
            raise TypeError("expected str, bytes or os.PathLike object")
        with atomic_overwrite(Path(dest)) as fh:
            fh.write(data)

    def save(
        self,
        filename_or_stream: Path | str | BinaryIO | None = None,
        *,
        encryption: Encryption | bool | None = None,
        progress: Callable[[int], None] | None = None,
        **kwargs: Any,
    ) -> None:
        """Save using the page order and permissions at call time.

        The call-time state is rendered first, detached from the live object.
        A ``progress`` callback may therefore delete this document's pages
        (the new permissions are observable immediately through
        :meth:`page_permissions`) or issue another :meth:`save` to a different
        destination.  Such a nested save sees the post-deletion state, while
        this outer save keeps the page order and permissions captured when it
        was called.
        """
        if filename_or_stream is None and getattr(
            self._native, "_original_filename", None
        ):
            filename_or_stream = self._native._original_filename
        if filename_or_stream is None:
            raise ValueError(
                "a destination filename or stream is required; a guarded "
                "Pdf created with Pdf.new() has no original file to overwrite"
            )

        # Snapshot the call-time permissions and enforce encryption before
        # anything is rendered or written.
        call_time_perms = self.page_permissions()
        self._check_encryption(call_time_perms, encryption)

        # Render the call-time state into a detached buffer.  From this point
        # on, mutations of the live object cannot change the outer output.
        snapshot = io.BytesIO()
        self._native.save(snapshot, encryption=encryption, **kwargs)
        data = snapshot.getvalue()

        if progress is None:
            self._emit(filename_or_stream, data)
        else:
            # The outer output is the frozen snapshot.  Drive the user's
            # callback against the LIVE document: deletions take effect
            # immediately (nested saves see them) but cannot reach the
            # already-rendered outer bytes.
            progress(0)
            self._emit(filename_or_stream, data)
            progress(100)


class _PdfFactory:
    """Entry point mirroring ``pikepdf.Pdf.new`` with a guarded option.

    Both call forms are supported::

        Pdf(guarded_pages=True)   # keyword-only guarded constructor
        Pdf.new(guarded_pages=True)
    """

    def __call__(self, *, guarded_pages: bool = False) -> GuardedPdf | _NativePdf:
        if guarded_pages:
            return GuardedPdf.new()
        return _NativePdf.new()

    @staticmethod
    def new(*, guarded_pages: bool = False) -> GuardedPdf | _NativePdf:
        """Create an empty PDF, optionally with per-page permission tracking."""
        if guarded_pages:
            return GuardedPdf.new()
        return _NativePdf.new()


Pdf = _PdfFactory()
