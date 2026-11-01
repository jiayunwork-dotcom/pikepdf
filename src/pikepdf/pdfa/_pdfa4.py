# SPDX-FileCopyrightText: 2026 James R. Barlow
# SPDX-License-Identifier: MPL-2.0

"""Checks and repairs specific to ISO 19005-4:2020 (PDF/A-4, base level).

PDF/A-4 has no conformance levels and is based on ISO 32000-2 (PDF 2.0). Its
rule set differs enough from PDF/A-2/3 that it is checked here directly,
rather than through the schema allowlist:

* the header shall identify a PDF 2.x file (6.1.2-1);
* the XMP identification shall be pdfaid:part 4, pdfaid:rev 2020, with no
  pdfaid:conformance (6.7.3);
* the document information dictionary is allowed only when the catalog has
  /PieceInfo, and may then hold only /ModDate (6.1.3);
* the additional-actions dictionaries of the document, pages and
  annotations may name only E, X, D, U, Fo and Bl (6.6.3-1);
* /FileAttachment annotations are not permitted (6.3.1-1);
* ToUnicode CMaps shall not map to U+0000, U+FEFF or U+FFFE (6.2.10.7-1);
* marked-content /ActualText shall not contain Unicode private-use code
  points (6.2.10.8-1).
"""

from __future__ import annotations

import logging
import warnings
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pikepdf
from pikepdf import Array, Dictionary, Name, Pdf, Stream, String
from pikepdf.pdfa._context import ValidationContext
from pikepdf.pdfa._xmp_rdf import read_packet

if TYPE_CHECKING:
    from pikepdf.models._content_stream import ContentStreamInstructions

log = logging.getLogger(__name__)

PDFAID = 'http://www.aiim.org/pdfa/ns/id/'
_PART = f'{{{PDFAID}}}part'
_CONFORMANCE = f'{{{PDFAID}}}conformance'
_REV = f'{{{PDFAID}}}rev'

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

# Keys permitted in an additional-actions dictionary of the catalog, a
# page or an annotation, per ISO 19005-4 6.6.3.
ALLOWED_AA_KEYS = frozenset({'/E', '/X', '/D', '/U', '/Fo', '/Bl'})

_FORBIDDEN_CODE_UNITS = frozenset({0x0000, 0xFEFF, 0xFFFE})
_BFCHAR_BLOCK = 100  # the PDF specification limits beginbfchar to 100 pairs


def _page_annots(page: pikepdf.Page) -> Array | None:
    annots = page.obj.get(Name.Annots)
    return annots if isinstance(annots, Array) else None


def check_document(ctx: ValidationContext) -> None:
    """Run every PDF/A-4 (base) check, adding findings to ``ctx.report``."""
    _check_header(ctx)
    _check_xmp(ctx)
    _check_docinfo(ctx)
    _check_actions_and_annotations(ctx)
    _check_tounicode(ctx)
    _check_actualtext(ctx)


def _check_header(ctx: ValidationContext) -> None:
    version = ctx.model.version(ctx.pdf)
    try:
        major = int(version.partition('.')[0])
    except ValueError:
        major = 0
    if major != 2:
        ctx.deny(
            RULE_HEADER,
            'header',
            f"file header is %PDF-{version}, but PDF/A-4 requires %PDF-2.x",
        )


def _check_xmp(ctx: ValidationContext) -> None:
    pdf = ctx.pdf
    metadata = pdf.Root.get(Name.Metadata)
    if not isinstance(metadata, Stream):
        ctx.deny(
            RULE_XMP_MISSING,
            'catalog',
            "no XMP metadata declaring PDF/A-4 identification",
        )
        return
    where = f'{ctx.describe(metadata)} (MetadataStream)'
    try:
        raw = metadata.read_bytes()
    except pikepdf.PdfError as e:
        ctx.deny(RULE_XMP_MISSING, where, f"cannot read metadata: {e}")
        return
    try:
        reading = read_packet(raw, ctx.flavour)
    except Exception as e:  # pylint: disable=broad-except
        ctx.deny(RULE_XMP_MISSING, where, f"XMP metadata cannot be read: {e}")
        return
    part = reading.text(_PART)
    if part is None:
        # No PDF/A identification at all; the part/rev/conformance detail
        # checks below presuppose an identification and would only duplicate
        # this finding.
        ctx.deny(
            RULE_XMP_MISSING,
            where,
            "XMP has no pdfaid:part identifying the file as PDF/A-4",
        )
        return
    if part != '4':
        ctx.deny(
            RULE_XMP_PART,
            where,
            f"pdfaid:part is {part!r}, expected '4'",
        )
    if reading.properties.get(_CONFORMANCE) is not None:
        conformance = reading.text(_CONFORMANCE)
        ctx.deny(
            RULE_XMP_CONFORMANCE,
            where,
            f"pdfaid:conformance is {conformance!r}, but PDF/A-4 (base) "
            "shall not declare a conformance level",
        )
    rev = reading.text(_REV)
    if rev != '2020':
        ctx.deny(
            RULE_XMP_REV,
            where,
            f"pdfaid:rev is {rev!r}, expected '2020'",
        )


def _check_docinfo(ctx: ValidationContext) -> None:
    info = ctx.pdf.trailer.get(Name.Info)
    if not isinstance(info, Dictionary):
        return
    where = f'{ctx.describe(info)} (Info)'
    pieceinfo = ctx.pdf.Root.get(Name.PieceInfo)
    if not isinstance(pieceinfo, Dictionary):
        ctx.deny(
            RULE_INFO_NO_PIECEINFO,
            where,
            "a document information dictionary is allowed only when the "
            "catalog contains /PieceInfo",
        )
        return
    keys = set(info.keys())
    if keys != {'/ModDate'} or not isinstance(info.get(Name.ModDate), String):
        ctx.deny(
            RULE_INFO_MODDATE,
            where,
            "with /PieceInfo, the document information dictionary may hold "
            "only /ModDate",
        )


def _check_actions_and_annotations(ctx: ValidationContext) -> None:
    pdf = ctx.pdf
    _check_aa(ctx, pdf.Root.get(Name.AA), 'catalog /AA')
    for pageno, page in enumerate(pdf.pages, start=1):
        _check_aa(ctx, page.obj.get(Name.AA), f'page {pageno} /AA')
        annots = _page_annots(page)
        if annots is None:
            continue
        for annot in annots:
            if not isinstance(annot, Dictionary):
                continue
            _check_aa(
                ctx,
                annot.get(Name.AA),
                f'{ctx.describe(annot)} /AA',
            )
            if annot.get(Name.Subtype) == Name.FileAttachment:
                ctx.deny(
                    RULE_FILE_ATTACHMENT,
                    f'{ctx.describe(annot)} (Annotation)',
                    "FileAttachment annotations are not permitted in PDF/A-4",
                )


def _check_aa(ctx: ValidationContext, aa: pikepdf.Object | None, where: str) -> None:
    if aa is None:
        return
    if not isinstance(aa, Dictionary):
        ctx.deny(
            RULE_ADDITIONAL_ACTIONS,
            where,
            "/AA shall be a dictionary",
        )
        return
    bad = sorted(str(key) for key in aa.keys() if key not in ALLOWED_AA_KEYS)
    if bad:
        ctx.deny(
            RULE_ADDITIONAL_ACTIONS,
            where,
            "additional actions may only be E, X, D, U, Fo and Bl; "
            f"found {', '.join(bad)}",
        )


# --- ToUnicode CMaps ------------------------------------------------------


def _parse(
    obj: pikepdf.Object | pikepdf.Page,
) -> list[ContentStreamInstructions] | None:
    """Tokenize a content stream or CMap; None if it warns or fails to parse."""
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            instructions = pikepdf.parse_content_stream(obj, '')
    except (pikepdf.PdfError, ValueError, TypeError):
        return None
    if caught:
        return None
    return list(instructions)


def _content_instructions(
    obj: pikepdf.Object | pikepdf.Page,
) -> list[ContentStreamInstructions] | None:
    """Tokenize a CMap: every item must be a content instruction."""
    instructions = _parse(obj)
    if instructions is None:
        return None
    if not all(
        isinstance(instruction, pikepdf.ContentStreamInstruction)
        for instruction in instructions
    ):
        return None
    return instructions


def _as_string(obj: object) -> bytes | None:
    return bytes(obj) if isinstance(obj, String) else None


def _range_pairs(low: bytes, high: bytes, third: object) -> list[tuple[bytes, bytes]]:
    """Expand a beginbfrange triple into (source, UTF-16BE destination) pairs."""
    try:
        lo = int.from_bytes(low, 'big')
        hi = int.from_bytes(high, 'big')
    except ValueError:
        return []
    if hi < lo:
        return []
    if isinstance(third, Array):
        pairs: list[tuple[bytes, bytes]] = []
        for offset, entry in enumerate(third):
            code = lo + offset
            if code > hi:
                break
            dst_bytes = _as_string(entry)
            if dst_bytes is not None:
                pairs.append((code.to_bytes(len(low), 'big'), dst_bytes))
        return pairs
    base = _as_string(third)
    if base is None or len(base) < 2 or len(base) % 2:
        return []
    units = [int.from_bytes(base[i : i + 2], 'big') for i in range(0, len(base), 2)]
    pairs = []
    last = units[-1]
    for code in range(lo, hi + 1):
        offset = code - lo
        if last + offset > 0xFFFF:
            break  # not representable as a UTF-16 code unit increment
        dst = b''.join(
            unit.to_bytes(2, 'big') for unit in [*units[:-1], (last + offset) & 0xFFFF]
        )
        pairs.append((code.to_bytes(len(low), 'big'), dst))
    return pairs


@dataclass
class _ToUnicodeData:
    pairs: list[tuple[bytes, bytes]]
    codespace: list[tuple[bytes, bytes]]


def _parse_tounicode(stream: Stream) -> _ToUnicodeData | None:
    """Parse the bfchar/bfrange mappings and codespace ranges of a CMap."""
    instructions = _content_instructions(stream)
    if instructions is None:
        return None
    pairs: list[tuple[bytes, bytes]] = []
    codespace: list[tuple[bytes, bytes]] = []
    for instruction in instructions:
        op = str(instruction.operator)
        operands = instruction.operands
        if op == 'endbfchar':
            for i in range(0, len(operands) - 1, 2):
                src = _as_string(operands[i])
                dst = _as_string(operands[i + 1])
                if src is not None and dst is not None:
                    pairs.append((src, dst))
        elif op == 'endbfrange':
            for i in range(0, len(operands) - 2, 3):
                low, high = _as_string(operands[i]), _as_string(operands[i + 1])
                if low is not None and high is not None:
                    pairs.extend(_range_pairs(low, high, operands[i + 2]))
        elif op == 'endcodespacerange':
            for i in range(0, len(operands) - 1, 2):
                low = _as_string(operands[i])
                high = _as_string(operands[i + 1])
                if low is not None and high is not None:
                    codespace.append((low, high))
    return _ToUnicodeData(pairs, codespace)


def _forbidden_units(dst: bytes) -> set[int]:
    """Return the forbidden UTF-16 code units (0/FEFF/FFFE) in *dst*."""
    if len(dst) % 2:
        return set()
    bad: set[int] = set()
    i = 0
    while i + 1 < len(dst):
        unit = int.from_bytes(dst[i : i + 2], 'big')
        if 0xD800 <= unit <= 0xDBFF and i + 3 < len(dst):
            # A supplementary-plane scalar; neither surrogate half is a
            # code point on its own.
            i += 4
            continue
        if unit in _FORBIDDEN_CODE_UNITS:
            bad.add(unit)
        i += 2
    return bad


def _tounicode_streams(pdf: Pdf) -> list[Stream]:
    """Find the ToUnicode CMap streams of the document."""
    found: dict[tuple[int, int], Stream] = {}
    direct: list[Stream] = []
    for obj in pdf.objects:
        if not isinstance(obj, Dictionary):
            continue
        target = obj.get(Name.ToUnicode)
        if isinstance(target, Stream):
            if target.is_indirect:
                found.setdefault(target.objgen, target)
            else:
                direct.append(target)
        if isinstance(obj, Stream) and obj.stream_dict.get(Name.CMapType) == 2:
            found.setdefault(obj.objgen, obj)
    return [*found.values(), *direct]


def _check_tounicode(ctx: ValidationContext) -> None:
    for stream in _tounicode_streams(ctx.pdf):
        data = _parse_tounicode(stream)
        if data is None:
            continue
        bad: set[int] = set()
        for _src, dst in data.pairs:
            bad.update(_forbidden_units(dst))
        if bad:
            labels = ', '.join(f'U+{unit:04X}' for unit in sorted(bad))
            ctx.deny(
                RULE_TOUNICODE,
                f'{ctx.describe(stream)} (ToUnicode CMap)',
                f"maps character codes to forbidden Unicode value(s): {labels}",
            )


# --- ActualText -------------------------------------------------------------


def _is_pua(code_point: int) -> bool:
    return (
        0xE000 <= code_point <= 0xF8FF
        or 0xF0000 <= code_point <= 0xFFFFD
        or 0x100000 <= code_point <= 0x10FFFD
    )


def _decode_text_string(raw: bytes) -> tuple[str, str] | None:
    """Decode a PDF text string as (text, endianness marker).

    Only UTF-16 strings can express private-use code points; a string in
    PDFDocEncoding is returned as None.
    """
    if raw.startswith(b'\xfe\xff'):
        return raw[2:].decode('utf-16-be', 'ignore'), 'be'
    if raw.startswith(b'\xff\xfe'):
        return raw[2:].decode('utf-16-le', 'ignore'), 'le'
    return None


def _page_properties(page: pikepdf.Page) -> Dictionary:
    try:
        resources = page.get_resources()
    except (TypeError, pikepdf.PdfError):
        resources = None
    if not isinstance(resources, Dictionary):
        return Dictionary()
    properties = resources.get(Name.Properties)
    return properties if isinstance(properties, Dictionary) else Dictionary()


def _marked_property_dicts(
    instructions: list[ContentStreamInstructions], properties: Dictionary
) -> list[tuple[Dictionary, bool]]:
    """Return (property dict, inline?) pairs used by BDC/DP instructions.

    An inline dictionary is part of the content stream and rewritten with it;
    a referenced one lives in the page's /Properties resource dictionary.
    """
    result: list[tuple[Dictionary, bool]] = []
    for instruction in instructions:
        if not isinstance(instruction, pikepdf.ContentStreamInstruction):
            continue
        op = str(instruction.operator)
        if op not in ('BDC', 'DP'):
            continue
        for operand in instruction.operands:
            if isinstance(operand, Dictionary) and not isinstance(operand, Stream):
                result.append((operand, True))
            elif isinstance(operand, Name) and operand in properties:
                referenced = properties[operand]
                if isinstance(referenced, Dictionary) and not isinstance(
                    referenced, Stream
                ):
                    result.append((referenced, False))
    return result


def _actualtext_pua(raw: bytes) -> set[str]:
    decoded = _decode_text_string(raw)
    if decoded is None:
        return set()
    text, _endian = decoded
    return {ch for ch in text if _is_pua(ord(ch))}


def _check_actualtext(ctx: ValidationContext) -> None:
    for pageno, page in enumerate(ctx.pdf.pages, start=1):
        if page.obj.get(Name.Contents) is None:
            continue
        instructions = _parse(page)
        if instructions is None:
            continue
        bad: set[str] = set()
        for props, _inline in _marked_property_dicts(
            instructions, _page_properties(page)
        ):
            actualtext = props.get(Name.ActualText)
            if isinstance(actualtext, String):
                bad.update(_actualtext_pua(bytes(actualtext)))
        if bad:
            labels = ', '.join(f'U+{ord(ch):04X}' for ch in sorted(bad))
            ctx.deny(
                RULE_ACTUALTEXT,
                f'page {pageno} (ActualText)',
                f"marked-content ActualText uses private-use code point(s): {labels}",
            )


# --- Repairs ----------------------------------------------------------------


@dataclass
class PdfA4RepairResult:
    """What `repair_pdfa4` changed in a document.

    Attributes:
        info_removed: True if the trailer /Info dictionary was deleted.
        info_reduced: True if /Info was kept but reduced to /ModDate.
        additional_actions_removed: Number of entries removed from /AA
            dictionaries (including whole malformed /AA dictionaries).
        file_attachments_removed: Number of /FileAttachment annotations
            removed from pages.
        tounicode_mappings_removed: Number of ToUnicode mappings to
            forbidden code points removed.
        actualtext_pua_removed: Number of private-use characters removed
            from marked-content ActualText strings.
    """

    info_removed: bool = False
    info_reduced: bool = False
    additional_actions_removed: int = 0
    file_attachments_removed: int = 0
    tounicode_mappings_removed: int = 0
    actualtext_pua_removed: int = 0

    @property
    def changed(self) -> bool:
        return bool(
            self.info_removed
            or self.info_reduced
            or self.additional_actions_removed
            or self.file_attachments_removed
            or self.tounicode_mappings_removed
            or self.actualtext_pua_removed
        )


def repair_docinfo(pdf: Pdf, result: PdfA4RepairResult) -> None:
    """Make the trailer /Info dictionary conform, or remove it."""
    info = pdf.trailer.get(Name.Info)
    if not isinstance(info, Dictionary):
        return
    pieceinfo = pdf.Root.get(Name.PieceInfo)
    if not isinstance(pieceinfo, Dictionary):
        del pdf.trailer[Name.Info]
        result.info_removed = True
        return
    foreign_keys = [key for key in list(info.keys()) if key != '/ModDate']
    for key in foreign_keys:
        del info[key]
    moddate = info.get(Name.ModDate)
    if not isinstance(moddate, String):
        del pdf.trailer[Name.Info]
        result.info_removed = True
    elif foreign_keys:
        result.info_reduced = True


def _repair_aa_host(host: pikepdf.Object, result: PdfA4RepairResult) -> None:
    """Trim one /AA dictionary in place, removing it if empty or malformed."""
    if not isinstance(host, Dictionary):
        return
    if Name.AA not in host:
        return
    aa = host[Name.AA]
    if not isinstance(aa, Dictionary):
        del host[Name.AA]
        result.additional_actions_removed += 1
        return
    for key in list(aa.keys()):
        if key not in ALLOWED_AA_KEYS:
            del aa[key]
            result.additional_actions_removed += 1
    if not aa.keys():
        del host[Name.AA]


def repair_additional_actions(pdf: Pdf, result: PdfA4RepairResult) -> None:
    """Remove the keys /AA dictionaries may not carry."""
    _repair_aa_host(pdf.Root, result)
    for page in pdf.pages:
        _repair_aa_host(page.obj, result)
        annots = _page_annots(page)
        if annots is None:
            continue
        for annot in annots:
            if isinstance(annot, Dictionary):
                _repair_aa_host(annot, result)


def repair_file_attachments(pdf: Pdf, result: PdfA4RepairResult) -> None:
    """Remove /FileAttachment annotations from every page."""
    for page in pdf.pages:
        annots = _page_annots(page)
        if annots is None:
            continue
        kept = []
        for annot in annots:
            if (
                isinstance(annot, Dictionary)
                and annot.get(Name.Subtype) == Name.FileAttachment
            ):
                result.file_attachments_removed += 1
                continue
            kept.append(annot)
        if len(kept) != len(annots):
            page.obj[Name.Annots] = Array(kept)


def _hex(data: bytes) -> str:
    return '<' + data.hex().upper() + '>'


def _rebuild_tounicode(data: _ToUnicodeData, object_number: int) -> bytes:
    """Serialize ToUnicode mappings as a fresh bfchar-only CMap."""
    seen: set[bytes] = set()
    pairs: list[tuple[bytes, bytes]] = []
    for src, dst in data.pairs:
        if src in seen:
            continue
        seen.add(src)
        pairs.append((src, dst))
    lines = [
        '/CIDInit /ProcSet findresource begin',
        '12 dict begin',
        'begincmap',
        '/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def',
        f'/CMapName /pikepdf-ToUnicode-{object_number} def',
        '/CMapType 2 def',
    ]
    if data.codespace:
        lines.append(f'{len(data.codespace)} begincodespacerange')
        for low, high in data.codespace:
            lines.append(f'{_hex(low)} {_hex(high)}')
        lines.append('endcodespacerange')
    else:
        # Derive a codespace from the source codes used.
        lengths = {len(src) for src, _dst in pairs}
        lines.append(f'{len(lengths)} begincodespacerange')
        for length in sorted(lengths):
            low_hex = _hex(bytes(length))
            high_hex = _hex(b'\xff' * length)
            lines.append(f'{low_hex} {high_hex}')
        lines.append('endcodespacerange')
    for start in range(0, len(pairs), _BFCHAR_BLOCK):
        block = pairs[start : start + _BFCHAR_BLOCK]
        lines.append(f'{len(block)} beginbfchar')
        for src, dst in block:
            lines.append(f'{_hex(src)} {_hex(dst)}')
        lines.append('endbfchar')
    lines.extend(
        [
            'endcmap',
            'CMapName currentdict /CMap defineresource pop',
            'end',
            'end',
        ]
    )
    return ('\n'.join(lines) + '\n').encode('ascii')


def repair_tounicode(pdf: Pdf, result: PdfA4RepairResult) -> None:
    """Drop mappings to forbidden code points from every ToUnicode CMap."""
    for stream in _tounicode_streams(pdf):
        data = _parse_tounicode(stream)
        if data is None:
            continue
        kept = [(src, dst) for src, dst in data.pairs if not _forbidden_units(dst)]
        removed = len(data.pairs) - len(kept)
        if removed <= 0:
            continue
        data.pairs = kept
        object_number = stream.objgen[0] if stream.is_indirect else 0
        stream.write(_rebuild_tounicode(data, object_number))
        result.tounicode_mappings_removed += removed


def _clean_actualtext(raw: bytes) -> bytes | None:
    """Remove PUA code points from a UTF-16 marked-content ActualText string."""
    decoded = _decode_text_string(raw)
    if decoded is None:
        return None
    text, endian = decoded
    cleaned = ''.join(ch for ch in text if not _is_pua(ord(ch)))
    if cleaned == text:
        return None
    if endian == 'be':
        return b'\xfe\xff' + cleaned.encode('utf-16-be')
    return b'\xff\xfe' + cleaned.encode('utf-16-le')


def repair_actualtext(pdf: Pdf, result: PdfA4RepairResult) -> None:
    """Remove private-use code points from marked-content ActualText."""
    for page in pdf.pages:
        if page.obj.get(Name.Contents) is None:
            continue
        instructions = _parse(page)
        if instructions is None:
            continue
        properties = _page_properties(page)
        inline_changed = False
        for props, inline in _marked_property_dicts(instructions, properties):
            actualtext = props.get(Name.ActualText)
            if not isinstance(actualtext, String):
                continue
            raw = bytes(actualtext)
            bad = _actualtext_pua(raw)
            cleaned = _clean_actualtext(raw)
            if cleaned is None:
                continue
            result.actualtext_pua_removed += len(bad)
            props[Name.ActualText] = pikepdf.String(cleaned)
            inline_changed = inline_changed or inline
        if inline_changed:
            page.obj[Name.Contents] = pdf.make_stream(
                pikepdf.unparse_content_stream(instructions)
            )


def repair_pdfa4(pdf: Pdf) -> PdfA4RepairResult:
    """Apply every automatic PDF/A-4 (base) repair, in place.

    Structure and text-equivalent metadata change, never the glyphs drawn:
    the trailer /Info is deleted or reduced to /ModDate, disallowed
    additional-action keys and /FileAttachment annotations are removed,
    ToUnicode mappings to U+0000/U+FEFF/U+FFFE are dropped, and private-use
    code points are removed from marked-content ActualText. The PDF version
    header is produced by the pinned ``force_version='2.0'`` save setting.
    """
    result = PdfA4RepairResult()
    repair_docinfo(pdf, result)
    repair_additional_actions(pdf, result)
    repair_file_attachments(pdf, result)
    repair_tounicode(pdf, result)
    repair_actualtext(pdf, result)
    if result.changed:
        log.debug("PDF/A-4 repairs: %s", result)
    return result
