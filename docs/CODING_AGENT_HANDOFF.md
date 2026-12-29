# Coding-agent handoff — Cantus PDF 0.19.0

## Scope

Cantus PDF is a local macOS and Windows desktop app for preparing, annotating and
assembling sheet music. See [desktop architecture](QT_DESKTOP.md) and the
[review log](CODE_REVIEW_PLAN.md). Use synthetic or authorized documents only.
Preserve the standalone CLI and both packaged worker entry points.

## Important invariants

- Original source is immutable. Output path cannot replace an existing file or resolve to the source.
- Keep copyright/attribution text, edition footer, metadata, page order, boxes, rotation, vector geometry, and fonts.
- Never remove a target word just because it appears in ordinary text.
- Never use rectangular PDF redaction to remove an overlapping watermark.
- No automatic cloud upload, paid AI service, OCR, or image rasterization of exported pages.
- Clean/Batch exports enable ordinary and high-quality printing. Print-restricted copies remove encryption, opening passwords, and other permission restrictions; already-printable copies preserve security. Report this explicitly. No password guessing. Signed PDFs remain blocked.
- Verify resulting content and distinguish removed / unchanged / unsupported / failed.
- Runtime and tests must use synthetic or authorized fixtures. Do not publish the user's example score as a public test fixture.

## Implementation caveats

The offset parser uses `pypdf.generic.read_object`, not a raw global regex. Unrelated page-stream bytes are retained. Inline-image streams are rejected. A replacement stream is page-local to avoid mutating shared input streams. The entire document is rewritten during export, so file IDs and structural containers can change; do not assert byte-identical PDFs or preserved digital signatures.

Text fingerprint validation protects text content and position, but is not proof of arbitrary graphics equivalence for every PDF. Maintain independent stream checks and add rendered-diff tests with known allowable change masks. Historical sample reports are in Git at `4c521ccaa267`.

The UI uses PySide6 Essentials. `qt_app.py` owns persistent workspace tabs, shared processing gates and application lifetime. Cleaning and verification run in headless subprocesses with progress, cancellation, timeouts and private temporary files. Music preview/save/export operations also use workers.

## Worker and output lifecycle

- Start workers as headless subprocesses. Preserve the macOS spawn path, the
  hidden Windows worker, stdin password transport, private files and timeouts.
  Avoid concurrent PDF processing in GUI threads. Keep the explicit Qt window
  destruction after event-loop exit.
- A progress handler can cancel a worker and start another before the next
  message in the same poll. Stop reading the old result in that case. Apply
  completed results and run cleanup before announcing idle. A failed callback
  must leave any new worker running. After a close prompt, check the identity
  of the active worker or the whole batch before cancelling it.
- Check Batch options and queued paths after folder selection and again after
  acquiring the processing slot, since stopping a preview can change the queue.
  Include pending drops. Ignore stale folder, password and close dialog responses.
  Advance the batch index before notifying the list about a completed file so
  cancellation preserves its status. Reserve all input paths, including missing
  files. Process files sequentially and continue after an individual failure.
- When saving a printable copy or report, check the device and inode after
  closing the file and before deleting an incomplete output on failure.
- Keep Prepare saves tied to the verified result that opened the dialog.
  Ignore outdated file and password prompts. A cancelled save must also stop
  the pending transfer to Notes or Collection. Fit pages on display and resize.
  A delayed fit can override manual zoom or access a destroyed view.
- Keep the expanded viewer's printable option in sync with verification.
  Detach the viewer before replacing or closing its document. Keep the
  vertical offset when comparing the same page in Fit width mode.
- Keep encrypted PDFs out of direct assembly and music processing. The desktop
  import prompt authorizes Prepare for the selected source hashes only. Reuse
  clean with overlay removal disabled, require opening passwords where needed,
  and validate the resulting copies with the usual source checks. Keep passwords
  on stdin and out of rows, assets and reports. Check original and temporary
  copy hashes on export and Notes handoff. Reject signed or unsupported PDFs.
  Verify input hashes, page order, geometry, text and rendered content before export.
  The 100 MB and 300-page limits apply per file and to the combined Join input.
  Use pdf_features.detect_features on the authenticated document. Assembly
  and music imports require empty states. Prepare and Batch require the
  signature state to be empty. The legacy signature boolean includes unknowns.
  Inert AcroForm placeholders require an empty field list. Allow only default
  appearance and resources, false NeedAppearances, zero SigFlags and empty CO.
  Check page widgets and attachments even when the catalog lists are empty.
  Ignore disconnected unsigned fields only when no signature data remains.
  Preserve page transparency groups and their color spaces when copying
  pages. Keep the pixel comparison exact for both assembly and music exports.
- Keep the previous Split plan until a replacement passes inspection. Store part
  size and custom ranges separately. Recheck source order, hashes and split
  options after the destination dialog. A pending drop must be inspected before
  export or transfer to Notes. Ignore picker responses after a tool closes or
  a newer task starts, even if that task has finished with identical inputs.
  Show actual output paths in a scrollable list for multi-file results,
  including cancelled jobs.
- Map bookmarks to the closest retained parent after page selection. Compare
  the serialized outline, internal page links and URI links before publication.
  Use the shared bookmark writer and verifier for Join, Split and music exports.
  Preserve explicit local views and position generated entries at the visible
  page origin. Keep source label ranges, starting numbers and prefix bytes with
  selected pages. Use physical numbering for gaps and leave unlabelled outputs
  without a label tree. Explicit print numbering overrides the source labels.
  Check generated contents links against the physical layout plan.
- Create staging files exclusively. Compare staged bytes in bounded chunks.
  Use the device and inode from the open file for cleanup. Check identity,
  size and modification time after publication and when recovering a pending
  output after cancellation. Keep receipts for completed outputs, including
  earlier parts of a cancelled split. Save As must choose a free name.
  Only Save may replace the loaded project after checking for external changes.
  Require Save As for a symbolic link so saving cannot replace the link.

## Music projects

- Render notes and page edits only for the pages requested by the current
  operation. Keep omitted pages and their notes editable in the project.
- Give each export preview its own temporary folder. Write a second PDF only
  for image quality comparison. Stop page workers before deleting the folder.
  Clear both views on navigation and enable approval only after the requested
  page finishes rendering in every view. Check the project revision and draft
  options again before recording approval. Applying unchanged layout settings
  must preserve omitted defaults and the original precision of stored margins.
- Track the organizer and layout dialogs until they finish. Close them and
  their child dialogs before removing workspace files. Returning from a modal
  dialog during shutdown must not start another render.
- Keep incoming snapshots in a per-request folder until validation succeeds.
  Retain workspace copies referenced by the active model or its undo history.
  Check ownership before unlinking a retired snapshot. Confirm unsaved changes
  in the destination tab when opening a project from another workspace.
  Record both tab revisions before choosing a project. Once the archive
  identifies its destination, check that tab's revision before switching tabs
  or asking to replace a draft. Ignore picker responses after shutdown.
- Route project changes through `apply_model`. The current model, the last
  saved model and the 30 undo entries can share unchanged data. Copy modified
  lists and dictionaries before editing them. Update the saved baseline only
  after a successful save or when installing another project.
- Check the workspace revision after confirmation, file selection and worker
  completion. Preserve newer edits. If cancellation follows publication, use
  the worker's recorded project hash only when the output still matches its
  publication record. Never resume the pending action on cancellation.
- Validate ZIP members, sizes, asset hashes and page counts. Never extract arbitrary
  paths. Read v1 projects and upgrade to v2. Preserve immutable PDF snapshots,
  including when reimporting the same source. Imports never clean overlays.
- Apply the 2 MiB manifest limit to the exact UTF-8 bytes saved in the ZIP.
  Reject duplicate JSON keys before importing assets. Archive the PDF bytes
  returned by source verification. Reopening a path can read a different file.
- Clear the previous page and drag state before rendering a new music page.
  Ignore page clicks until the new image is available. Resume interrupted
  previews after file operations without replacing their status messages.
- Store notes in original displayed normalized coordinates. Convert through
  crop, rotation and the page derotation matrix. Preserve foreign annotations.
  Keep private notes out of exports. Check text fit before writing Unicode notes.
  When importing a Cantus note, honor both its print setting and the PDF print
  flag. Retain the visible crop as a page edit when recovering clipped notes.
  Flatten upright comment icons without changing shared appearance resources.
- Keep page organization and crop edits reversible until Apply. Revert restores
  the draft at dialog entry. Thumbnails use groups of 12. Auto-crop includes
  private notes and adds 12 pt padding. Check PNG and JPEG dimensions before decode.
- Track selections by source page when moving across groups. Cache uncropped
  thumbnails for the visible group by page and rotation. Resume interrupted
  thumbnail rendering after a crop. Wait for pending crop results before Apply.
- Link to physical pages and display printed numbers in the contents list.
  Check the visible destination after rotation and cropping. Verify labels and
  printed numbers in the saved PDF. Keep numbers clear of content and links.
  Flatten only an explicit print copy. Image reduction requires approval for
  the current model. Recheck after changes and verify final serialization.

## Release checks

Run the regression suite and packaged diagnostic. Verify signing, distribution
licenses and native acceptance separately. Follow the [macOS](MACOS_RELEASE.md)
and [Windows](WINDOWS_RELEASE.md) procedures. Keep public distribution checks
separate from local ad-hoc builds.

## Persistent main workspaces

CantusWindow owns a three-tab QTabWidget. MusicWorkspace is a persistent QWidget. Keep models alive across tab changes. Parent dialogs to the application window and route Open/Save/Escape through the selected workspace. Use QApplication event processing in native interaction tests.

## Product identity

Use Cantus PDF in the UI. Preserve the `preview_cleaner` module,
`local.previewcleaner.app` bundle ID, `preview-cleaner-music-set` project format
and `PreviewCleanerNote:1:` subjects for compatibility.
