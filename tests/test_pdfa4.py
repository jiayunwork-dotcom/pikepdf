# SPDX-FileCopyrightText: 2026 James R. Barlow
# SPDX-License-Identifier: MPL-2.0

"""Tests for the PDF/A-4 (ISO 19005-4:2020, base level) validator and repairs."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pytest

import pikepdf
from pikepdf import Array, Dictionary, Name, Pdf, String
from pikepdf.pdfa import (
    PdfaError,
    check,
    prepare,
    resolve_save_kwargs,
    save,
    validate_written,
)
from pikepdf.pdfa._declare import add_pdfa_metadata
from pikepdf.pdfa._xmp_rdf import Value, read_packet, write_packet

FLAVOUR = '4'
PDFAID_NS = 'http://www.aiim.org/pdfa/ns/id/'
RULE_HEADER = 'ISO_19005_4:6.1.2-1'
RULE_INFO_NO_PIECEINFO = 'ISO_19005_4:6.1.3-4'
RULE_INFO_MODDATE = 'ISO_19005_4:6.1.3-5'
RULE_XMP_MISSING = 'ISO_19005_4:6.7.3-1'
RULE_XMP_PART = 'ISO_19005_4:6.7.3-2'
RULE_XMP_CONFORMANCE = 'ISO_19005_4:6.7.3-3'
RULE_XMP_REV = 'ISO_19005_4:6.7.3-5'
RULE_ADDITIONAL_ACTIONS = 'ISO_19005_4:6.6.3-1'
RULE_FILE_ATTACHMENT = 'ISO_19005_4:6.3.1-1'
RULE_TOUNICODE = 'ISO_19005_4:6.2.10.7-1'
RULE_ACTUALTEXT = 'ISO_19005_4:6.2.10.8-1'


def rule_ids(report) -> set[str]:
    return {f.rule for f in report.findings}


def new_pdf(*, identify: bool = True) -> Pdf:
    """A one-page blank PDF, optionally declared as PDF/A-4."""
    pdf = Pdf.new()
    pdf.add_blank_page(page_size=(612, 792))
    if identify:
        add_pdfa_metadata(pdf, FLAVOUR, 'B')
    return pdf


def set_identification(
    pdf: Pdf,
    *,
    part: str | None = '4',
    rev: str | None = '2020',
    conformance: str | None = None,
) -> None:
    """Rewrite the pdfaid identification properties of the XMP packet."""
    reading = read_packet(pdf.Root.Metadata.read_bytes(), FLAVOUR)
    props = {
        key: value
        for key, value in reading.properties.items()
        if not key.startswith(f'{{{PDFAID_NS}}}')
    }

    def put(name: str, value: str | None) -> None:
        key = f'{{{PDFAID_NS}}}{name}'
        if value is None:
            props.pop(key, None)
        else:
            props[key] = Value('simple', text=value)

    put('part', part)
    put('rev', rev)
    put('conformance', conformance)
    pdf.Root.Metadata.write(write_packet(props))


def save_bytes(pdf: Pdf, **kwargs) -> bytes:
    buffer = BytesIO()
    pdf.save(buffer, **kwargs)
    return buffer.getvalue()


# --------------------------------------------------------------------------
# Flavour
# --------------------------------------------------------------------------


def test_flavour_member():
    flavour = pikepdf.pdfa.Flavour(FLAVOUR)
    assert flavour is pikepdf.pdfa.Flavour.PDFA_4
    assert str(flavour) == '4'
    assert flavour.part == 4
    assert flavour.spec == 'ISO_19005_4'


@pytest.mark.parametrize('value', ['4b', '4e', '4f', '4B'])
def test_flavour_suffixes_invalid(value):
    with pytest.raises(ValueError):
        pikepdf.pdfa.Flavour(value)


# --------------------------------------------------------------------------
# Clean candidate
# --------------------------------------------------------------------------


def test_clean_candidate_passes():
    pdf = new_pdf()
    report = check(pdf, FLAVOUR)
    assert report.passed
    assert report.findings == []


def test_saved_candidate_has_pdf2_header_and_passes():
    data = save_bytes(new_pdf(), **resolve_save_kwargs(FLAVOUR))
    assert data.startswith(b'%PDF-2.')
    report = validate_written(BytesIO(data), FLAVOUR)
    assert report.passed


# --------------------------------------------------------------------------
# 6.1.2-1 file header
# --------------------------------------------------------------------------


def test_header_must_be_pdf2():
    # check() predicts the pinned 2.0 header for the in-memory document;
    # the actual written header is enforced through validate_written.
    data = save_bytes(
        new_pdf(),
        force_version='1.7',
        object_stream_mode=pikepdf.ObjectStreamMode.disable,
    )
    assert data.startswith(b'%PDF-1.7')
    report = validate_written(BytesIO(data), FLAVOUR)
    assert rule_ids(report) == {RULE_HEADER}


# --------------------------------------------------------------------------
# 6.7.3 XMP identification
# --------------------------------------------------------------------------


def test_xmp_missing_entirely():
    pdf = new_pdf()
    del pdf.Root[Name.Metadata]
    assert rule_ids(check(pdf, FLAVOUR)) == {RULE_XMP_MISSING}


def test_xmp_identification_missing():
    pdf = new_pdf()
    set_identification(pdf, part=None, rev=None, conformance=None)
    assert rule_ids(check(pdf, FLAVOUR)) == {RULE_XMP_MISSING}


def test_xmp_wrong_part():
    pdf = new_pdf()
    set_identification(pdf, part='3', conformance=None)
    assert rule_ids(check(pdf, FLAVOUR)) == {RULE_XMP_PART}


def test_xmp_conformance_forbidden():
    pdf = new_pdf()
    set_identification(pdf, conformance='B')
    assert rule_ids(check(pdf, FLAVOUR)) == {RULE_XMP_CONFORMANCE}


def test_xmp_wrong_rev():
    pdf = new_pdf()
    set_identification(pdf, rev='2019', conformance=None)
    assert rule_ids(check(pdf, FLAVOUR)) == {RULE_XMP_REV}


def test_prepare_declares_pdfa4_identification():
    pdf = new_pdf()
    set_identification(pdf, part='2', rev=None, conformance='B')
    result = prepare(pdf, FLAVOUR)
    assert result.pdfa_declared
    reading = read_packet(pdf.Root.Metadata.read_bytes(), FLAVOUR)
    assert reading.properties[f'{{{PDFAID_NS}}}part'].text == '4'
    assert reading.properties[f'{{{PDFAID_NS}}}rev'].text == '2020'
    assert f'{{{PDFAID_NS}}}conformance' not in reading.properties
    assert check(pdf, FLAVOUR).passed


# --------------------------------------------------------------------------
# 6.1.3 document information dictionary
# --------------------------------------------------------------------------


def test_info_forbidden_without_pieceinfo():
    pdf = new_pdf()
    pdf.trailer[Name.Info] = Dictionary(ModDate=String('D:20200101000000Z'))
    assert rule_ids(check(pdf, FLAVOUR)) == {RULE_INFO_NO_PIECEINFO}


def test_info_with_extra_entries_even_without_pieceinfo():
    pdf = new_pdf()
    pdf.trailer[Name.Info] = Dictionary(
        Title=String('Hi'), ModDate=String('D:20200101000000Z')
    )
    # 6.1.3-4 takes precedence: without /PieceInfo no /Info is allowed at all
    assert rule_ids(check(pdf, FLAVOUR)) == {RULE_INFO_NO_PIECEINFO}


def test_info_with_pieceinfo_must_be_moddate_only():
    pdf = new_pdf()
    pdf.Root.PieceInfo = Dictionary(SomeApp=Dictionary())
    pdf.trailer[Name.Info] = Dictionary(
        ModDate=String('D:20200101000000Z'), Title=String('Hi')
    )
    assert rule_ids(check(pdf, FLAVOUR)) == {RULE_INFO_MODDATE}


def test_info_moddate_only_with_pieceinfo_passes():
    pdf = new_pdf()
    pdf.Root.PieceInfo = Dictionary(SomeApp=Dictionary())
    pdf.trailer[Name.Info] = Dictionary(ModDate=String('D:20200101000000Z'))
    assert check(pdf, FLAVOUR).passed


def test_prepare_removes_info_without_pieceinfo():
    pdf = new_pdf()
    pdf.trailer[Name.Info] = Dictionary(
        Title=String('Hi'), Author=String('Me'), ModDate=String('D:20200101000000Z')
    )
    result = prepare(pdf, FLAVOUR)
    assert result.docinfo_removed
    assert not result.docinfo_reduced
    assert Name.Info not in pdf.trailer
    assert check(pdf, FLAVOUR).passed


def test_prepare_reduces_info_with_pieceinfo():
    pdf = new_pdf()
    pdf.Root.PieceInfo = Dictionary(SomeApp=Dictionary())
    pdf.trailer[Name.Info] = Dictionary(
        Title=String('Hi'), ModDate=String('D:20200101000000Z')
    )
    result = prepare(pdf, FLAVOUR)
    assert result.docinfo_reduced
    assert not result.docinfo_removed
    assert list(pdf.trailer[Name.Info].keys()) == [Name.ModDate]
    assert check(pdf, FLAVOUR).passed
    # A conforming /Info is left untouched by a second prepare
    again = prepare(pdf, FLAVOUR)
    assert not again.docinfo_reduced
    assert not again.docinfo_removed


# --------------------------------------------------------------------------
# 6.6.3-1 additional actions
# --------------------------------------------------------------------------


def test_additional_actions_whitelist():
    pdf = new_pdf()
    js_action = Dictionary(S=Name.JavaScript, JS=String('app.beep()'))
    pdf.Root.AA = Dictionary(
        E=js_action,
        X=Dictionary(),
        D=Dictionary(),
        U=Dictionary(),
        Fo=Dictionary(),
        Bl=Dictionary(),
    )
    pdf.pages[0].obj.AA = Dictionary(E=js_action)
    annot = pdf.make_indirect(
        Dictionary(Subtype=Name.Text, Rect=[0, 0, 10, 10], AA=Dictionary(U=js_action))
    )
    pdf.pages[0].obj.Annots = Array([annot])
    assert check(pdf, FLAVOUR).passed


@pytest.mark.parametrize(
    'host,key',
    [
        ('document', 'WS'),
        ('page', 'O'),
        ('page', 'C'),
        ('annotation', 'PC'),
        ('annotation', 'PV'),
    ],
)
def test_additional_actions_forbidden_keys(host, key):
    pdf = new_pdf()
    bad = Dictionary(S=Name.JavaScript, JS=String('x'))
    if host == 'document':
        pdf.Root.AA = Dictionary(**{key: bad, 'E': Dictionary()})
    elif host == 'page':
        pdf.pages[0].obj.AA = Dictionary(**{key: bad})
    else:
        annot = pdf.make_indirect(
            Dictionary(
                Subtype=Name.Text, Rect=[0, 0, 10, 10], AA=Dictionary(**{key: bad})
            )
        )
        pdf.pages[0].obj.Annots = Array([annot])
    findings = check(pdf, FLAVOUR).findings
    assert [f.rule for f in findings] == [RULE_ADDITIONAL_ACTIONS]


def test_javascript_actions_are_allowed():
    pdf = new_pdf()
    # A plain JavaScript link annotation action is not an additional action
    annot = pdf.make_indirect(
        Dictionary(
            Subtype=Name.Link,
            Rect=[0, 0, 10, 10],
            A=Dictionary(S=Name.JavaScript, JS=String('app.beep()')),
        )
    )
    pdf.pages[0].obj.Annots = Array([annot])
    js = pdf.make_indirect(Dictionary(S=Name.JavaScript, JS=String('1+1')))
    pdf.Root.Names = Dictionary(JavaScript=Dictionary(Names=Array([String('doc'), js])))
    assert check(pdf, FLAVOUR).passed


def test_prepare_trims_additional_actions_and_keeps_javascript():
    pdf = new_pdf()
    allowed = Dictionary(S=Name.JavaScript, JS=String('app.beep()'))
    pdf.Root.AA = Dictionary(WS=Dictionary(S=Name.JavaScript), E=allowed)
    pdf.pages[0].obj.AA = Dictionary(C=Dictionary(), X=Dictionary())
    annot = pdf.make_indirect(
        Dictionary(
            Subtype=Name.Text,
            Rect=[0, 0, 10, 10],
            AA=Dictionary(PO=Dictionary(), U=Dictionary()),
        )
    )
    js = pdf.make_indirect(Dictionary(S=Name.JavaScript, JS=String('1+1')))
    pdf.Root.Names = Dictionary(JavaScript=Dictionary(Names=Array([String('doc'), js])))
    pdf.pages[0].obj.Annots = Array([annot])
    result = prepare(pdf, FLAVOUR)
    assert result.additional_actions_removed == 3
    assert list(pdf.Root.AA.keys()) == [Name.E]
    assert list(pdf.pages[0].obj.AA.keys()) == [Name.X]
    assert list(pdf.pages[0].obj.Annots[0].AA.keys()) == [Name.U]
    # Document-level JavaScript is permitted in PDF/A-4 and must survive
    assert pdf.Root.Names.JavaScript.Names[1].JS == String('1+1')
    assert check(pdf, FLAVOUR).passed


# --------------------------------------------------------------------------
# 6.3.1-1 FileAttachment annotations
# --------------------------------------------------------------------------


def test_fileattachment_annotation_forbidden():
    pdf = new_pdf()
    filespec = Dictionary(Type=Name.Filespec, F=String('attachment.bin'))
    annot = pdf.make_indirect(
        Dictionary(
            Subtype=Name.FileAttachment,
            Rect=[0, 0, 10, 10],
            FS=filespec,
        )
    )
    other = pdf.make_indirect(Dictionary(Subtype=Name.Text, Rect=[0, 0, 10, 10]))
    pdf.pages[0].obj.Annots = Array([annot, other])
    findings = check(pdf, FLAVOUR).findings
    assert [f.rule for f in findings] == [RULE_FILE_ATTACHMENT]


def test_prepare_removes_file_attachments():
    pdf = new_pdf()
    filespec = Dictionary(Type=Name.Filespec, F=String('attachment.bin'))
    attachment = pdf.make_indirect(
        Dictionary(Subtype=Name.FileAttachment, Rect=[0, 0, 10, 10], FS=filespec)
    )
    link = pdf.make_indirect(Dictionary(Subtype=Name.Link, Rect=[0, 0, 10, 10]))
    pdf.pages[0].obj.Annots = Array([attachment, link])
    result = prepare(pdf, FLAVOUR)
    assert result.file_attachments_removed == 1
    subtypes = [a.Subtype for a in pdf.pages[0].obj.Annots]
    assert subtypes == [Name.Link]
    assert check(pdf, FLAVOUR).passed


# --------------------------------------------------------------------------
# 6.2.10.7-1 ToUnicode
# --------------------------------------------------------------------------


def make_tounicode_cmap(
    bfchar: tuple[str, str] | None = None,
    bfrange: tuple[str, str, str] | None = None,
) -> bytes:
    lines = [
        '/CIDInit /ProcSet findresource begin',
        '12 dict begin',
        'begincmap',
        '/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def',
        '/CMapName /TU def',
        '/CMapType 2 def',
        '1 begincodespacerange',
        '<00> <FF>',
        'endcodespacerange',
    ]
    if bfchar:
        lines.append(f'{len(bfchar)} beginbfchar')
        for src, dst in bfchar:
            lines.append(f'<{src}> <{dst}>')
        lines.append('endbfchar')
    if bfrange:
        lines.append(f'{len(bfrange)} beginbfrange')
        for low, high, dst in bfrange:
            lines.append(f'<{low}> <{high}> <{dst}>')
        lines.append('endbfrange')
    lines += [
        'endcmap',
        'CMapName currentdict /CMap defineresource pop',
        'end',
        'end',
    ]
    return ('\n'.join(lines) + '\n').encode()


def attach_tounicode(pdf: Pdf, cmap: bytes) -> pikepdf.Stream:
    stream = pdf.make_stream(cmap)
    font = pdf.make_indirect(
        Dictionary(Type=Name.Font, Subtype=Name.Type0, ToUnicode=stream)
    )
    pdf.pages[0].obj.Resources = Dictionary(Font=Dictionary(F1=font))
    return stream


@pytest.mark.parametrize('dst', ['0000', 'FEFF', 'FFFE'])
def test_tounicode_forbidden_destinations(dst):
    pdf = new_pdf()
    cmap = make_tounicode_cmap(bfchar=(('01', '0041'), ('02', dst)))
    attach_tounicode(pdf, cmap)
    assert rule_ids(check(pdf, FLAVOUR)) == {RULE_TOUNICODE}


def test_tounicode_forbidden_in_bfrange():
    pdf = new_pdf()
    cmap = make_tounicode_cmap(bfrange=(('10', '12', 'FEFF'),))
    attach_tounicode(pdf, cmap)
    assert rule_ids(check(pdf, FLAVOUR)) == {RULE_TOUNICODE}


def test_tounicode_surrogate_pair_destination_passes():
    # D83D DE00 is U+1F600: neither 16-bit unit alone is forbidden
    pdf = new_pdf()
    cmap = make_tounicode_cmap(bfchar=(('01', 'D83DDE00'),))
    attach_tounicode(pdf, cmap)
    assert check(pdf, FLAVOUR).passed


def test_prepare_rewrites_tounicode_dropping_bad_mappings():
    pdf = new_pdf()
    cmap = make_tounicode_cmap(
        bfchar=(('01', '0041'), ('02', 'FEFF'), ('03', '0000')),
        bfrange=(('10', '12', 'FFFE'),),
    )
    stream = attach_tounicode(pdf, cmap)
    # bfchar: 02->FEFF and 03->0000 removed; bfrange expands to FFFE
    # (removed), FFFF (kept) and 0x0000 which the increment cannot reach
    # (also dropped)
    result = prepare(pdf, FLAVOUR)
    assert result.tounicode_mappings_removed == 3
    rewritten = stream.read_bytes().decode()
    assert '<01> <0041>' in rewritten
    assert '<11> <FFFF>' in rewritten
    assert 'FEFF' not in rewritten
    assert 'FFFE' not in rewritten
    assert '<02>' not in rewritten
    assert '<03>' not in rewritten
    assert '<10>' not in rewritten
    assert '<12>' not in rewritten
    assert check(pdf, FLAVOUR).passed


# --------------------------------------------------------------------------
# 6.2.10.8-1 ActualText
# --------------------------------------------------------------------------


def actualtext_stream(pdf: Pdf, text: str) -> bytes:
    raw = text.encode('utf-16-be').hex().upper().encode()
    original = b'/Span << /ActualText <' + raw + b'> >> BDC EMC '
    pdf.pages[0].obj.Contents = pdf.make_stream(original)
    return original


@pytest.mark.parametrize(
    'codepoints',
    [
        [0xE000],
        [0xF8FF],
        [0xF0000],
        [0xFFFFD],
        [0x100000],
        [0x10FFFD],
    ],
)
def test_actualtext_pua_forbidden(codepoints):
    pdf = new_pdf()
    actualtext_stream(pdf, '\ufeff' + ''.join(chr(c) for c in codepoints))
    assert rule_ids(check(pdf, FLAVOUR)) == {RULE_ACTUALTEXT}


def test_actualtext_non_pua_passes():
    pdf = new_pdf()
    actualtext_stream(pdf, '\ufeffA\u00d7\U0001f600')
    assert check(pdf, FLAVOUR).passed


def test_actualtext_pua_boundaries():
    pdf = new_pdf()
    # U+D7FF is not private use; U+E000 is
    actualtext_stream(pdf, '\ufeff\ud7ff\ue000')
    assert rule_ids(check(pdf, FLAVOUR)) == {RULE_ACTUALTEXT}
    result = prepare(pdf, FLAVOUR)
    assert result.actualtext_pua_removed == 1
    assert check(pdf, FLAVOUR).passed


def test_prepare_strips_inline_actualtext_pua():
    pdf = new_pdf()
    actualtext_stream(pdf, '\ufeffA\ue000B')
    result = prepare(pdf, FLAVOUR)
    assert result.actualtext_pua_removed == 1
    instructions = pikepdf.parse_content_stream(pdf.pages[0])
    texts = [
        operands[1].ActualText
        for operands, operator in instructions
        if str(operator) == 'BDC' and Name.ActualText in operands[1]
    ]
    assert texts == [String('\ufeffAB'.encode('utf-16-be'))]
    assert check(pdf, FLAVOUR).passed


def test_prepare_strips_actualtext_pua_in_properties_reference():
    pdf = new_pdf()
    properties = pdf.make_indirect(
        Dictionary(ActualText=String('\ufeffA\uf000B'.encode('utf-16-be')))
    )
    resources = pdf.pages[0].obj.get('/Resources', Dictionary())
    resources[Name.Properties] = Dictionary(MCp=properties)
    pdf.pages[0].obj.Resources = resources
    original = b'BT /Span /MCp BDC (x) Tj EMC ET'
    pdf.pages[0].obj.Contents = pdf.make_stream(original)
    result = prepare(pdf, FLAVOUR)
    assert result.actualtext_pua_removed == 1
    assert bytes(properties.ActualText) == '\ufeffAB'.encode('utf-16-be')
    # Referenced properties change needs no content-stream rewrite
    assert pdf.pages[0].obj.Contents.read_bytes() == original
    assert check(pdf, FLAVOUR).passed


def test_prepare_strips_actualtext_pua_utf16le():
    pdf = new_pdf()
    raw = ('\ufeff' + 'A\ue000').encode('utf-16-le')
    pdf.pages[0].obj.Contents = pdf.make_stream(
        b'/Span << /ActualText <' + raw.hex().upper().encode() + b'> >> BDC EMC'
    )
    result = prepare(pdf, FLAVOUR)
    assert result.actualtext_pua_removed == 1
    assert check(pdf, FLAVOUR).passed


def test_prepare_leaves_clean_page_contents_untouched():
    pdf = new_pdf()
    original = actualtext_stream(pdf, '\ufeffplain text')
    prepare(pdf, FLAVOUR)
    assert pdf.pages[0].obj.Contents.read_bytes() == original


# --------------------------------------------------------------------------
# prepare / save end to end
# --------------------------------------------------------------------------


def test_prepare_then_save_end_to_end():
    pdf = new_pdf()
    set_identification(pdf, part='2', rev=None, conformance='B')
    pdf.trailer[Name.Info] = Dictionary(Title=String('Hi'))
    pdf.Root.AA = Dictionary(WS=Dictionary(S=Name.JavaScript))
    attachment = pdf.make_indirect(
        Dictionary(
            Subtype=Name.FileAttachment,
            Rect=[0, 0, 10, 10],
            FS=Dictionary(Type=Name.Filespec, F=String('x.bin')),
        )
    )
    pdf.pages[0].obj.Annots = Array([attachment])
    cmap = make_tounicode_cmap(bfchar=(('01', 'FEFF'),))
    attach_tounicode(pdf, cmap)
    actualtext_stream(pdf, '\ufeffx\ue000')

    result = prepare(pdf, FLAVOUR)
    assert result.changed
    assert check(pdf, FLAVOUR).passed
    assert prepare(pdf, FLAVOUR).changed is False

    buffer = BytesIO()
    report = save(pdf, buffer, FLAVOUR, repair=False)
    assert report.passed
    data = buffer.getvalue()
    assert data.startswith(b'%PDF-2.')
    assert validate_written(BytesIO(data), FLAVOUR).passed


def test_save_repairs_by_default(tmp_path: Path):
    out = tmp_path / 'out.pdf'
    report = save(new_pdf(identify=False), out, FLAVOUR)
    assert report.passed
    assert out.read_bytes().startswith(b'%PDF-2.')


def test_failed_save_leaves_path_untouched(tmp_path: Path):
    out = tmp_path / 'out.pdf'
    save(new_pdf(), out, FLAVOUR)
    original = out.read_bytes()

    bad = new_pdf()
    set_identification(bad, part='2', rev=None, conformance='B')
    with pytest.raises(PdfaError):
        save(bad, out, FLAVOUR, repair=False)
    assert out.read_bytes() == original


def test_failed_save_leaves_stream_untouched():
    stream = BytesIO(b'pre-existing contents that must survive')
    bad = new_pdf()
    set_identification(bad, part='2', rev=None, conformance='B')
    with pytest.raises(PdfaError):
        save(bad, stream, FLAVOUR, repair=False)
    assert stream.getvalue() == b'pre-existing contents that must survive'
