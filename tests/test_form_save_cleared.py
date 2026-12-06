# SPDX-FileCopyrightText: 2025 Claude Code
# SPDX-License-Identifier: CC0-1.0

"""Tests for :meth:`pikepdf.form.Form.save_cleared`.

The feature exports a copy of a form in which selected text fields are blanked
for external review, while the original document and all unselected fields
keep their values and appearances.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import pikepdf
from pikepdf import Array, Dictionary, Name, Pdf, String
from pikepdf.form import DefaultAppearanceStreamGenerator, Form, TextField

# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #


@pytest.fixture
def form_pdf(resources):
    with Pdf.open(resources / "form.pdf") as pdf:
        yield pdf


@pytest.fixture
def dd0293_pdf(resources):
    with Pdf.open(resources / "form_dd0293.pdf") as pdf:
        yield pdf


# --------------------------------------------------------------------------- #
# Synthetic PDF builders
# --------------------------------------------------------------------------- #


def make_simple_text_pdf() -> Pdf:
    """A one-page PDF with a single filled text field and an appearance."""
    pdf = Pdf.new()
    pdf.add_blank_page(page_size=(612, 792))
    appearance = pdf.make_indirect(
        pdf.make_stream(
            b"BT /Helv 12 Tf 72 700 Td (Old Value) Tj ET",
            Type=Name.XObject,
            Subtype=Name.Form,
            BBox=[0, 0, 200, 24],
        )
    )
    field = Dictionary(
        Type=Name.Annot,
        Subtype=Name.Widget,
        FT=Name.Tx,
        T="Name",
        Rect=[72, 700, 272, 730],
        V=String("Old Value"),
        DV=String("Name Default"),
        AP=Dictionary(N=appearance),
    )
    field_ref = pdf.make_indirect(field)
    pdf.pages[0].Annots = Array([field_ref])
    pdf.Root.AcroForm = pdf.make_indirect(
        Dictionary(Fields=Array([field_ref]), DR=Dictionary())
    )
    return pdf


def make_sharing_pdf() -> tuple[Pdf, dict[str, pikepdf.Object]]:
    """Build the tricky sharing fixture.

    * A ``SharedRoot`` field carries /V and /DV inherited by a selected and an
      unselected text child.
    * A single appearance stream is shared by a selected widget on page 1 (the
      child), an unselected widget on page 1 (its sibling) and a selected
      widget on page 2.
    * Page 1 also carries page content with a marker and a non-widget text
      annotation that must be left alone.
    """
    pdf = Pdf.new()
    pdf.add_blank_page(page_size=(612, 792))
    pdf.add_blank_page(page_size=(612, 792))

    root = Dictionary(
        FT=Name.Tx,
        T="SharedRoot",
        V=String("SHARED_VALUE"),
        DV=String("SHARED_DEFAULT"),
    )
    root_ref = pdf.make_indirect(root)

    shared_ap = pdf.make_indirect(
        pdf.make_stream(
            b"BT /Helv 12 Tf (SHARED_AP) Tj ET",
            Type=Name.XObject,
            Subtype=Name.Form,
            BBox=[0, 0, 120, 24],
        )
    )

    selected = Dictionary(
        Type=Name.Annot,
        Subtype=Name.Widget,
        FT=Name.Tx,
        T="Selected",
        Rect=[72, 700, 272, 730],
        V=String("SELECTED_VALUE"),
        DV=String("SELECTED_DV"),
        AP=Dictionary(N=shared_ap),
    )
    selected_ref = pdf.make_indirect(selected)

    unselected = Dictionary(
        Type=Name.Annot,
        Subtype=Name.Widget,
        FT=Name.Tx,
        T="Unselected",
        Rect=[72, 650, 272, 680],
        AP=Dictionary(N=shared_ap),
    )
    unselected_ref = pdf.make_indirect(unselected)
    root.Kids = Array([selected_ref, unselected_ref])
    selected.Parent = root_ref
    unselected.Parent = root_ref

    page2_selected = Dictionary(
        Type=Name.Annot,
        Subtype=Name.Widget,
        FT=Name.Tx,
        T="Page2Selected",
        Rect=[72, 700, 272, 730],
        V=String("PAGE2_VALUE"),
        DV=String("PAGE2_DV"),
        RV=String("rich text value"),
        AP=Dictionary(N=shared_ap),
    )
    page2_ref = pdf.make_indirect(page2_selected)

    note = Dictionary(
        Type=Name.Annot,
        Subtype=Name.Text,
        T=String("reviewer"),
        Contents=String("NON_WIDGET_NOTE"),
        Rect=[10, 10, 30, 30],
    )
    note_ref = pdf.make_indirect(note)

    content = pdf.make_stream(b"BT /Helv 10 Tf 72 760 Td (PAGE_CONTENT_MARKER) Tj ET")
    pdf.pages[0].Contents = content
    pdf.pages[0].Annots = Array([selected_ref, unselected_ref, note_ref])
    pdf.pages[1].Annots = Array([page2_ref])
    pdf.Root.AcroForm = pdf.make_indirect(
        Dictionary(Fields=Array([root_ref, page2_ref]), DR=Dictionary())
    )

    refs = {
        "root": root_ref,
        "selected": selected_ref,
        "unselected": unselected_ref,
        "page2": page2_ref,
        "ap": shared_ap,
        "note": note_ref,
    }
    return pdf, refs


def make_duplicate_name_pdf() -> Pdf:
    """Two terminal text fields that share the exact same qualified name."""
    pdf = Pdf.new()
    pdf.add_blank_page()
    pdf.add_blank_page()
    ap_one = pdf.make_indirect(
        pdf.make_stream(b"AP_ONE", Type=Name.XObject, Subtype=Name.Form)
    )
    ap_two = pdf.make_indirect(
        pdf.make_stream(b"AP_TWO", Type=Name.XObject, Subtype=Name.Form)
    )
    first = Dictionary(
        Type=Name.Annot,
        Subtype=Name.Widget,
        FT=Name.Tx,
        T="Dup",
        V=String("ONE"),
        DV=String("D1"),
        Rect=[0, 0, 100, 100],
        AP=Dictionary(N=ap_one),
    )
    second = Dictionary(
        Type=Name.Annot,
        Subtype=Name.Widget,
        FT=Name.Tx,
        T="Dup",
        V=String("TWO"),
        DV=String("D2"),
        Rect=[100, 100, 200, 200],
        AP=Dictionary(N=ap_two),
    )
    first_ref = pdf.make_indirect(first)
    second_ref = pdf.make_indirect(second)
    pdf.pages[0].Annots = Array([first_ref])
    pdf.pages[1].Annots = Array([second_ref])
    pdf.Root.AcroForm = pdf.make_indirect(
        Dictionary(Fields=Array([first_ref, second_ref]))
    )
    return pdf


def rect_floats(annot) -> list[float]:
    # `pikepdf.Annotation` exposes `.rect`; raw annotation dictionaries expose
    # the `/Rect` key directly.
    obj = getattr(annot, "obj", annot)
    return [float(x) for x in obj.Rect]


# --------------------------------------------------------------------------- #
# Basic contract
# --------------------------------------------------------------------------- #


def test_save_cleared_returns_none_and_creates_file(tmp_path):
    pdf = make_simple_text_pdf()
    out = tmp_path / "cleared.pdf"
    result = Form(pdf).save_cleared(out, fields=("Name",))
    assert result is None
    assert out.is_file()
    # The output is a readable PDF with the same page count.
    with Pdf.open(out) as reopened:
        assert len(reopened.pages) == 1
    pdf.close()


def test_path_accepts_str_and_path(tmp_path):
    pdf = make_simple_text_pdf()
    form = Form(pdf)
    str_out = str(tmp_path / "str.pdf")
    path_out = tmp_path / "path.pdf"
    form.save_cleared(str_out, fields=("Name",))
    form.save_cleared(path_out, fields=("Name",))
    assert Path(str_out).is_file()
    assert path_out.is_file()
    pdf.close()


def test_cleared_field_is_blank_but_still_editable(tmp_path):
    pdf = make_simple_text_pdf()
    form = Form(pdf)
    out = tmp_path / "cleared.pdf"
    form.save_cleared(out, fields=("Name",))

    with Pdf.open(out) as cleared:
        cf = Form(cleared)
        assert "Name" in cf
        field = cf["Name"]
        assert isinstance(field, TextField)
        assert field.value == ""
        assert field.default_value == ""
        raw = field._field.obj
        assert Name.V not in raw
        assert Name.DV not in raw
        assert Name.RV not in raw
        assert Name.AP not in raw
        # Geometry is unchanged.
        widget = cf._acroform.get_annotations_for_field(field._field)[0]
        assert rect_floats(widget) == [72.0, 700.0, 272.0, 730.0]
        # The recipient can fill the field and save again.
        field.value = "Recipient's input"
        refill = tmp_path / "refilled.pdf"
        cleared.save(refill)

    with Pdf.open(refill) as refilled:
        assert Form(refilled)["Name"].value == "Recipient's input"
    pdf.close()


def test_existing_target_raises_file_exists_error(tmp_path):
    pdf = make_simple_text_pdf()
    target = tmp_path / "exists.pdf"
    target.write_bytes(b"%PDF-not-really")
    with pytest.raises(FileExistsError):
        Form(pdf).save_cleared(target, fields=("Name",))
    # The pre-existing file is untouched.
    assert target.read_bytes() == b"%PDF-not-really"
    pdf.close()


# --------------------------------------------------------------------------- #
# Argument and field validation
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "bad_fields",
    [
        None,
        [],
        (),
        "Name",  # a bare string is not a tuple
        ("",),
        ("Name", ""),
        (1,),
        (b"Name",),
        ("Name", "Name"),  # duplicate
    ],
)
def test_invalid_fields_argument_raises_value_error(tmp_path, bad_fields):
    pdf = make_simple_text_pdf()
    with pytest.raises(ValueError):
        Form(pdf).save_cleared(tmp_path / "out.pdf", fields=bad_fields)
    assert not (tmp_path / "out.pdf").exists()
    pdf.close()


def test_field_names_are_case_sensitive(tmp_path):
    pdf = make_simple_text_pdf()
    with pytest.raises(ValueError, match="No form field") as excinfo:
        Form(pdf).save_cleared(tmp_path / "lower.pdf", fields=("name",))
    assert "'name'" in str(excinfo.value)
    assert not (tmp_path / "lower.pdf").exists()
    # The exact case works.
    out = tmp_path / "exact.pdf"
    Form(pdf).save_cleared(out, fields=("Name",))
    assert out.exists()
    pdf.close()


def test_missing_field_raises_value_error_without_output(form_pdf, tmp_path):
    out = tmp_path / "missing.pdf"
    with pytest.raises(ValueError, match="No form field"):
        Form(form_pdf).save_cleared(out, fields=("Does.Not.Exist",))
    assert not out.exists()


@pytest.mark.parametrize("name", ["Check Box3", "Button2", "Group4"])
def test_non_text_field_raises_value_error(form_pdf, tmp_path, name):
    out = tmp_path / "bad-type.pdf"
    with pytest.raises(ValueError, match="/Tx"):
        Form(form_pdf).save_cleared(out, fields=(name,))
    assert not out.exists()


def test_all_hits_with_same_name_must_be_text(form_pdf):
    # Sanity check that the fixture's radio name resolves to button-typed hits
    # whose effective /FT is inherited from the group parent.
    hits = form_pdf.acroform.get_fields_with_qualified_name("Group4")
    assert hits
    for hit in hits:
        assert hit.get_inheritable_field_value("/FT") == Name.Btn


# --------------------------------------------------------------------------- #
# Original document stays untouched
# --------------------------------------------------------------------------- #


def test_original_pdf_and_objects_unchanged_after_success(tmp_path):
    pdf = make_simple_text_pdf()
    form = Form(pdf)
    field = form["Name"]
    widget = form._acroform.get_annotations_for_field(field._field)[0]
    original_ap = widget.obj.AP.N.read_bytes()

    out = tmp_path / "cleared.pdf"
    form.save_cleared(out, fields=("Name",))

    # Pre-fetched field and widget wrappers still expose the original data.
    assert field.value == "Old Value"
    assert field.default_value == "Name Default"
    assert widget.obj.V == String("Old Value")
    assert widget.obj.DV == String("Name Default")
    assert widget.obj.AP.N.read_bytes() == original_ap
    # The original Pdf is still writable through the same Form.
    field.value = "Edited After Export"
    saved_original = tmp_path / "original-resaved.pdf"
    pdf.save(saved_original)
    with Pdf.open(saved_original) as reopened:
        assert Form(reopened)["Name"].value == "Edited After Export"
    pdf.close()


def test_original_pdf_and_objects_unchanged_after_failure(form_pdf, tmp_path):
    f = Form(form_pdf)
    field = f["Text1"]
    field.value = "Before Failed Call"
    widget = f._acroform.get_annotations_for_field(field._field)[0]

    existing = tmp_path / "existing.pdf"
    existing.write_bytes(b"x")

    # Validation failure (unknown name) and pre-existing-target failure must
    # both leave the live document and the fetched objects intact.
    with pytest.raises(ValueError):
        f.save_cleared(tmp_path / "nope.pdf", fields=("Unknown",))
    with pytest.raises(FileExistsError):
        f.save_cleared(existing, fields=("Text1",))

    assert field.value == "Before Failed Call"
    assert widget.obj.V == String("Before Failed Call")
    # The form remains fully usable for reading and writing.
    field.value = "After Failed Call"
    assert f["Text1"].value == "After Failed Call"
    out = tmp_path / "still-writable.pdf"
    form_pdf.save(out)
    with Pdf.open(out) as reopened:
        assert Form(reopened)["Text1"].value == "After Failed Call"


# --------------------------------------------------------------------------- #
# Duplicate names
# --------------------------------------------------------------------------- #


def test_all_fields_with_duplicate_name_are_cleared(tmp_path):
    pdf = make_duplicate_name_pdf()
    out = tmp_path / "dup-cleared.pdf"
    Form(pdf).save_cleared(out, fields=("Dup",))

    with Pdf.open(out) as chk:
        f = Form(chk)
        dup = f["Dup"]
        assert isinstance(dup, list)
        assert len(dup) == 2
        # The proxy reads through to the first field, which is now blank.
        assert dup.value == ""
        assert dup.default_value == ""
        hits = chk.acroform.get_fields_with_qualified_name("Dup")
        assert len(hits) == 2
        for hit in hits:
            assert Name.V not in hit.obj
            assert Name.DV not in hit.obj
            assert Name.RV not in hit.obj
            assert Name.AP not in hit.obj
        # Page assignment, rectangles and per-page order are preserved.
        assert rect_floats(chk.pages[0].Annots[0]) == [0.0, 0.0, 100.0, 100.0]
        assert rect_floats(chk.pages[1].Annots[0]) == [100.0, 100.0, 200.0, 200.0]
    pdf.close()


# --------------------------------------------------------------------------- #
# Shared inheritance and shared appearance streams
# --------------------------------------------------------------------------- #


def test_shared_ancestor_values_are_preserved_on_unselected_fields(tmp_path):
    pdf, refs = make_sharing_pdf()
    form = Form(pdf)
    # An unsaved in-memory edit to the shared default must reach the export.
    pdf.get_object(refs["root"].objgen).DV = String("SHARED_DEFAULT_EDITED")

    out = tmp_path / "sharing.pdf"
    form.save_cleared(out, fields=("SharedRoot.Selected", "Page2Selected"))

    # The live original is unchanged.
    assert form["SharedRoot.Selected"].value == "SELECTED_VALUE"
    assert form["SharedRoot.Unselected"].value == "SHARED_VALUE"

    with Pdf.open(out) as chk:
        cf = Form(chk)
        # Selected fields are blank, including their inherited defaults.
        assert cf["SharedRoot.Selected"].value == ""
        assert cf["SharedRoot.Selected"].default_value == ""
        assert cf["Page2Selected"].value == ""
        assert cf["Page2Selected"].default_value == ""
        # The unselected sibling keeps its effective inherited values, which
        # have been materialized onto its own dictionary.
        unselected = cf["SharedRoot.Unselected"]
        assert unselected.value == "SHARED_VALUE"
        assert unselected.default_value == "SHARED_DEFAULT_EDITED"

        for qname in ("SharedRoot.Selected", "Page2Selected", "SharedRoot"):
            for hit in chk.acroform.get_fields_with_qualified_name(qname):
                assert Name.V not in hit.obj
                assert Name.DV not in hit.obj
                assert Name.RV not in hit.obj
                assert Name.AP not in hit.obj

        unsel_hit = chk.acroform.get_fields_with_qualified_name(
            "SharedRoot.Unselected"
        )[0]
        assert str(unsel_hit.obj.V) == "SHARED_VALUE"
        assert str(unsel_hit.obj.DV) == "SHARED_DEFAULT_EDITED"
        # The shared appearance stream is still present and still referenced
        # by the unselected widget, with its original bytes.
        assert b"SHARED_AP" in unsel_hit.obj.AP.N.read_bytes()

        # Selected widgets detached the shared stream; the stream object itself
        # was not deleted (it is reachable through the unselected widget).
        sel_hit = chk.acroform.get_fields_with_qualified_name("SharedRoot.Selected")[0]
        assert Name.AP not in sel_hit.obj
        p2_hit = chk.acroform.get_fields_with_qualified_name("Page2Selected")[0]
        assert Name.AP not in p2_hit.obj
    pdf.close()


def test_page_content_order_rects_and_non_widget_annotations_preserved(tmp_path):
    pdf, _refs = make_sharing_pdf()
    out = tmp_path / "layout.pdf"
    Form(pdf).save_cleared(out, fields=("SharedRoot.Selected",))

    with Pdf.open(out) as chk:
        # Page bodies are preserved byte-for-byte in decoded form.
        assert b"PAGE_CONTENT_MARKER" in chk.pages[0].Contents.read_bytes()

        page0 = chk.pages[0].Annots
        assert len(page0) == 3
        # Original order: selected widget, unselected widget, text note.
        assert page0[0].Subtype == Name.Widget
        assert page0[1].Subtype == Name.Widget
        assert page0[2].Subtype == Name.Text
        assert rect_floats(page0[0]) == [72.0, 700.0, 272.0, 730.0]
        assert rect_floats(page0[1]) == [72.0, 650.0, 272.0, 680.0]
        # The non-widget annotation is intact.
        note = page0[2]
        assert str(note.Contents) == "NON_WIDGET_NOTE"
        assert str(note.T) == "reviewer"

        page1 = chk.pages[1].Annots
        assert len(page1) == 1
        assert page1[0].Subtype == Name.Widget
        assert rect_floats(page1[0]) == [72.0, 700.0, 272.0, 730.0]
    pdf.close()


def test_unsaved_edits_to_unselected_fields_are_included(dd0293_pdf, tmp_path):
    # Use the real multi-field fixture: fill one text field in memory without
    # saving, then clear a different text field. The unsaved value must appear
    # in the exported copy on the unselected field.
    f = Form(dd0293_pdf)
    edited_name = "form1[0].page1[0].TextField1[0]"
    cleared_name = "form1[0].page1[0].DateField2[0]"
    f[edited_name].value = "UNSAVED_REVIEW_VALUE"

    out = tmp_path / "unsaved.pdf"
    f.save_cleared(out, fields=(cleared_name,))

    with Pdf.open(out) as chk:
        cf = Form(chk)
        assert cf[edited_name].value == "UNSAVED_REVIEW_VALUE"
        assert cf[cleared_name].value == ""
    # The live fixture Pdf still carries the unsaved edit.
    assert f[edited_name].value == "UNSAVED_REVIEW_VALUE"


def test_real_world_pre_filled_text_field_is_cleared(dd0293_pdf, tmp_path):
    # form_dd0293's TextField7 has a non-empty /V, /DV and /AP in the fixture.
    f = Form(dd0293_pdf)
    name = "form1[0].#pageSet[0].Page1[0].TextField7[0]"
    field = f[name]
    assert field.value  # non-empty in the source fixture
    assert field.default_value  # non-empty default in the source fixture
    source_ap_bytes = field._field.obj.AP.N.read_bytes()

    out = tmp_path / "real-cleared.pdf"
    f.save_cleared(out, fields=(name,))

    # Source objects retain their values and appearance.
    assert field.value
    assert field._field.obj.AP.N.read_bytes() == source_ap_bytes

    with Pdf.open(out) as chk:
        cf = Form(chk)
        cleared = cf[name]
        assert cleared.value == ""
        assert cleared.default_value == ""
        raw = cleared._field.obj
        assert Name.V not in raw
        assert Name.DV not in raw
        assert Name.RV not in raw
        assert Name.AP not in raw
        # Other complex form structure is still navigable.
        assert "form1[0].page2[0].TextField4[0]" in cf


def test_real_fixture_generated_appearance_is_detached(form_pdf, tmp_path):
    # Exercising the on-the-fly appearance generator: filling Text1 creates a
    # QPDF-generated appearance stream. (The generator's output is covered by
    # test_form.py::test_default_appearance_generator_text.)
    f = Form(form_pdf, DefaultAppearanceStreamGenerator)
    field = f["Text1"]
    field.value = "SecretReviewData"

    out = tmp_path / "form-cleared.pdf"
    f.save_cleared(out, fields=("Text1",))

    # The live original keeps its value and its appearance dictionary.
    assert field.value == "SecretReviewData"
    assert Name.AP in field._field.obj
    assert Name.V in field._field.obj

    with Pdf.open(out) as chk:
        cf = Form(chk)
        cleared = cf["Text1"]
        assert cleared.value == ""
        assert cleared.default_value == ""
        assert Name.AP not in cleared._field.obj
        # Unselected button fields are unaffected and still functional.
        assert isinstance(cf["Check Box3"], pikepdf.form.CheckboxField)
        assert cf["Check Box3"].checked is False

    # The exported copy remains editable and persistable.
    with Pdf.open(out) as editable:
        Form(editable)["Text1"].value = "Typed by reviewer"
        editable.save(tmp_path / "reviewed.pdf")
    with Pdf.open(tmp_path / "reviewed.pdf") as reviewed:
        assert Form(reviewed)["Text1"].value == "Typed by reviewer"


# --------------------------------------------------------------------------- #
# Write failures and atomic output
# --------------------------------------------------------------------------- #


def test_write_failure_bad_parent_raises_oserror_without_target(tmp_path):
    pdf = make_simple_text_pdf()
    blocker = tmp_path / "a-file-instead-of-directory"
    blocker.write_text("blocker")
    target = blocker / "out.pdf"
    with pytest.raises(OSError):
        Form(pdf).save_cleared(target, fields=("Name",))
    assert not target.exists()
    assert list(tmp_path.glob("*.cleared.tmp")) == []
    pdf.close()


def test_failed_save_cleans_temporary_file(tmp_path, monkeypatch):
    pdf = make_simple_text_pdf()
    original_save = pikepdf.Pdf.save

    def failing_save(self, filename_or_stream=None, **kwargs):
        # Fail only when writing to a path (the export temp file); the
        # in-memory snapshot of the source document still succeeds.
        if isinstance(filename_or_stream, str | os.PathLike):
            raise OSError("simulated disk write failure")
        return original_save(self, filename_or_stream, **kwargs)

    monkeypatch.setattr(pikepdf.Pdf, "save", failing_save)

    target = tmp_path / "out.pdf"
    with pytest.raises(OSError):
        Form(pdf).save_cleared(target, fields=("Name",))
    assert not target.exists()
    assert list(tmp_path.glob("*.cleared.tmp")) == []
    pdf.close()


def test_missing_parent_directory_raises_oserror_without_target(tmp_path):
    pdf = make_simple_text_pdf()
    target = tmp_path / "missing-dir" / "out.pdf"
    with pytest.raises(OSError):
        Form(pdf).save_cleared(target, fields=("Name",))
    assert not target.exists()
    assert not (tmp_path / "missing-dir").exists()
    pdf.close()


def test_repeated_calls_use_independent_copies(tmp_path):
    pdf, _refs = make_sharing_pdf()
    form = Form(pdf)

    out_a = tmp_path / "a.pdf"
    out_b = tmp_path / "b.pdf"
    form.save_cleared(out_a, fields=("SharedRoot.Selected",))
    form.save_cleared(out_b, fields=("Page2Selected",))

    # The live document and its Form cache are never mutated by the exports.
    assert form["SharedRoot.Selected"].value == "SELECTED_VALUE"
    assert form["Page2Selected"].value == "PAGE2_VALUE"
    assert form["SharedRoot.Unselected"].value == "SHARED_VALUE"

    with Pdf.open(out_a) as chk_a:
        cf_a = Form(chk_a)
        assert cf_a["SharedRoot.Selected"].value == ""
        # Page2Selected was not part of call A, so its own value survives.
        assert cf_a["Page2Selected"].value == "PAGE2_VALUE"
        assert not chk_a.check_pdf_syntax()

    with Pdf.open(out_b) as chk_b:
        cf_b = Form(chk_b)
        assert cf_b["Page2Selected"].value == ""
        # SharedRoot.Selected was not part of call B.
        assert cf_b["SharedRoot.Selected"].value == "SELECTED_VALUE"
        assert not chk_b.check_pdf_syntax()

    pdf.close()
