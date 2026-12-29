# Cantus PDF — 0.19.0

Prepare sheet music for the liturgy. Create printable PDFs, organize pages, add editable notes, and assemble music for a service. Processing stays on your computer.

The [recorded Apple Silicon build](docs/qt-release-validation.json) was tested on macOS 26.6.2. The bundle declares macOS 14.0 as its minimum. Compatibility with earlier systems than the one tested still needs verification. A Windows installer and portable build workflow are available. Native Windows 11 acceptance and testing on other Macs remain open.

The desktop app uses Qt throughout: Prepare PDF, PDF notes, Service collection, page editing, Batch, Join and Split. Open the app normally; no terminal or separate runtime installation is needed. Close or Esc returns from expanded page previews.

## What is included

- Open a PDF; enter the target label (default `Preview`, case-insensitive).
- Analyze and show original/output pages side by side.
- Run analysis in a separate process with page progress, cancellation, and a five-minute timeout. Changing options or loading another document cancels stale work.
- Show source printing permissions and the exact security change expected in the exported copy.
- Navigate all pages and export a new PDF.
- Save a page-by-page JSON verification report.
- Preserve the original file; refuse to overwrite any existing output file.
- Retain PDF vector content rather than exporting page images.
- Enable ordinary and high-quality printing automatically in every Clean/Batch export, including when no overlay is found. Print-restricted copies are saved without encryption, opening passwords, or other PDF permission restrictions. Already-printable PDFs retain their existing security. Password-protected inputs still require a valid opening password; passwords are never written to reports.
- Print-only mode preserves page content, including overlays.
- Refuse signed PDFs / detected signature fields.
- Fail closed on unsupported or ambiguous page structures.

All document processing is local. No API key, AI model, OCR engine, subscription, or cloud upload is used. Installing dependencies initially normally needs an Internet connection.

## Run on macOS

Open `dist/Cantus PDF.app`, or copy it to Applications first. The app includes Python and its runtime dependencies. `dist/CantusPDF-macOS-arm64.zip` contains the same app for convenient copying. This local build is ad-hoc signed, not Developer ID signed or notarized.

To rebuild on this Apple Silicon Mac with Python 3.12:

```bash
bash scripts/build_macos.sh
```

The build recipe uses `requirements-build-macos.txt` and `CantusPDF.spec`, runs the tests, verifies the bundle signature, and creates the ZIP. Quit the app before rebuilding because the script replaces generated files in `build/` and `dist/`.

To run directly from source instead:

Use Python 3.12. Open Terminal in this extracted project folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m preview_cleaner
```

Qt is installed with the source dependencies. The CLI does not initialize the desktop UI.

## Run on Windows

The Windows build provides a per-user installer and a portable ZIP, both with all runtime dependencies included. See [Windows release instructions](docs/WINDOWS_RELEASE.md) and the repository’s **Windows build and installer** Actions workflow.

To run from source:

Open PowerShell in the extracted project folder:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m preview_cleaner
```

These commands avoid needing to activate a PowerShell script.

## Desktop workflow

1. Drag one PDF onto **Original PDF** or choose **Open PDF…**. The preview starts automatically. Dropping multiple PDFs opens the Batch queue.
2. Leave **Remove text overlay** checked to remove supported labels, or uncheck it for a print-only copy. The default label is `Preview`.
3. If you changed the options, choose **Refresh preview**.
4. Inspect the original/output panes and page-by-page messages. Navigate to check all pages.
5. Choose **Save copy…** and use a new name, such as `score_printable.pdf`.
6. Optionally choose **File → Save verification report…**. The report records whether PDF security was removed for printing.

A `no_candidate` result means the detector found no supported-looking text, **not** that the page is guaranteed watermark-free. A label may be an image, vector outlines, or another unsupported representation. Some pages can be cleaned while others remain unchanged; the app reports that distinction.

## Command line

```bash
python -m preview_cleaner "/path/to/input.pdf" --inspect
python -m preview_cleaner "/path/to/input.pdf" -o "/path/to/input_cleaned.pdf" --report "/path/to/report.json"
python -m preview_cleaner "/path/to/input.pdf" --print-only -o "/path/to/input_printable.pdf"
```

Optional label: `--text DRAFT`. Detection remains limited to large diagonal text, even when the target label changes.

All CLI exports enable printing. `--print-only` skips overlay removal; `--inspect` remains read-only and reports the current printing permission. This prepares a PDF for printing in your PDF viewer; it does not send a job to a printer.

The CLI returns `0` for a successful inspection or export, `1` for a processing error, `2` for invalid arguments, and `3` when it saved a printable copy with unsupported candidates. A successful export can leave all overlays in place.

## How overlay removal works

When a diagonal `Preview` label has its own text-show instruction in the page's
top-level content, the cleaner can empty just that instruction's text operand.
The score can remain in a separate Form XObject, even where the label overlaps
the notes. The [synthetic test corpus](tests/fixtures/README.md) includes
examples of supported labels and cases the cleaner leaves unchanged.

## Deliberate limits

This is not a universal watermark remover. It supports a narrow, testable class of native PDF text overlays:

- Exact ASCII target label, 1–40 characters, case-insensitive.
- Visually detected size at least 36 pt and diagonal angle 15–75 degrees from horizontal.
- One standalone `Tj` or `TJ` text-show operation in its own `BT...ET` text object, on the top-level page stream.
- Literal, hex, or simple kerning-array strings that decode to the target.

It leaves scanned/image watermarks, text converted to outlines, nested Form-XObject watermarks, annotation stamps, mixed text objects, unknown encodings, inline-image content streams, and ambiguous target occurrences unchanged. In particular, if a page has both a small standalone `Preview` word and a large one, this version may reject the page rather than risk removing the wrong one.

Limits: 100 MB file, 300 pages, 4 MB combined top-level page content. Desktop cleaning and verification run in a separate process with progress and a Cancel button; jobs time out after five minutes. Opening documents and rendering individual preview pages still run in the UI. Temporary job files live in a private local directory and are removed on completion, cancellation, or normal app exit. Resource limits are not a security sandbox. Do not use the prototype as an Internet-facing upload service for untrusted documents.

## Verification and tests

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

The suite covers the PDF backend and Qt interface, including 50 rapid worker
cancellations after UI initialization. Run the GUI tests on a desktop or set
`QT_QPA_PLATFORM=offscreen` for headless checks. The packaged offline diagnostic
checks complete export workflows.

`tests/fixtures` contains only synthetic PDFs from ReportLab, fpdf2, and PyMuPDF, plus a malformed file. Supported fixtures are checked for unchanged graphics and exact rendered pixels outside the removed label. Unsupported fixtures must remain byte-identical. To regenerate the corpus, install `requirements-fixtures.txt` and run `python scripts/generate_fixtures.py`; fixture-generator dependencies are not bundled into the app.

Clean exports check page count, page geometry, encryption and permissions, and
the text, fonts, sizes and positions of non-target content. To inspect a current
report, run the CLI examples above with `--report`. The original 12-page sample
report and Linux validation results are preserved in Git at commit `4c521ccaa267`
under `docs/`.

## Dependency / distribution note

PyMuPDF is available under AGPL and commercial licensing. Before distributing a closed-source application, review those terms or choose another PDF backend. pypdf and Qt/PySide have their own licenses. The generated macOS app bundles runtime dependencies; PyMuPDF and pypdf package metadata and licenses are included. Source installations may use newer dependency versions than the recorded test environment; rerun the tests after installation.

## References

- PyMuPDF low-level stream interfaces: https://pymupdf.readthedocs.io/en/latest/recipes-low-level-interfaces.html
- PyMuPDF document/save APIs: https://pymupdf.readthedocs.io/en/latest/document.html
- PyMuPDF licensing: https://pymupdf.readthedocs.io/en/latest/about.html#license-and-copyright
- pypdf generic objects: https://pypdf.readthedocs.io/en/stable/modules/generic.html
- Qt for Python: https://doc.qt.io/qtforpython-6/
- PyInstaller platform/build model: https://pyinstaller.org/en/stable/operating-mode.html

## Desktop workspaces

**Prepare PDF** compares the original with a verified printable copy. Open one
PDF, preview changes, inspect the pages, then save a new copy. **Expand** opens
a maximized viewer. **Fit width** follows the window size and page width.
Switch between the original and printable copy to compare the same part of
a page. The printable copy becomes available when verification finishes.
Choose **Fit** to show the entire page again. **PDF / security…** opens a
read-only details dialog. Export the verification report through the File menu.
If the preview changes while you choose a filename, Cantus stops the save.
Review the current PDF and save again. Cantus adds `.pdf` or `.json` when
you leave out the extension.
When sending a PDF to Notes or Collection, Cantus checks that the file still
matches the version you reviewed. Reopen the file if another app changed it.
If the destination project changes while you save the printable copy, Cantus
keeps the copy and pauses the transfer. Check the destination and send the
PDF again to use that copy.

**PDF notes** opens one PDF or PNG/JPEG image. Add, select, drag, edit and remove
notes in the Notes inspector. Notes can be printable or private to the project.
To move a note, drag it with the left mouse button and release it on the page.
Press Esc or release outside the page to cancel the move. When switching
pages or songs, wait for the new page to appear before placing a note.
Cropping only changes the visible area. To keep a note out of the exported PDF,
clear **Include in PDF / print**. When reopening an unflattened PDF, use the
Notes list to select a Cantus note outside the crop and move it back into view.
Opening a different file in PDF notes starts a separate project with its own
layout and undo history. A failed import leaves the previous project open.

**Service collection** combines songs with titles, liturgical parts and page
choices. Reorder songs with drag-and-drop or the arrow buttons. Tabs retain their
state while you work in other workspaces.

**Save project** writes a portable `.pcset` containing immutable source snapshots,
editable notes, ordering and layout. **Save as…** creates another project. Projects
reopen even after the original input files move. **Undo** first discards pending
field edits and can then restore up to 30 previous project states. It keeps the
current song, page and note selected when they still exist. Returning to the
last saved version clears the unsaved-change prompt.

If the project changes while a save or import is in progress, Cantus keeps
the newer edits open for review. Save again to include them. Cancelling a save
keeps any file already written and stops the pending switch to another project.

Cantus checks existing projects for external changes
before replacement. If you opened a project through a symbolic link, use
**Save as…** to preserve both the link and its target. **Export PDF…** writes
a separate PDF and leaves originals unchanged.

**Organize / crop pages…** provides thumbnail groups, page ordering, Keep/Omit,
rotation, automatic crop, exact margins and drawn crop. These are reversible
project edits. **Export layout…** controls cover, contents, odd-page starts,
numbering, note flattening and image quality. **Preview final PDF** displays the
output without changing the project. For reduced image quality, compare both
views and choose **Use this quality**. Choose **Apply** to keep the layout, or
**Cancel** to discard it. Changes to the layout require another quality review.
If the project changes while the dialog is open, reopen it to review the
latest edits. Applying unchanged settings leaves the undo history intact.

When you enable page numbering, both the contents list and the page labels
in PDF viewers follow the printed numbers.
Songs before the first numbered page use a label such as **PDF 3** for the
third page of the PDF. With numbering off, the contents list uses physical
page numbers and source labels stay with their pages as you reorder them.
Contents links and new section and song bookmarks open the top of the song
even after cropping or rotating it. Existing bookmarks with explicit page
destinations retain their original position and zoom after page reordering.

## Batch, Join and Split

Open multiple PDFs or choose **Tools → Batch printable copies…**. Shared overlay
options apply to the queue. **Export all…** checks the overlay label when removal
is enabled and opens the folder chooser in the first PDF's folder. If the queue
or active options change before processing starts, review the changes and
select **Export all…** again. Files run sequentially.
Each successful copy uses `<name>-printable.pdf`, with numbered
suffixes to avoid collisions. Batch reserves every input name even if a source
file goes missing. A failed file does not stop later files. Cancelling a password
prompt skips that file. The summary shows how many files were saved, skipped or
failed. Cancelling the batch keeps completed copies. Use Prepare to compare pages before
saving. Batch exports verified copies directly. Finish or stop the batch before
adding more PDFs or clearing the queue.

**Tools → Join PDFs… / Split PDF…** operate independently of cleaning. Join combines
whole PDFs in the chosen order. Split supports every page, every N pages, or
explicit ranges such as `1–3; 4–8; 10`. Split remembers the part size and custom
ranges separately. The plan lists proposed filenames and the number of omitted
pages. If a replacement PDF fails inspection, the previous plan stays open.
After dropping files, wait for the list to update before exporting or choosing
**Organize / crop…**. If the inputs change while you choose a destination,
review the updated list and start the export again.

Join and Split preserve existing page label ranges. Pages without
labels follow their position in the output PDF. Both tools preserve destination
positions and zoom for explicit internal links and bookmarks. Split omits
links to pages outside each part. Export never overwrites existing files.
Completed outputs survive cancellation. When several files have been written,
choose **Saved files…** to see their actual paths, including any renamed copies.
If export stops with an error, this list is available even for a single saved file.
**Organize / crop…** opens the selected source in PDF notes.
If you cancel the transfer or the source has changed, the tool keeps your list
and selection so you can try again.

Music imports and Join/Split accept verified empty lists of attachments,
associated files, scripts, layers and structure elements. Empty forms can
include default appearance and resources, `/NeedAppearances false`,
`/SigFlags 0` and `/CO []`. A page widget or other live data still blocks
import. Interactive forms, XFA and signed PDFs remain unsupported.

The CLI `--inspect` report lists each feature as `empty` (absent or verified
empty), `active` or `unknown`. If Cantus cannot verify a feature, it stops
assembly and music import. Prepare and Batch refuse edits when signatures or
signature fields are present or cannot be ruled out. These checks detect
signature data without verifying the signer's identity.

When you add encrypted PDFs to PDF notes, Service collection, Join or Split,
review the list in the prompt. Choose **Prepare copies** only if you have
permission to use unencrypted copies. Enter the opening password if prompted.
For a mixed selection, **Skip encrypted** imports just the other files.
**Cancel** stops the new import and keeps your existing work.

Prepare keeps text overlays and leaves the originals unchanged. Working copies
have no encryption, opening password or PDF permission restrictions. Join and
Split discard them on removal or close. Music projects keep copies while in use,
including undo history. Saved projects and exported PDFs can contain unencrypted
content. Use the Prepare tab separately to remove supported overlays.
Page content remains vector except deliberately resized
images or rendered annotation appearances. Processing stays local.

## Development and releases

The [code review plan](docs/CODE_REVIEW_PLAN.md) tracks the review by file and
lists the checks for removing obsolete files. The [developer handoff](docs/CODING_AGENT_HANDOFF.md)
describes how to preserve source files and handle cancellation during exports.

`run_app.py` is the sole desktop bundle entry point. `qt_app.py` owns the application.
`qt_prepare.py` supplies the Prepare workspace and shared visual components.
The macOS target is `CantusPDF.spec`. On Windows, `scripts/build_windows.ps1`
builds and tests the package using `CantusPDFWindows.spec`.

`build/`, `dist/`, `.venv-build/` and `tmp/` are local generated folders excluded
from Git. `assets/icon.svg` is the editable icon source; the PNG and ICNS are
regenerated by `scripts/build_icon.py`. Synthetic PDF fixtures live in
`tests/fixtures/`; generator-only dependencies are separate from runtime dependencies.

The release build runs all tests, verifies signing, runs the packaged offline
diagnostic, creates the ZIP and refreshes
[release evidence](docs/qt-release-validation.json) with the exact archive hash,
test counts and source revision/dirty state. The notarization workflow refreshes
the evidence again after stapling and archiving. A local ad-hoc build is not
Developer ID signed or notarized, and local checks do not establish acceptance on
a separate Mac.

See [desktop architecture](docs/QT_DESKTOP.md) and [UI design](docs/UI_DESIGN.md).
The [macOS release instructions](docs/MACOS_RELEASE.md) cover Developer ID signing,
notarization, the built-in `--self-test` diagnostic and checks on a clean Mac.
