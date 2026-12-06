# SPDX-FileCopyrightText: 2025 Claude Code
# SPDX-License-Identifier: CC0-1.0

"""Prepare a filled form for external review by blanking selected text fields.

The sender runs this script on the completed PDF. The exported copy keeps the
selected text boxes (their names, positions and sizes) but drops their current
values, default values and appearance streams, so the recipient can fill them
in a normal PDF reader and return the saved document.

Run from the repository root (as the other examples do), with a pikepdf build
that includes :meth:`pikepdf.form.Form.save_cleared`::

    python examples/save_cleared_for_review.py
"""

from __future__ import annotations

from pathlib import Path

from pikepdf import Pdf
from pikepdf.form import Form

INPUT_PDF = Path("tests/resources/form.pdf")
OUTPUT_PDF = Path("for-external-review.pdf")
RETURNED_PDF = Path("returned-filled.pdf")

# Fully qualified names of the text boxes to leave blank. Names are
# case-sensitive, must be non-empty strings and must not be duplicated; every
# field sharing one of these names is cleared and must be a /Tx text field.
CLEAR_FIELDS: tuple[str, ...] = ("Text1",)


def main() -> None:
    with Pdf.open(INPUT_PDF) as pdf:
        form = Form(pdf)
        # Any unsaved edits already made to `pdf`/`form` are included in the
        # exported copy. The source document itself is never modified.
        form.save_cleared(OUTPUT_PDF, fields=CLEAR_FIELDS)

    print(f"Wrote {OUTPUT_PDF} with fields {CLEAR_FIELDS} cleared")

    # Recipient side: the fields are still reachable by their original names
    # and remain editable. A real recipient would use a PDF reader; here we
    # simulate filling the returned copy with pikepdf.
    with Pdf.open(OUTPUT_PDF) as review_pdf:
        review_form = Form(review_pdf)
        review_form["Text1"].value = "Filled in by the reviewer"
        review_pdf.save(RETURNED_PDF)

    print(f"Reviewer saved their fills to {RETURNED_PDF}")


if __name__ == "__main__":
    main()
