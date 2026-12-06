# SPDX-FileCopyrightText: 2022 James R. Barlow
# SPDX-License-Identifier: CC0-1.0

from __future__ import annotations

import datetime
import os
from hashlib import md5
from pathlib import Path

import pytest

import pikepdf
from pikepdf import Array, Dictionary, Name, OutlineItem, Pdf, String
from pikepdf._core import AttachedFileSpec


@pytest.fixture
def pal(resources):
    yield Pdf.open(resources / 'pal.pdf')


ATTACHMENT_NAME = 'rle.pdf'


def _gotoe_action(pdf, name, *, with_f=False, nested_target=False, relation=Name.C):
    """Build a /GoToE action dictionary for an embedded-file target."""
    target = Dictionary(R=relation, N=String(name))
    if nested_target:
        # A nested /T means the file is embedded inside another embedded file,
        # so it is not a direct attachment of the current document.
        target.T = Dictionary(R=Name.C, N=String(name))
    action = Dictionary(S=Name.GoToE, T=target)
    if with_f:
        action.F = pdf.make_indirect(Dictionary(Type=Name.Filespec, F=String(name)))
    return action


@pytest.fixture
def linked_pdf(pal, resources):
    """A PDF with two attachments, link annotations and outline actions.

    Includes one matching direct /GoToE action for ``rle.pdf`` alongside a
    variety of non-matching actions, so tests can assert that only the direct
    action for the removed attachment is cleaned up.
    """
    pal.attachments[ATTACHMENT_NAME] = (resources / 'rle.pdf').read_bytes()
    pal.attachments['other.pdf'] = b'other attachment'

    matching = _gotoe_action(pal, ATTACHMENT_NAME)
    link_annotations = [
        # Direct /GoToE for the attachment: this /A must be removed.
        Dictionary(
            Type=Name.Annot,
            Subtype=Name.Link,
            Rect=[0, 0, 10, 10],
            A=matching,
        ),
        # /GoToE with an /F file specification targets another document.
        Dictionary(
            Type=Name.Annot,
            Subtype=Name.Link,
            Rect=[20, 20, 30, 30],
            A=_gotoe_action(pal, ATTACHMENT_NAME, with_f=True),
        ),
        # /GoToE for a different attachment name.
        Dictionary(
            Type=Name.Annot,
            Subtype=Name.Link,
            Rect=[40, 40, 50, 50],
            A=_gotoe_action(pal, 'other.pdf'),
        ),
        # Nested target dictionary: not a direct attachment.
        Dictionary(
            Type=Name.Annot,
            Subtype=Name.Link,
            Rect=[60, 60, 70, 70],
            A=_gotoe_action(pal, ATTACHMENT_NAME, nested_target=True),
        ),
        # A non-/GoToE action must never be touched.
        Dictionary(
            Type=Name.Annot,
            Subtype=Name.Link,
            Rect=[80, 80, 90, 90],
            A=Dictionary(S=Name.URI, URI=String('https://example.com')),
        ),
        # A non-/Link annotation keeps its action even if it would otherwise
        # match.
        Dictionary(
            Type=Name.Annot,
            Subtype=Name.Widget,
            Rect=[100, 100, 110, 110],
            A=_gotoe_action(pal, ATTACHMENT_NAME),
        ),
    ]
    pal.pages[0].Annots = pal.make_indirect(Array(link_annotations))

    with pal.open_outline() as outline:
        matching_item = OutlineItem('Matching', action=matching)
        matching_item.children.append(
            OutlineItem(
                'Matching child',
                action=_gotoe_action(pal, ATTACHMENT_NAME),
            )
        )
        outline.root.append(matching_item)
        outline.root.append(
            OutlineItem('Other', action=_gotoe_action(pal, 'other.pdf'))
        )
    return pal


def _matching_link_annotation(pdf):
    return pdf.pages[0].Annots[0]


def test_attachment_crud(pal, resources, outpdf):
    assert hasattr(pal, 'attachments'), "no attachments interface"
    assert len(pal.attachments) == 0, "test file already has attachments"
    assert 'anything' not in pal.attachments, "attachment interface is quirky"

    rle = resources / 'rle.pdf'
    fs = AttachedFileSpec.from_filepath(pal, rle)
    rle_bytes = rle.read_bytes()

    pal.attachments['rle.pdf'] = fs

    assert len(pal.attachments) == 1, "attachment count not incremented"
    assert 'rle.pdf' in pal.attachments, "attachment filename not registered"
    assert 'rle.pdf' in repr(pal.attachments), "attachment filename not enumerated"

    pal.save(outpdf)

    with Pdf.open(outpdf) as output:
        assert len(output.attachments) == 1, "output had no attachment"
        assert 'rle.pdf' in output.attachments, "filename not present"
        rle_spec = output.attachments['rle.pdf']
        rle_file = rle_spec.get_file()
        assert rle_bytes == rle_file.read_bytes(), (
            "attachment not reproduced bit for bit"
        )

        del output.attachments['rle.pdf']
        assert 'rle.pdf' not in output.attachments, "del failed"
        assert len(output.attachments) == 0, "not removed"

    with Pdf.open(outpdf) as output:
        output.attachments.pop('rle.pdf')


def test_attachment_iter(pal):
    inputs = ['1', '2']

    for input_ in inputs:
        pal.attachments[f'filename {input_}'] = AttachedFileSpec(
            pal, input_.encode('ascii')
        )

    for filename in pal.attachments:
        fileno = filename.replace('filename ', '')
        assert fileno in inputs
        filespec = pal.attachments[filename]
        assert filespec.get_file().read_bytes().decode('ascii') in inputs


def test_filespec_types(pal, resources):
    some_bytes = b'just some bytes'
    some_path = resources / 'rle.pdf'
    assert isinstance(some_path, Path)

    fs_bytes = AttachedFileSpec(pal, some_bytes)
    assert fs_bytes.get_file().read_bytes() == some_bytes
    assert fs_bytes.filename == ''

    fs_path = AttachedFileSpec.from_filepath(pal, some_path)
    assert fs_path.get_file().read_bytes() == some_path.read_bytes()

    with pytest.raises(TypeError):
        fs_path.get_file(pikepdf.Array([1]))


def test_attachment_metadata(pal, data=b'some data', description='test filespec'):
    fs = AttachedFileSpec(pal, data, description=description)

    assert fs.description == description
    fs.description = 'xyz'
    assert fs.description == 'xyz'

    assert fs.relationship == Name.Unspecified
    fs.relationship = Name.Source
    assert fs.relationship == Name.Source

    attached_stream = fs.get_file()
    assert attached_stream.creation_date is None
    assert attached_stream.mod_date is None

    june_1 = datetime.datetime(2021, 6, 1, 1, 2, 3)

    attached_stream.creation_date = june_1
    attached_stream.mod_date = june_1
    assert attached_stream.creation_date == june_1
    assert attached_stream.mod_date == june_1

    assert attached_stream.size == len(data)

    assert attached_stream.mime_type == ''
    attached_stream.mime_type = 'text/plain'
    assert attached_stream.mime_type == 'text/plain'


def test_compound_attachment(pal):
    data = [b'data stream 1', b'data stream 2']
    filename = [b'filename of data stream 1', b'filename of data stream 2']

    fs = AttachedFileSpec(
        pal, data[0], description='test filespec', relationship=Name.Data
    )
    fs.filename = 'compound filespec'
    fs.obj.UF = filename[0]

    # Add another data stream to the underlying object
    fs.obj.EF.F = pal.make_stream(data[1], Type=Name.EmbeddedFile)
    fs.obj.F = filename[1]

    all_filenames = fs.get_all_filenames()
    assert len(all_filenames) == 2
    assert Name.F in all_filenames
    assert Name.UF in all_filenames
    assert all_filenames[Name.UF] == filename[0]
    assert all_filenames[Name.F] == filename[1]

    assert fs.get_file().read_bytes() == data[0]
    assert fs.get_file(Name.UF).read_bytes() == data[0]
    assert fs.get_file(Name.F).read_bytes() == data[1]

    assert fs.get_file().md5 == md5(data[0]).digest()
    assert fs.relationship == Name.Data

    pal.attachments['compound'] = fs


def test_from_str_filepath(pal, outdir):
    foofile = outdir / 'foo'
    foofile.touch()
    fs = AttachedFileSpec.from_filepath(
        pal, str(foofile), description='bar', relationship=Name.Data
    )
    assert os.sep not in fs.filename
    assert 'foo' in repr(fs)
    fs.filename = ''
    assert 'foo' not in repr(fs)
    assert 'AttachedFile' in repr(fs.get_file())
    assert fs.relationship == Name.Data


def test_attach_direct(pal):
    data = b'some data'
    pal.attachments['direct.txt'] = data
    assert pal.attachments['direct.txt'].get_file().read_bytes() == data


def test_remove_embedded_attachment_returns_none(linked_pdf):
    assert linked_pdf.remove_embedded_attachment(ATTACHMENT_NAME) is None
    assert ATTACHMENT_NAME not in linked_pdf.attachments
    # The other attachment is untouched.
    assert 'other.pdf' in linked_pdf.attachments


def test_remove_embedded_attachment_invalid_name(linked_pdf):
    before = set(linked_pdf.attachments)
    for invalid_name in ('', b'rle.pdf', 123, None, 3.14):
        with pytest.raises(ValueError):
            linked_pdf.remove_embedded_attachment(invalid_name)
    # Nothing was modified.
    assert set(linked_pdf.attachments) == before
    annot = _matching_link_annotation(linked_pdf)
    assert Name.A in annot
    with linked_pdf.open_outline() as outline:
        assert outline.root[0].action is not None
        assert outline.root[0].children[0].action is not None


def test_remove_embedded_attachment_missing_name(linked_pdf):
    with pytest.raises(KeyError):
        linked_pdf.remove_embedded_attachment('does-not-exist.pdf')
    # Nothing was modified.
    assert ATTACHMENT_NAME in linked_pdf.attachments
    annot = _matching_link_annotation(linked_pdf)
    assert Name.A in annot
    with linked_pdf.open_outline() as outline:
        assert outline.root[0].action is not None


def test_remove_embedded_attachment_name_is_case_sensitive(linked_pdf):
    with pytest.raises(KeyError):
        linked_pdf.remove_embedded_attachment(ATTACHMENT_NAME.upper())
    assert ATTACHMENT_NAME in linked_pdf.attachments


def test_remove_embedded_attachment_clears_link_actions(linked_pdf):
    annots = linked_pdf.pages[0].Annots
    rects_before = [list(annot.Rect) for annot in annots]

    linked_pdf.remove_embedded_attachment(ATTACHMENT_NAME)

    annots = linked_pdf.pages[0].Annots
    # All annotations and their rectangles survive.
    assert [annot.Subtype for annot in annots] == [
        Name.Link,
        Name.Link,
        Name.Link,
        Name.Link,
        Name.Link,
        Name.Widget,
    ]
    assert [list(annot.Rect) for annot in annots] == rects_before
    # Only the matching direct /GoToE lost its action.
    assert Name.A not in annots[0]
    for index in (1, 2, 3, 4, 5):
        assert Name.A in annots[index]


def test_remove_embedded_attachment_clears_outline_actions(linked_pdf):
    linked_pdf.remove_embedded_attachment(ATTACHMENT_NAME)

    with linked_pdf.open_outline() as outline:
        assert [item.title for item in outline.root] == ['Matching', 'Other']
        matching, other = outline.root
        # Titles, ordering and children are preserved; only the /A is gone.
        assert matching.action is None
        assert len(matching.children) == 1
        assert matching.children[0].title == 'Matching child'
        assert matching.children[0].action is None
        # The non-matching bookmark keeps its action.
        assert other.action is not None


def test_remove_embedded_attachment_survives_save_reopen(linked_pdf, outpdf):
    linked_pdf.remove_embedded_attachment(ATTACHMENT_NAME)
    linked_pdf.save(outpdf)

    with Pdf.open(outpdf) as reopened:
        assert ATTACHMENT_NAME not in reopened.attachments
        assert 'other.pdf' in reopened.attachments
        annots = reopened.pages[0].Annots
        assert Name.A not in annots[0]
        assert all(Name.A in annots[i] for i in (1, 2, 3, 4, 5))
        with reopened.open_outline() as outline:
            assert outline.root[0].action is None
            assert outline.root[0].children[0].action is None
            assert outline.root[1].action is not None


def test_remove_embedded_attachment_blocks_action_revival(linked_pdf, outpdf, tmp_path):
    # A same-named attachment added later must not be opened by stale actions.
    linked_pdf.remove_embedded_attachment(ATTACHMENT_NAME)
    linked_pdf.save(outpdf)

    reattached_path = tmp_path / 'reattached.pdf'
    with Pdf.open(outpdf) as reopened:
        reopened.attachments[ATTACHMENT_NAME] = b'brand new contents'
        reopened.save(reattached_path)

    with Pdf.open(reattached_path) as reattached:
        assert reattached.attachments[ATTACHMENT_NAME].get_file().read_bytes() == (
            b'brand new contents'
        )
        # The old jumps were removed, so they cannot target the new file.
        assert Name.A not in reattached.pages[0].Annots[0]
        with reattached.open_outline() as outline:
            assert outline.root[0].action is None
            assert outline.root[0].children[0].action is None


def test_del_attachment_keeps_legacy_behavior(linked_pdf):
    # Directly deleting via the mapping does not clean up actions.
    del linked_pdf.attachments[ATTACHMENT_NAME]
    assert ATTACHMENT_NAME not in linked_pdf.attachments
    assert Name.A in _matching_link_annotation(linked_pdf)
    with linked_pdf.open_outline() as outline:
        assert outline.root[0].action is not None


def test_remove_embedded_attachment_while_outline_open(linked_pdf):
    with linked_pdf.open_outline() as outline:
        item = outline.root[0]
        child = item.children[0]
        assert item.action is not None
        assert child.action is not None

        linked_pdf.remove_embedded_attachment(ATTACHMENT_NAME)

        # Items read before the removal now report no action.
        assert item.action is None
        assert child.action is None

        # Re-add a same-named attachment and edit the title before exiting.
        linked_pdf.attachments[ATTACHMENT_NAME] = b'reborn'
        item.title = 'Renamed bookmark'

    with linked_pdf.open_outline() as outline:
        # The new title is saved, and the old jump has not come back.
        assert outline.root[0].title == 'Renamed bookmark'
        assert outline.root[0].action is None
        assert outline.root[0].children[0].action is None
        assert outline.root[1].action is not None


def test_remove_then_readd_and_rebuild_action_round_trip(
    linked_pdf, resources, outpdf, tmp_path
):
    # End-to-end usage: remove, edit a bookmark, then build a fresh matching
    # action for a re-added attachment in a later outline context.
    with linked_pdf.open_outline() as outline:
        linked_pdf.remove_embedded_attachment(ATTACHMENT_NAME)
        linked_pdf.attachments[ATTACHMENT_NAME] = (resources / 'rle.pdf').read_bytes()
        outline.root[0].title = 'Renamed bookmark'
    linked_pdf.save(outpdf)

    rebuilt_path = tmp_path / 'rebuilt.pdf'
    with Pdf.open(outpdf) as reopened:
        # Touch attachments on the reopened document before other writes.
        assert ATTACHMENT_NAME in reopened.attachments
        with reopened.open_outline() as outline:
            new_action = Dictionary(
                S=Name.GoToE,
                T=Dictionary(R=Name.C, N=String(ATTACHMENT_NAME)),
            )
            outline.root[0].action = new_action
        reopened.save(rebuilt_path)

    with Pdf.open(rebuilt_path) as final:
        assert ATTACHMENT_NAME in final.attachments
        with final.open_outline() as outline:
            action = outline.root[0].action
            assert action is not None
            assert action.S == Name.GoToE
            assert str(action.T.N) == ATTACHMENT_NAME
            assert outline.root[0].title == 'Renamed bookmark'


def test_remove_embedded_attachment_without_annots_or_outline(pal):
    pal.attachments['lonely.txt'] = b'data'
    assert pal.remove_embedded_attachment('lonely.txt') is None
    assert 'lonely.txt' not in pal.attachments


def test_remove_embedded_attachment_matches_pdf_text_encoding(pal):
    # The /N comparison is a PDF text-string comparison, so a UTF-16BE encoded
    # target name still matches an attachment registered with a Python str.
    pal.attachments['naïve.txt'] = b'data'
    utf16_name = b'\xfe\xff' + 'naïve.txt'.encode('utf-16-be')
    target = Dictionary(R=Name.C, N=String(utf16_name))
    pal.pages[0].Annots = pal.make_indirect(
        Array(
            [
                Dictionary(
                    Type=Name.Annot,
                    Subtype=Name.Link,
                    Rect=[0, 0, 1, 1],
                    A=Dictionary(S=Name.GoToE, T=target),
                )
            ]
        )
    )
    pal.remove_embedded_attachment('naïve.txt')
    assert Name.A not in pal.pages[0].Annots[0]
