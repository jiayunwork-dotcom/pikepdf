# SPDX-License-Identifier: MPL-2.0
"""Behavioural tests for the guarded_pdf package."""

from __future__ import annotations

import io
from pathlib import Path

import pikepdf
import pytest

from guarded_pdf import GuardedPdf, PagePermission, Pdf
from guarded_pdf.guarded_pdf import _GuardedPages


# --------------------------------------------------------------------------- #
# Helpers / fixtures
# --------------------------------------------------------------------------- #
def make_plain_pdf(pages: int = 3) -> pikepdf.Pdf:
    pdf = pikepdf.Pdf.new()
    for _ in range(pages):
        pdf.add_blank_page(page_size=(200, 300))
    return pdf


def make_restricted_pdf(
    *, extract: bool = True, print_highres: bool = True, pages: int = 2
) -> pikepdf.Pdf:
    """Return an in-memory encrypted Pdf whose allow bits are restricted."""
    pdf = make_plain_pdf(pages)
    perms = pikepdf.Permissions(extract=extract, print_highres=print_highres)
    bio = io.BytesIO()
    pdf.save(
        bio,
        encryption=pikepdf.Encryption(
            owner="owner-pw", user="user-pw", R=6, aes=True, allow=perms
        ),
    )
    bio.seek(0)
    return pikepdf.open(bio, password="owner-pw")


# --------------------------------------------------------------------------- #
# Construction / ordinary entry points are untouched
# --------------------------------------------------------------------------- #
def test_factory_default_is_stock_pdf():
    pdf = Pdf()
    assert type(pdf) is pikepdf.Pdf
    pdf.close()


def test_factory_guarded():
    with Pdf(guarded_pages=True) as pdf:
        assert isinstance(pdf, GuardedPdf)
        assert isinstance(pdf.pages, _GuardedPages)
        assert len(pdf.pages) == 0
        # empty document: everything allowed
        assert pdf.page_permissions() == (True, True)


def test_factory_new_guarded_form():
    # the spec's Pdf.new(guarded_pages=True) form
    pdf = Pdf.new(guarded_pages=True)
    assert isinstance(pdf, GuardedPdf)
    assert pdf.page_permissions() == (True, True)
    pdf.close()


def test_factory_new_plain_form():
    pdf = Pdf.new()
    assert type(pdf) is pikepdf.Pdf
    pdf.close()


def test_guarded_new_is_strict_keyword():
    with pytest.raises(TypeError):
        Pdf(False)  # type: ignore[call-arg]


# --------------------------------------------------------------------------- #
# import_pages argument validation
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "indices",
    [
        (),
        [],
        [0],
        (0.0,),
        (True,),
        (False,),
        (-1,),
        (3,),
        (100,),
        (0, "1"),
        None,
    ],
)
def test_import_bad_indices(indices):
    dst = Pdf(guarded_pages=True)
    src = make_plain_pdf(3)
    with pytest.raises(ValueError):
        dst.import_pages(src, indices)
    # nothing changed
    assert len(dst.pages) == 0
    assert dst.page_permissions() == (True, True)
    dst.close()
    src.close()


def test_import_bad_src():
    dst = Pdf(guarded_pages=True)
    with pytest.raises(ValueError):
        dst.import_pages("not a pdf", (0,))
    dst.close()


def test_import_returns_none():
    dst = Pdf(guarded_pages=True)
    src = make_plain_pdf(2)
    assert dst.import_pages(src, (0, 1)) is None
    dst.close()
    src.close()


# --------------------------------------------------------------------------- #
# Import semantics: order, duplicates, append-equivalent copy
# --------------------------------------------------------------------------- #
def test_import_order_and_duplicates():
    dst = Pdf(guarded_pages=True)
    src = make_plain_pdf(3)
    dst.import_pages(src, (2, 0, 2))
    assert len(dst.pages) == 3
    # MediaBox copied from the corresponding source pages
    assert list(dst.pages[i].MediaBox[2] for i in range(3)) == [200, 200, 200]
    # duplicate pages are independent copies inside the destination
    assert dst.pages[0].objgen != dst.pages[2].objgen
    dst.close()
    src.close()


def test_import_equivalent_to_pages_append():
    # Compare against the documented append() copy path.
    src = make_plain_pdf(2)
    dst_a = Pdf(guarded_pages=True)
    dst_b = pikepdf.Pdf.new()
    dst_a.import_pages(src, (1, 0))
    dst_b.pages.append(src.pages[1])
    dst_b.pages.append(src.pages[0])
    assert len(dst_a.pages) == len(dst_b.pages) == 2
    for pa, pb in zip(dst_a.pages, dst_b.pages):
        assert pa.MediaBox == pb.MediaBox
    dst_a.close()
    dst_b.close()
    src.close()


def test_source_close_or_change_does_not_affect_import():
    dst = Pdf(guarded_pages=True)
    src = make_restricted_pdf(extract=False, print_highres=False)
    dst.import_pages(src, (0, 1))
    bits_before = dst.page_permissions()
    src.close()  # closed source: copies live on
    assert len(dst.pages) == 2
    assert dst.page_permissions() == bits_before == (False, False)
    dst.close()


def test_failed_import_is_atomic():
    dst = Pdf(guarded_pages=True)
    good = make_plain_pdf(2)
    dst.import_pages(good, (0,))
    bad = make_plain_pdf(1)
    with pytest.raises(ValueError):
        dst.import_pages(bad, (0, 5))  # 5 out of range
    assert len(dst.pages) == 1
    assert len(dst.page_permissions and dst._perms) == 1
    assert dst.page_permissions() == (True, True)
    dst.close()
    good.close()
    bad.close()


# --------------------------------------------------------------------------- #
# Permission inheritance
# --------------------------------------------------------------------------- #
def test_inherit_plain_source_allow_bits():
    dst = Pdf(guarded_pages=True)
    free = make_plain_pdf(1)
    locked = make_restricted_pdf(extract=False, print_highres=True)
    locked2 = make_restricted_pdf(extract=True, print_highres=False)

    dst.import_pages(free, (0,))
    assert dst.page_permissions() == (True, True)
    dst.import_pages(locked, (0,))
    assert dst.page_permissions() == (False, True)
    dst.import_pages(locked2, (0,))
    assert dst.page_permissions() == (False, False)

    # per-page table is ordered exactly like the pages
    assert dst._perms == [
        PagePermission(True, True),
        PagePermission(False, True),
        PagePermission(True, False),
    ]
    dst.close()
    free.close()
    locked.close()
    locked2.close()


def test_owner_password_uses_allow_not_effective_access():
    dst = Pdf(guarded_pages=True)
    # opened with the owner password, which grants full control to pikepdf,
    # but the document's recorded allow bits still deny extraction.
    src = make_restricted_pdf(extract=False, print_highres=False)
    assert src.owner_password_matched
    dst.import_pages(src, (0,))
    assert dst.page_permissions() == (False, False)
    dst.close()
    src.close()


def test_guarded_source_inherits_per_page_bits():
    src = Pdf(guarded_pages=True)
    plain = make_plain_pdf(1)
    locked = make_restricted_pdf(extract=False, print_highres=True)
    src.import_pages(plain, (0,))
    src.import_pages(locked, (0,))
    assert src.page_permissions() == (False, True)

    dst = Pdf(guarded_pages=True)
    dst.import_pages(src, (1, 0))  # restricted first, then free
    assert dst._perms == [
        PagePermission(False, True),
        PagePermission(True, True),
    ]
    assert dst.page_permissions() == (False, True)

    # restrictions remain even if the guarded source later loosens by
    # deleting its restricted page.
    del src.pages[1]
    assert src.page_permissions() == (True, True)
    assert dst.page_permissions() == (False, True)
    dst.close()
    src.close()
    plain.close()
    locked.close()


# --------------------------------------------------------------------------- #
# pages mutation rules
# --------------------------------------------------------------------------- #
def test_delete_by_index_and_slice_keeps_table_in_sync():
    dst = Pdf(guarded_pages=True)
    free = make_plain_pdf(1)
    no_extract = make_restricted_pdf(extract=False)
    no_print = make_restricted_pdf(print_highres=False)
    dst.import_pages(free, (0,))
    dst.import_pages(no_extract, (0,))
    dst.import_pages(no_print, (0,))
    dst.import_pages(free, (0,))
    assert dst.page_permissions() == (False, False)

    del dst.pages[1]  # drop no_extract
    assert len(dst.pages) == 3
    assert dst.page_permissions() == (True, False)

    del dst.pages[0:2]  # drops free + no_print
    assert len(dst.pages) == 1
    assert dst.page_permissions() == (True, True)
    dst.close()
    free.close()
    no_extract.close()
    no_print.close()


def test_other_pages_mutations_rejected():
    dst = Pdf(guarded_pages=True)
    src = make_plain_pdf(2)
    dst.import_pages(src, (0,))
    with pytest.raises(ValueError):
        dst.pages.append(src.pages[0])
    with pytest.raises(ValueError):
        dst.pages.extend([src.pages[0]])
    with pytest.raises(ValueError):
        dst.pages.insert(0, src.pages[0])
    with pytest.raises(ValueError):
        dst.pages.remove(dst.pages[0])
    with pytest.raises(ValueError):
        dst.pages.pop()
    with pytest.raises(ValueError):
        dst.pages.clear()
    with pytest.raises(ValueError):
        dst.pages.reverse()
    with pytest.raises(ValueError):
        dst.pages[0] = src.pages[0]
    with pytest.raises(ValueError):
        dst.pages[0:1] = [src.pages[0]]
    with pytest.raises(ValueError):
        dst.add_blank_page()
    assert len(dst.pages) == 1
    dst.close()
    src.close()


def test_pages_read_access():
    dst = Pdf(guarded_pages=True)
    src = make_plain_pdf(3)
    dst.import_pages(src, (0, 1, 2))
    assert len(dst.pages) == 3
    assert dst.pages.index(dst.pages[2]) == 2
    assert [p for p in dst.pages][0].objgen == dst.pages[0].objgen
    assert dst.pages.p(1).objgen == dst.pages[0].objgen
    dst.close()
    src.close()


# --------------------------------------------------------------------------- #
# save() rules
# --------------------------------------------------------------------------- #
def _r6_encryption(**allow_overrides) -> pikepdf.Encryption:
    perms = pikepdf.Permissions(**allow_overrides)
    return pikepdf.Encryption(
        owner="own", user="usr", R=6, aes=True, allow=perms
    )


def test_save_all_allowed_needs_no_encryption(tmp_path: Path):
    dst = Pdf(guarded_pages=True)
    src = make_plain_pdf(2)
    dst.import_pages(src, (0, 1))
    out = tmp_path / "free.pdf"
    dst.save(out)
    with pikepdf.open(out) as reopened:
        assert not reopened.is_encrypted
        assert reopened.allow.extract and reopened.allow.print_highres
    dst.close()
    src.close()


@pytest.mark.parametrize(
    "extract,highres", [(False, True), (True, False), (False, False)]
)
def test_save_restricted_requires_encryption(tmp_path, extract, highres):
    dst = Pdf(guarded_pages=True)
    src = make_restricted_pdf(
        extract=extract, print_highres=highres
    )
    dst.import_pages(src, (0,))
    out = tmp_path / "locked.pdf"

    # omitted / wrong-shaped encryption -> ValueError, file untouched
    with pytest.raises(ValueError):
        dst.save(out)
    assert not out.exists()
    with pytest.raises(ValueError):
        dst.save(out, encryption=False)
    with pytest.raises(ValueError):
        dst.save(out, encryption=True)
    with pytest.raises(ValueError):
        # a dict is accepted by pikepdf itself but not by the guard
        dst.save(out, encryption=dict(R=6, aes=True))
    with pytest.raises(ValueError):
        dst.save(out, encryption=pikepdf.Encryption(R=4, aes=True))
    with pytest.raises(ValueError):
        dst.save(out, encryption=pikepdf.Encryption(R=6, aes=False))

    # allow bits must match the restriction
    with pytest.raises(ValueError):
        dst.save(out, encryption=_r6_encryption())
    assert not out.exists()

    # correct encryption: written bits are readable on reopen
    enc = _r6_encryption(extract=extract, print_highres=highres)
    dst.save(out, encryption=enc)
    with pikepdf.open(out, password="usr") as reopened:
        assert reopened.is_encrypted
        assert reopened.allow.extract == extract
        assert reopened.allow.print_highres == highres

    # stricter allow is accepted (deny more than required)
    out2 = tmp_path / "stricter.pdf"
    dst.save(out2, encryption=_r6_encryption(extract=False, print_highres=False))
    with pikepdf.open(out2, password="usr") as reopened:
        assert reopened.allow.extract is False
        assert reopened.allow.print_highres is False
    dst.close()
    src.close()


def test_restriction_lifted_after_deletion_uses_current_perms(tmp_path):
    dst = Pdf(guarded_pages=True)
    locked = make_restricted_pdf(extract=False)
    free = make_plain_pdf(1)
    dst.import_pages(locked, (0,))
    dst.import_pages(free, (0,))
    assert dst.page_permissions() == (False, True)
    del dst.pages[0]
    assert dst.page_permissions() == (True, True)
    out = tmp_path / "now_free.pdf"
    dst.save(out)  # no encryption needed anymore
    with pikepdf.open(out) as reopened:
        assert not reopened.is_encrypted
    dst.close()
    locked.close()
    free.close()


def test_validation_before_output_stream_touched():
    dst = Pdf(guarded_pages=True)
    src = make_restricted_pdf(extract=False)
    dst.import_pages(src, (0,))

    class ExplodingStream(io.BytesIO):
        def write(self, data):  # pragma: no cover - must never be called
            raise AssertionError("stream must not be written on validation error")

    with pytest.raises(ValueError):
        dst.save(ExplodingStream())
    dst.close()
    src.close()


# --------------------------------------------------------------------------- #
# progress callback semantics
# --------------------------------------------------------------------------- #
def _r6_perms_dst():
    dst = Pdf(guarded_pages=True)
    locked = make_restricted_pdf(extract=False)
    free = make_plain_pdf(1)
    dst.import_pages(locked, (0,))
    dst.import_pages(free, (0,))
    return dst, locked, free


def test_progress_fires_for_guarded_save(tmp_path):
    dst, locked, free = _r6_perms_dst()
    calls = []
    out = tmp_path / "a.pdf"
    dst.save(
        out,
        encryption=_r6_encryption(extract=False),
        progress=lambda stage: calls.append(stage),
    )
    assert calls, "progress callback must be invoked"
    assert calls[0] == 0 and calls[-1] == 100
    assert out.exists()
    dst.close()
    locked.close()
    free.close()


def test_progress_callback_delete_observed_immediately_and_locked_outer(
    tmp_path,
):
    dst, locked, free = _r6_perms_dst()
    assert dst.page_permissions() == (False, True)
    assert len(dst.pages) == 2

    observed = {}
    outer = tmp_path / "outer.pdf"

    def progress(stage):
        if stage == 0:
            del dst.pages[0]  # drop the restricted page
            # new permissions are observable immediately
            observed["perms"] = dst.page_permissions()
            observed["live_pages"] = len(dst.pages)

    # outer save still required the call-time encryption (already provided);
    # the call-time page order is what gets written.
    dst.save(
        outer,
        encryption=_r6_encryption(extract=False),
        progress=progress,
    )
    assert observed == {"perms": (True, True), "live_pages": 1}

    # outer output keeps the call-time page order (2 pages) and restriction
    with pikepdf.open(outer, password="usr") as reopened:
        assert len(reopened.pages) == 2
        assert reopened.allow.extract is False
    # the live in-memory document reflects the deletion
    assert len(dst.pages) == 1
    assert dst.page_permissions() == (True, True)

    dst.close()
    locked.close()
    free.close()


def test_progress_nested_save_uses_post_deletion_state(tmp_path):
    dst, locked, free = _r6_perms_dst()
    side = tmp_path / "side.pdf"
    outer = tmp_path / "outer.pdf"

    def progress(stage):
        if stage == 0:
            del dst.pages[0]  # restricted page removed
            # nested "save as" to a different target: no restriction left,
            # so ordinary (non-encrypted) saving is valid now.
            dst.save(side)

    dst.save(
        outer,
        encryption=_r6_encryption(extract=False),
        progress=progress,
    )

    # nested output: post-deletion state, unencrypted, one page
    with pikepdf.open(side) as side_pdf:
        assert not side_pdf.is_encrypted
        assert len(side_pdf.pages) == 1
        assert side_pdf.allow.extract is True
    # outer output: call-time state, encrypted, two pages
    with pikepdf.open(outer, password="usr") as outer_pdf:
        assert outer_pdf.is_encrypted
        assert len(outer_pdf.pages) == 2
        assert outer_pdf.allow.extract is False

    dst.close()
    locked.close()
    free.close()


def test_no_progress_path_writes_directly(tmp_path):
    dst, locked, free = _r6_perms_dst()
    out = tmp_path / "direct.pdf"
    dst.save(out, encryption=_r6_encryption(extract=False))
    with pikepdf.open(out, password="usr") as reopened:
        assert reopened.is_encrypted
        assert reopened.allow.extract is False
    dst.close()
    locked.close()
    free.close()


def test_progress_exception_leaves_no_output(tmp_path):
    dst = Pdf(guarded_pages=True)
    src = make_plain_pdf(2)
    dst.import_pages(src, (0, 1))
    out = tmp_path / "boom.pdf"

    def boom(stage):
        if stage == 0:
            raise RuntimeError("callback exploded")

    with pytest.raises(RuntimeError, match="callback exploded"):
        dst.save(out, progress=boom)
    assert not out.exists()  # nothing landed on disk
    dst.close()
    src.close()


def test_nested_progress_saves_outer_locked_inner_current(tmp_path):
    dst = Pdf(guarded_pages=True)
    src = make_plain_pdf(3)
    dst.import_pages(src, (0, 1, 2))
    inner = tmp_path / "inner.pdf"
    middle = tmp_path / "middle.pdf"
    outer = tmp_path / "outer.pdf"

    def outer_cb(stage):
        if stage != 0:
            return
        del dst.pages[0]

        def inner_cb(inner_stage):
            if inner_stage == 0:
                dst.save(inner)  # level-2 nested save, no progress

        dst.save(middle, progress=inner_cb)

    dst.save(outer, progress=outer_cb)
    # nested outputs see post-deletion state (2 pages); outer keeps 3
    for name, want in [("inner", 2), ("middle", 2), ("outer", 3)]:
        with pikepdf.open(tmp_path / f"{name}.pdf") as reopened:
            assert len(reopened.pages) == want
    assert len(dst.pages) == 2
    dst.close()
    src.close()


def test_step_slice_deletion_keeps_table_aligned():
    dst = Pdf(guarded_pages=True)
    src = make_plain_pdf(5)
    dst.import_pages(src, (0, 1, 2, 3, 4))
    del dst.pages[::2]  # removes pages 0, 2, 4
    assert len(dst.pages) == 2
    assert len(dst._perms) == 2
    dst.close()
    src.close()


def test_save_to_stream(tmp_path):
    dst, locked, free = _r6_perms_dst()
    buf = io.BytesIO()
    dst.save(buf, encryption=_r6_encryption(extract=False))
    buf.seek(0)
    with pikepdf.open(buf, password="usr") as reopened:
        assert reopened.allow.extract is False
    dst.close()
    locked.close()
    free.close()


def test_negative_index_rejected():
    dst = Pdf(guarded_pages=True)
    src = make_plain_pdf(2)
    with pytest.raises(ValueError):
        dst.import_pages(src, (-1,))
    assert len(dst.pages) == 0
    dst.close()
    src.close()


def test_ungguarded_factory_keeps_stock_behaviour(tmp_path):
    # Pdf() without guarded_pages is a native Pdf: no import_pages, no
    # page_permissions, ordinary pages API fully available.
    pdf = Pdf()
    assert isinstance(pdf, pikepdf.Pdf)
    assert not hasattr(pdf, "import_pages")
    assert not hasattr(pdf, "page_permissions")
    pdf.add_blank_page()  # allowed on stock Pdf
    pdf.pages.append(pdf.pages[0])
    assert len(pdf.pages) == 2
    out = tmp_path / "stock.pdf"
    pdf.save(out)  # plain save, no encryption argument needed
    with pikepdf.open(out) as reopened:
        assert not reopened.is_encrypted
    pdf.close()


def test_save_passes_through_other_keyword_options(tmp_path):
    dst = Pdf(guarded_pages=True)
    src = make_plain_pdf(1)
    dst.import_pages(src, (0,))
    out = tmp_path / "kw.pdf"
    # an all-allowed document accepts ordinary save options
    dst.save(out, static_id=True, compress_streams=True)
    assert out.exists()
    dst.close()
    src.close()


def test_empty_dest_is_all_allowed_and_saves_plain(tmp_path):
    dst = Pdf(guarded_pages=True)
    assert dst.page_permissions() == (True, True)
    out = tmp_path / "empty.pdf"
    dst.save(out)  # no encryption needed for an all-allowed/empty document
    with pikepdf.open(out) as reopened:
        assert not reopened.is_encrypted
    dst.close()


def test_restricted_combinations_encryption_matrix(tmp_path):
    # Every False bit must be mirrored in Encryption.allow; one mismatch at a
    # time must raise, and the output path is never created.
    cases = [
        dict(extract=False, print_highres=True),
        dict(extract=True, print_highres=False),
        dict(extract=False, print_highres=False),
    ]
    for i, bits in enumerate(cases):
        dst = Pdf(guarded_pages=True)
        src = make_restricted_pdf(**bits)
        dst.import_pages(src, (0,))
        out = tmp_path / f"matrix_{i}.pdf"

        # wrong R / aes
        with pytest.raises(ValueError):
            dst.save(out, encryption=pikepdf.Encryption(R=4, aes=True))
        with pytest.raises(ValueError):
            dst.save(out, encryption=pikepdf.Encryption(R=6, aes=False))
        # allow bits not strict enough
        with pytest.raises(ValueError):
            dst.save(out, encryption=_r6_encryption())
        assert not out.exists()

        ok = pikepdf.Encryption(
            owner="o", user="u", R=6, aes=True,
            allow=pikepdf.Permissions(**bits),
        )
        dst.save(out, encryption=ok)
        with pikepdf.open(out, password="u") as r:
            assert r.allow.extract == bits["extract"]
            assert r.allow.print_highres == bits["print_highres"]
        dst.close()
        src.close()
