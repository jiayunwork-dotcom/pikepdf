# SPDX-FileCopyrightText: 2025 James R. Barlow
# SPDX-License-Identifier: MPL-2.0

"""Helpers for removing embedded files and the references that point at them.

PDF documents may reference embedded files through ``/GoToE`` actions attached
to link annotations and outline items (bookmarks). When an embedded file is
removed without cleaning up those actions, a later attachment registered under
the same name silently becomes the new target of every stale action. This
module removes an embedded file together with the actions that target it
directly.
"""

from __future__ import annotations

from pikepdf.objects import Array, Dictionary, Name, Object, String

__all__ = ['remove_embedded_attachment']


def _is_direct_gotoe(action: Object, name: str) -> bool:
    """Return True if *action* is a /GoToE targeting the embedded file *name*.

    A direct target, per PDF 1.7 section 12.6.4.4, is an action with:

    * ``/S`` equal to ``/GoToE``,
    * no ``/F`` entry (so the target is the current document),
    * a ``/T`` target dictionary whose ``/R`` is ``/C`` (the child is an
      embedded file), whose ``/N`` is a PDF string equal to *name*, and which
      contains no nested ``/T`` dictionary (so the target is a direct
      attachment rather than a file nested inside another embedded file).
    """
    if not isinstance(action, Dictionary):
        return False
    if action.get(Name.S) != Name.GoToE:
        return False
    if Name.F in action:
        return False
    target = action.get(Name.T)
    if not isinstance(target, Dictionary):
        return False
    if target.get(Name.R) != Name.C:
        return False
    if Name.T in target:
        # A nested target dictionary means the file is embedded inside another
        # embedded file, so it is not a direct attachment of this document.
        return False
    target_name = target.get(Name.N)
    if not isinstance(target_name, String):
        return False
    return str(target_name) == name


def _remove_matching_link_actions(pdf, name: str) -> None:
    """Remove matching /A actions from /Link annotations on every page.

    The annotations themselves, including their rectangles, are retained.
    """
    for page in pdf.pages:
        annots = page.obj.get(Name.Annots)
        if not isinstance(annots, Array):
            continue
        for annot in annots:
            if not isinstance(annot, Dictionary):
                continue
            if annot.get(Name.Subtype) != Name.Link:
                continue
            action = annot.get(Name.A)
            if action is not None and _is_direct_gotoe(action, name):
                del annot.A


def _walk_outline_items(node: Dictionary):
    """Yield every outline item dictionary beneath *node*, including *node*."""
    current = node.get(Name.First)
    while isinstance(current, Dictionary):
        yield current
        first_child = current.get(Name.First)
        if isinstance(first_child, Dictionary):
            yield from _walk_outline_items(current)
        next_node = current.get(Name.Next)
        if next_node is None:
            return
        if not isinstance(next_node, Dictionary):
            return
        current = next_node


def _remove_matching_outline_actions(pdf, name: str) -> None:
    """Remove matching /A actions from the document's outline (bookmark) tree.

    Titles, ordering and nested items are left untouched.
    """
    root = pdf.Root
    if Name.Outlines not in root:
        return
    outlines = root.Outlines
    if not isinstance(outlines, Dictionary):
        return
    for item in _walk_outline_items(outlines):
        action = item.get(Name.A)
        if action is not None and _is_direct_gotoe(action, name):
            del item.A


def remove_embedded_attachment(pdf, name: str) -> None:
    """Remove an embedded attachment and stale actions that point at it.

    Deletes the attachment registered as *name* from
    :attr:`pikepdf.Pdf.attachments`, and removes every ``/GoToE`` action that
    targets that attachment directly, both from ``/Link`` annotations on the
    document's pages and from the outline (bookmark) tree. Link annotations
    (including their rectangles) and outline titles, ordering and children are
    preserved; only the matching actions are removed.

    Args:
        pdf: The :class:`pikepdf.Pdf` to modify.
        name: Case-sensitive, non-empty name of the attachment to remove.

    Raises:
        ValueError: If *name* is not a non-empty string. Nothing is modified
            in that case.
        KeyError: If no attachment is registered under *name*. Nothing is
            modified in that case.
    """
    if not isinstance(name, str) or not name:
        raise ValueError("Attachment name must be a non-empty, case-sensitive string")
    if name not in pdf.attachments:
        raise KeyError(name)

    # Remove the attachment first; all validation above means the remaining
    # operations cannot fail, so a failure never leaves a half-cleaned state.
    del pdf.attachments[name]

    _remove_matching_link_actions(pdf, name)
    _remove_matching_outline_actions(pdf, name)

    # Keep any currently open outline editing contexts in sync with the
    # document so that OutlineItems read before this call report action=None
    # and do not resurrect the removed action on exit.
    for outline in list(getattr(pdf, '_open_outlines', ())):
        outline._on_embedded_attachment_removed(name)
