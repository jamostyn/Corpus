# Changelog

What changed for users in each release. Downloads are on the
[Releases page](https://github.com/jamostyn/corpus/releases).

This repository was started over in December 2026. Versions 0.4.5 and
older were published before that: their entries stay below as history,
but their downloads and tags are no longer on the Releases page.

## 0.6.0 — 2026-12-22

- **Security: please update.** All versions from 0.1.0 to 0.5.0 are affected. When Corpus could not check that it was really talking to Crossref, OpenAlex or Semantic Scholar, it looked papers up anyway. On a computer where the app found no list of trusted certificate issuers, that was every lookup. On an unsafe network, someone could have read your saved Semantic Scholar key or, from 0.4.0, your OpenAlex key. We know of no case where this happened, but Corpus keeps no record that would show it. If you are worried, make a new key at the service and save it in Settings. If you never saved a key, there was none to read.

- Corpus now brings its own list of trusted issuers. If a service still can't be checked, Corpus stops, sends nothing, and tells you which service it was. A key is also no longer passed on when a service redirects a lookup to another address.

- When a PDF's saved highlights can't be read as it opens, Corpus says so, and a new highlight is added to the old ones. In versions up to 0.5.0 it could replace them all.

- A window opened before a paper was renamed or renumbered can no longer save highlights or details onto another paper, and a note open meanwhile keeps its links right. The PDF viewer says when highlights could not be saved and tries again. If you open another paper meanwhile, Corpus keeps them until you close the window and names the paper in a bar.

- Re-extract, Edit details, Delete, Add PDFs, Scan and Refresh take turns, so none can undo another's save. If a paper changed while its details were being looked up, Corpus says so and overwrites nothing. Two copies of Corpus open on the same library take turns too.

- A full disk or a crash no longer leaves an empty or cut-off file. Deleting or renaming a paper happens completely or not at all, and a damaged file is never saved over.

- Re-extract and Edit details keep a copy of a summary file that holds text you wrote in it, in `backups/summaries` in your library folder.

- A failed upload no longer blocks Add PDFs and Scan until a restart.

- **Refresh.** When an update makes Corpus keep more about each paper, a bar says how many of your papers are out of date and offers Refresh. Nothing starts until you click. Refresh looks the papers up at Crossref and OpenAlex by DOI or title and rewrites their summary files: it fills in only what is missing (now: publisher, journal ID, author IDs) and removes affiliation names that older versions copied between co-authors. Each file is backed up before it is changed, in `backups` in your library folder. You can stop and carry on later, and at the end it lists what was filled in, not found or failed. It is also in Settings. If you also use an older version on the same library, Re-extract there copies the affiliation names in again.

- A PDF is now open in one window at a time. Opening it again brings that window to the front, at the highlight you clicked. The main window says where the PDF is and offers Show it here, which saves, closes the other view and opens it at the same page. The last words of a highlight's note are also saved when you close the window.

- "Open PDF" is now "Open PDF outside Corpus". It opens in your web browser, where your highlights don't show. They can only be edited in Corpus.

- Authors, institutions and journals are matched by their ids first (ORCID, ROR, ISSN), so one person or journal no longer shows up several times, and two people with the same name are no longer merged. When a name alone can't decide, the page asks "Possibly the same as …" with Same and Different buttons, and every answer can be undone.

- Co-authors who share a surname keep their own institutions, and an institution lists only the papers that name it.

- The paper page shows the journal as "Journal" (or "Published in") and the real publisher as "Publisher".

- Export PDF and Export to… also show in the Paper info tab of a note's side panel.

- Notes have an Export linked papers… button: it saves the PDF of every paper the note links into a folder you choose, and lists what was saved, skipped (no PDF) or failed.

## 0.5.0 — 2026-12-14

- Back and Forward keys: Cmd+[ and Cmd+] on a Mac, Alt+Left and Alt+Right on Windows. They no longer act while you are typing.

- Back and Forward now return to Paper info or PDF as you left it, skip papers and notes you have deleted, and save what you are typing in a note before moving.

- Windows can no longer be made so small that buttons or tabs are cut off. When some tabs don't fit, arrows beside the tab bar scroll to them. The divider between a note and its PDF stops where either side would lose a control.

- Pop-up messages no longer cover the buttons of an open dialog.

- Papers: **Export PDF** saves a copy of a paper's PDF in a folder
  you pick (the first time, with a tick box to keep it for every
  export; change or clear it in Settings). **Export to…** picks another
  folder for one paper. The file is named author, year, title and
  never replaces an existing file. Highlights and notes stay in
  Corpus; the copy is the plain PDF. In a browser the PDF downloads.

- Corpus updates itself: it says when there is a new version, downloads
  it when you click, and restarts when you choose. If the new version
  doesn't work on your computer, the one you had comes back. Coming from
  0.4.5 or older, install this version by hand once.
- Windows: every release now gets a Windows download, built
  automatically, the same way as the Mac one.
- Settings: if your computer's secure store (the Mac Keychain or
  Windows Credential Locker) won't keep an API key, Corpus now asks
  before saving it as plain text; "Don't save the key" is the default.
  A key an earlier version saved as plain text keeps working, Settings
  says so, and pasting it again and saving moves it to the secure store.
- Papers: **Edit details** corrects a paper's details, by DOI or typed in
  by hand, and renames it to match; highlights, projects and note links
  follow, and Re-extract keeps the correction.
- Papers: **Delete** moves a paper's files to a `trash` folder in the
  library. Deleting an exact duplicate moves its links, highlights and
  projects to the copy that stays; otherwise links to it become plain
  text.
- Notes: when a paper is renamed, links that show its old name are
  updated. Papers by the same author in the same year stay numbered
  without gaps.

## 0.4.5 — 2026-11-18

Mac only for now; the Windows download stays 0.4.2.

- Notes: linking a paper inserts its slug (e.g. `doe-2025-1`) instead of
  its title; the picker still lists papers by title.
- Notes: a highlight link says the paper's slug and the highlight's page
  (`doe-2025-1, p. 4`) instead of the highlighted text.
- Note tables can be wider than the note: drag the right edge past the
  edge and the note scrolls along.
- Back now goes back on the first press after opening a tab or following
  a link (it used to need two).
- Notes (experimental): `Shared citers` lists works citing two or more
  of the papers a note links — in your library or not — from the
  citer lists already stored, each with its citation count (OpenAlex).
- Import picks the paper's own DOI when the first page also prints the
  DOI of a paper it cites.
- SSRN papers are identified from the SSRN link printed on them.
- A title broken across lines at a hyphen is read as one title.

## 0.4.4 — 2026-10-30

Mac only for now; the Windows download stays 0.4.2 until a 0.4.4
Windows build is made.

- Dark mode: Settings → Appearance (Match system, Light or Dark).
- Cite: each paper shows its citation in APA 7, MLA 9, Chicago
  (author-date), Harvard, Vancouver or IEEE, with Copy buttons; a project
  can export all its references.
- The top tabs are grouped, and never wrap.
- Paper info sections start collapsed; the abstract stays open.
- Lists open sorted by date added, newest first.
- "Pop out" is now "Open in new window"; on macOS these are always
  separate windows, never tabs.
- In a note opened in its own window, drag the divider between the note
  and the PDF.
- Note tables: dragging the right edge resizes the last column.
- Settings explain what each setting does.
- Windows: if Corpus cannot open its own window and opens in the browser
  instead, the page says why, with a link to install WebView2 when that
  is the cause. Corpus also clears Windows' "downloaded from the
  internet" block on its own files, a common reason the window fails.
- Title search checks that the paper it finds is by an author printed on
  the PDF, so it no longer imports a different paper with a similar
  title.
- arXiv preprints are found by the arXiv id printed on them.
- Authors listed as "Surname, Given" keep their surname (one arXiv
  paper had been filed under its first author's given name).
- Older Elsevier papers that print only a PII are identified by it.

## 0.4.3 — 2026-10-28

Mac only for now; the Windows download stays 0.4.2 until a 0.4.3
Windows build is made.

- The app includes its licence and third-party notices.
- Requests to Crossref, OpenAlex and Semantic Scholar carry the real
  Corpus version.

## 0.4.2 — 2026-10-15

- Windows: the PDF viewer works. Earlier Windows builds were missing two
  pdf.js files, so the viewer never started.

## 0.4.1 — 2026-10-01

- Windows: the PDF viewer no longer shows a black page when the system
  registry maps script files to the wrong type, and says why if the
  viewer still fails to start.
- Pickers list papers added after the window opened.
- A popped-out note opens where you were reading.
- Deleting a note moved into the note's Settings menu.

## 0.4.0 — 2026-09-29

- **Documents:** read, search, highlight and annotate PDFs that are not
  papers (book chapters, handouts). No online lookups for them.
- **Note workspace:** pop a note out with a PDF panel beside it; links
  in a note can point at a single highlight.
- Link pickers sort by any field.
- Each paper's citing papers are fetched on import and stored.
- A note edited in one window can no longer be overwritten by another.
- Note revisions.

## 0.3.0 — 2026-09-18

- **Projects:** group papers and notes without moving any files.
- **Citation bridges:** papers with no direct citation between them are
  shown linked through a paper outside your library.
- Long jobs show their progress.
- Lists stay fast on large libraries.

## 0.2.0 — 2026-09-01

- Windows: first Windows build, from the same source as the Mac app.

## 0.1.1 — 2026-08-19

- Note Mode: notes anchored to highlights, beside the PDF.
- Papers can be popped out into their own window.

## 0.1.0 — 2026-08-18

- First version: add PDFs, get each paper's metadata and reference list,
  a searchable library, and a PDF reader with highlights.
