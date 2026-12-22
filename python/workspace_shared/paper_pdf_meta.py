"""What a PDF says about itself, read offline: the paper's own DOI (ranked
against the DOIs it cites), title candidates from page 1, authors from the
PDF's /Info record, a year from dated phrases, front-matter and supplement
titles, and DOIs implied by Elsevier PII, arXiv and SSRN ids.

Nothing here goes online; looking a DOI or title up is the lookup parts' job (crossref, openalex, semanticscholar).
Needs PyMuPDF (`fitz`).
"""
from __future__ import annotations

import re
from pathlib import Path

import fitz  # PyMuPDF

from .paper_doi import DOI_RE, DOI_TRAIL_RE, split_display_name, surname_initial

_DOI_RE    = DOI_RE
_DOI_TRAIL = DOI_TRAIL_RE

# Year capture — anything in [1800, 2099] standing alone in the first page.
_YEAR_RE = re.compile(r'\b(1[89]\d{2}|20\d{2})\b')


# ---------- DOI extraction ----------

def extract_pdf_text(pdf: Path, max_pages: int = 3) -> str:
    """First-N-pages text. 3 is enough for masthead + abstract on almost
    every journal layout; book-style PDFs may need page 1 only."""
    doc = fitz.open(pdf)
    try:
        n = min(max_pages, doc.page_count)
        return "\n".join(doc[i].get_text() for i in range(n))
    finally:
        doc.close()


def _extract_doi_candidates(text: str) -> list[tuple[str, int]]:
    """Return every DOI-shaped substring found in `text` as (doi, pos)
    tuples. Deduplicates while preserving first-occurrence position for
    each unique DOI (used by scoring to weight earlier candidates).

    Normalizes Crossref's `/-/…` supplement suffix — e.g.,
    `10.1073/pnas.1912330117/-/DCSupplemental.y` collapses to
    `10.1073/pnas.1912330117`, so a supplement DOI and the paper DOI
    it hangs off dedupe to one entry. Does NOT drop prefix-truncations
    from line-breaks — that heuristic can't tell truncated-real from
    figure-doi-versus-paper-doi apart (they have identical structure).
    The extract flow handles ambiguity by trying multiple candidates
    and checking the resolved Crossref `type` field."""
    seen: dict[str, int] = {}
    for m in _DOI_RE.finditer(text):
        doi = _DOI_TRAIL.sub("", m.group(0)).lower()
        supp = doi.find("/-/")
        if supp > 0:
            doi = doi[:supp]
        # APA's supplement DOIs are the paper's DOI plus ".supp". Printed
        # in the PDF next to the paper's own, it won on 2026-09-25 and
        # Taatgen 2013 imported as "Supplemental Material for The Nature
        # and Transfer of Cognitive Skills" (10.1037/a0033138.supp).
        doi = re.sub(r"\.supp$", "", doi)
        if doi and doi not in seen:
            seen[doi] = m.start()
    return sorted(seen.items(), key=lambda x: x[1])


_FRONT_MATTER_RE = re.compile(
    # Only phrases no research title ends on. "index", "cover" and
    # "contents" are deliberately absent — "... a new memory index" is a
    # paper.
    r"(?:^|[:\s])(editors?|editorial board|masthead|front matter|back matter|"
    r"issue information|table of contents|"
    r"information for authors|instructions to authors)\.?\s*$",
    re.IGNORECASE)


# Supplements are titled after their paper — "Supplemental Material for
# <the paper's title>" — so they are caught by how the title STARTS.
_SUPPLEMENT_RE = re.compile(
    r"^\s*(supplementa(l|ry)\s+(material|materials|information|data|online\s+material)|"
    r"online\s+supplement)\b", re.IGNORECASE)


def _is_front_matter(title: str) -> bool:
    """True for a record that belongs to a paper but is not the paper: a
    journal's editors page, table of contents, or a supplement.

    Front matter is matched on how the title ENDS ("…: Editors."), so a
    paper merely mentioning editors is not caught; supplements on how it
    STARTS ("Supplemental Material for …", Taatgen 2013, 2026-09-25)."""
    t = (title or "").strip()
    return bool(_FRONT_MATTER_RE.search(t) or _SUPPLEMENT_RE.search(t))


def find_doi(text: str) -> str | None:
    """Backwards-compat single-DOI accessor: returns the highest-scoring
    candidate's DOI, or None. Kept for callers that don't want the slug
    cross-check; the full extract_metadata() flow uses
    _select_best_doi() with slug hints so it can catch and reject
    citation-DOIs that shadow the paper's own."""
    ranked = _rank_dois(text)
    return ranked[0][0] if ranked else None


# Score weights — chosen so masthead context comfortably outranks
# reference-list context, and repeats outrank single occurrences.
_SCORE_HTTPS_PREFIX     = 60    # "https://doi.org/..." — canonical publisher URL
_SCORE_UPPER_DOI_PREFIX = 50    # "DOI 10..." / "DOI: 10..." (masthead style)
_SCORE_LOWER_DOI_PREFIX = 15    # "doi:10..." (weaker — used in both mastheads and refs)
_SCORE_CITATION_PENALTY = -80   # preceded by "Author et al., YYYY" pattern
_SCORE_YEAR_PAREN_PEN   = -40   # preceded by "(YYYY)." — inline citation punctuation
_SCORE_MASTHEAD_ZONE    = 40    # in the first ~800 chars (usually title/header block)
_SCORE_REPEAT_BONUS     = 30    # +30 per additional occurrence in the text
_SCORE_REFS_ZONE        = -25   # after the word "References" first appears


def _score_doi(doi: str, first_pos: int, text: str) -> int:
    """Assign a heuristic score to a DOI candidate. Higher = more likely
    to be the paper's own DOI (as opposed to a citation)."""
    score = 0
    # Context immediately before the DOI (~40 chars is enough to see the
    # prefix + a bit of surrounding punctuation).
    lo = max(0, first_pos - 40)
    ctx = text[lo:first_pos]
    if "https://doi.org/" in ctx or "http://dx.doi.org/" in ctx or "dx.doi.org/" in ctx:
        score += _SCORE_HTTPS_PREFIX
    # "DOI " / "DOI:" (case-sensitive — uppercase DOI is more common in
    # publisher mastheads; lowercase "doi:" is common in reference lists).
    if re.search(r"DOI[:\s]$", ctx):
        score += _SCORE_UPPER_DOI_PREFIX
    elif re.search(r"doi:\s*$", ctx):
        score += _SCORE_LOWER_DOI_PREFIX
    # Position bonus: masthead / title-block area (first ~800 chars of
    # the first page in most journal layouts).
    if first_pos < 800:
        score += _SCORE_MASTHEAD_ZONE
    # Penalty: appearance inside or after the references block. Not
    # perfect — some papers embed refs mid-body — but on the common
    # case this cleanly separates masthead from bibliography.
    m_refs = re.search(r"\n\s*(References|REFERENCES|Bibliography|BIBLIOGRAPHY)\s*\n", text)
    if m_refs and first_pos > m_refs.end():
        score += _SCORE_REFS_ZONE
    # Penalty: preceded by "et al." or "(YYYY)." — strong citation
    # signals even when the DOI itself is preceded by "doi:".
    if re.search(r"et al\.[^.\n]{0,40}$", ctx):
        score += _SCORE_CITATION_PENALTY
    if re.search(r"\(\d{4}\)\s*\.?\s*$", ctx):
        score += _SCORE_YEAR_PAREN_PEN
    # Bonus: same DOI mentioned multiple times (papers often repeat
    # their own DOI in header + footer + citation-suggestion box).
    occurrences = len(re.findall(re.escape(doi), text, re.IGNORECASE))
    if occurrences > 1:
        score += _SCORE_REPEAT_BONUS * (occurrences - 1)
    return score


def _rank_dois(text: str) -> list[tuple[str, int]]:
    """Return DOI candidates sorted by descending score.
    Each entry is (doi, score). Ties broken by earlier position."""
    cands = _extract_doi_candidates(text)
    if not cands:
        return []
    scored: list[tuple[str, int, int]] = []
    for doi, pos in cands:
        scored.append((doi, _score_doi(doi, pos, text), pos))
    # Sort: highest score first, then earliest position for ties.
    scored.sort(key=lambda x: (-x[1], x[2]))
    return [(d, s) for d, s, _ in scored]


# ---------- PDF /Info + text-based fallbacks ----------

def _looks_like_real_title(s: str) -> bool:
    """True if the string is plausible as a paper title. PDF /Info often
    contains junk like the LaTeX source filename ("chan_koop_SSVAR_final.dvi"),
    a publisher address ("Oxford University Press, Walton Street, ..."), or
    a single character. Reject those so we don't seed the summary with garbage.
    """
    s = s.strip()
    if len(s) < 8:
        return False
    if re.search(r"\.(dvi|tex|pdf|doc|docx|fm|indd)$", s, re.IGNORECASE):
        return False
    if "_" in s and " " not in s:           # CamelCase_underscore_filename
        return False
    if re.search(r"\b(Press|University Press|Avenue|Street|Walton|Madison)\b.*\d", s):
        return False
    if s.lower() == s and len(s) < 40:      # all-lowercase short string — usually a slug
        return False
    return True


_CONTAINER_TITLE_PATTERNS = re.compile(
    r"^(?:the\s+)?(?:"
    r"proceedings\b"
    r"|journal\s+of\b"
    r"|(?:the\s+)?annual\s+meeting\b"
    r"|annual\s+review\b"
    r"|current\s+(?:opinion|directions)\b"
    r"|trends\s+in\b"
    r"|(?:international|american|british|european|australian|canadian)\s+journal\b"
    r"|frontiers\s+in\b"
    r"|ieee\s+(?:transactions|journal|access)\b"
    r"|acm\s+transactions\b"
    r"|nature\s+[a-z]"
    r"|plos\s+(?:one|biology|computational|medicine|genetics)"
    r"|neural\s+computation\b"
    r"|psychological\s+(?:review|bulletin|science)\b"
    r"|scientific\s+reports\b"
    r"|cognitive\s+(?:science|psychology|systems)\b"
    r"|behavioral\s+and\s+brain\s+sciences\b"
    r"|attention,?\s+perception,?\s+(?:&|and)\s+psychophysics\b"
    r"|elife\b"
    r"|cell\s+reports\b"
    r"|neuroimage\b"
    r"|brain\s+and\s+cognition\b"
    r")",
    re.IGNORECASE,
)

# Words that show up in title pages of institutional-repository copies
# (eScholarship, ResearchGate, ProQuest, PsyArXiv landing pages) as
# standalone field labels. If a candidate is dominated by these, it's
# metadata-label soup, not the actual title.
_METADATA_LABEL_WORDS = frozenset({
    "title", "permalink", "journal", "authors", "author", "publication",
    "date", "copyright", "information", "abstract", "keywords", "doi",
    "issn", "volume", "issue", "pages", "citation", "download",
    "license", "reviewed", "peer", "affiliation", "affiliations",
    "correspondence", "acknowledgments", "acknowledgements",
})


def _looks_like_container_title(s: str) -> bool:
    """True if the string looks like a journal / proceedings / masthead
    name rather than a paper title. Rejects the largest-font block on
    page 1 when it's the journal masthead — otherwise Crossref search
    happily matches a same-named record (e.g. some 2006 paper actually
    titled 'The Annual Meeting of the Cognitive Science Society'
    existing in an unrelated journal), producing wrong metadata."""
    s = s.strip()
    if not s:
        return False
    # Direct pattern match on common journal / proceedings prefixes.
    if _CONTAINER_TITLE_PATTERNS.match(s):
        return True
    # All-caps 2-6 word strings — masthead/running-head shape.
    words = s.split()
    if 2 <= len(words) <= 6 and s == s.upper():
        return True
    return False


def _looks_like_metadata_label_soup(s: str) -> bool:
    """True if the string is dominated by institutional-repository
    field labels (Title / Permalink / Journal / Authors / Publication
    Date / Copyright Information / ...). eScholarship, ProQuest, and
    other repositories arrange these labels at the same font size, so
    the font-cluster heuristic concatenates them into one useless
    candidate.

    Also rejects short candidates that are 100% label tokens ("Copyright
    Information", "Publication Date") — Crossref title-search will
    happily match those to unrelated records that happen to be titled
    that way (some IEEE conference paper is literally titled 'Copyright
    Information'), so the fallback must drop them BEFORE searching."""
    tokens = re.findall(r"[a-zA-Z]+", s.lower())
    if not tokens:
        return False
    label_hits = sum(1 for t in tokens if t in _METADATA_LABEL_WORDS)
    if not label_hits:
        return False
    # 100% labels — drop regardless of length. Short pure-label strings
    # ("Copyright Information") are the most dangerous: they're the
    # exact literal strings some real records use as their title.
    if label_hits == len(tokens):
        return True
    # Long dominated-by-labels strings — the eScholarship label-run case.
    return label_hits >= 4 and label_hits / len(tokens) >= 0.5



def _clean_candidate(s: str) -> str:
    """Post-process a raw candidate: collapse whitespace, strip common
    leading noise (Running head labels, page numbers, one-glyph
    prefixes). Returns "" if nothing usable remains."""
    s = re.sub(r"\s+", " ", s or "").strip()
    # Strip "Running head: XXX" prefix — APA-style running head that
    # appears above the title in preprint drafts.
    s = re.sub(r"^Running\s+head:\s*[^.]{0,80}?\s+", "", s, flags=re.IGNORECASE).strip()
    # A manuscript's labelled title page ("Title: Modelling continual
    # learning …", flesch-2023): the label is not part of the title.
    s = re.sub(r"^(?:full\s+)?title\s*:\s*", "", s, flags=re.IGNORECASE).strip()
    return s


def _line_scan_candidates(pdf: Path, max_candidates: int = 3) -> list[str]:
    """Line-based title fallback for uniform-font PDFs (APA-style
    preprints, older typewriter layouts) where font-size ranking
    can't distinguish the title from the body.

    Walks the first page's plain text top-to-bottom, skipping obvious
    non-title lines (page numbers, running heads, emails, URLs, short
    lone glyphs), and returns the first `max_candidates` that pass
    length + shape checks."""
    try:
        doc = fitz.open(pdf)
        try:
            text = doc[0].get_text("text") or ""
        finally:
            doc.close()
    except Exception:
        return []
    out: list[str] = []
    raw_lines = text.splitlines()
    for i, raw in enumerate(raw_lines):
        line = _clean_candidate(raw)
        # A title wrapped onto the next line (it ends on "and", "of", "-" …).
        if _wraps(line) and i + 1 < len(raw_lines):
            line = _clean_candidate(_join_lines([line, raw_lines[i + 1]]))
        if len(line) < 20 or len(line) > 250:
            continue
        low = line.lower()
        if low.startswith(("running head", "running title", "in press", "in-press",
                           "correspondence", "corresponding author", "keywords",
                           "abstract", "introduction", "https://", "http://",
                           "www.", "doi:")):
            continue
        if "@" in line and len(line) < 80:              # author email line
            continue
        if re.fullmatch(r"[\d\W]+", line):              # only digits/punctuation
            continue
        if _looks_like_container_title(line):
            continue
        if _looks_like_metadata_label_soup(line):
            continue
        if not _looks_like_real_title(line):
            continue
        out.append(line)
        if len(out) >= max_candidates:
            break
    return out


def _join_spans(spans: list[dict], size: float) -> str:
    """One line's text from its spans, with a space wherever the page
    shows a gap.

    Some PDFs store no space characters at all — each word is its own
    span, positioned apart. Joining those bare gave
    "TheLearningofCategories:ParallelBrainSystems" (knowlton-1993,
    2026-09-24). Joining with " " instead would split small-caps words
    ("T" + "HE") that sit flush. So the page geometry decides: a gap
    wider than ~15% of the font size is a word break."""
    out = ""
    prev_x1 = None
    for s in spans:
        t = s.get("text") or ""
        x0, _y0, x1, _y1 = (s.get("bbox") or [0, 0, 0, 0])[:4]
        if (prev_x1 is not None and out and not out.endswith(" ") and not t.startswith(" ")
                and float(x0) - prev_x1 > 0.15 * size):
            out += " "
        out += t
        prev_x1 = float(x1)
    return out


# Words a title never ends on. A candidate ending on one has lost its
# next line to a different size tier — flesch-2023's "… with Hebbian
# context gating and" (2026-10-29), whose last line is set a size smaller.
_DANGLING_END = frozenset("a an and as at by for from in into of on or the to via with without".split())
# How far below a title's last line its continuation may start, in that
# line's own font sizes (top to top). A fixed 30pt missed an 18pt title's
# next line, whose top sat 31pt lower.
TITLE_NEXT_LINE_SIZES = 2.0


def _wraps(text: str) -> bool:
    """Does a title line go on to the next one? It ends on a word no title
    ends on ("and", "of", …) or on a hyphen: "…but not Information-" /
    "Integration, Category Learning in Humans" (blanco-2017's accepted
    manuscript, 2026-11-11) was searched as two half titles."""
    words = (text or "").strip().split()
    return bool(words) and (words[-1].lower().strip(",:;") in _DANGLING_END or words[-1].endswith("-"))


def _join_lines(texts) -> str:
    """Title lines as one string; a line-end hyphen joins without a space."""
    out = ""
    for t in texts:
        t = t.strip()
        out = out + t if out.endswith("-") else (out + " " + t if out else t)
    return out


def _complete_dangling_title(tier: list, lines: list) -> list:
    """`tier` [(y, x, text)] plus the line printed right below it, when the
    tier's text runs on (`_wraps`). `lines` is every page-1 line as
    (size, y, x, text)."""
    if not tier:
        return tier
    last_y, _x, last_text = max(tier)
    if not _wraps(last_text):
        return tier
    size = max((sz for sz, y, x, t in lines if (y, x, t) == (last_y, _x, last_text)), default=0.0)
    below = sorted((y, x, t) for _size, y, x, t in lines
                   if last_y < y <= last_y + TITLE_NEXT_LINE_SIZES * size and (y, x, t) not in tier)
    return tier + below[:1]


def _title_candidates_from_pdf_text(pdf: Path, max_candidates: int = 3) -> list[str]:
    """Scant title extractor — first-page font-size ranking with a
    line-scan fallback.

    Only used when /Info's title is empty AND DOI extraction failed.
    Each returned candidate is piped to `crossref_search_by_title`
    (0.85 similarity threshold) in order. Journal / masthead / metadata-
    label shapes are filtered out preemptively so a candidate that
    *would* Crossref-match a wrongly-titled record never gets sent.
    If nothing survives, we return an empty list and the paper falls
    through to `needs_doi: True` — better than storing garbage.

    Two stages, in order:
      1. Font-cluster: group spans by font size, join top-to-bottom
         within each cluster. Filter out journal/masthead candidates.
      2. Line-scan fallback for uniform-font PDFs (all one size on
         page 1, so font-clustering yields nothing usable): walk lines
         top-to-bottom, skip obvious non-title shapes.
    """
    try:
        doc = fitz.open(pdf)
        try:
            page_dict = doc[0].get_text("dict")
        finally:
            doc.close()
    except Exception:
        return []

    # Grouped by LINE, not by span. A title is often typeset in more than
    # one size: small caps ("THE LEARNING OF" with larger capitals), a
    # smaller "of"/"and", or two title lines at 17.1pt and 16.6pt. Keyed
    # by exact span size, each piece landed in its own bucket and the
    # candidate lost words — measured 2026-09-24: "A New Theory of Disuse
    # and an Old Theory of Stimulus Fluctuation" came out as "Theory
    # Disuse Theory and Stimulus Fluctuation", and 6 of 11 unresolved
    # papers failed title lookup for this reason alone. A line's size is
    # its largest span, and its text is all its spans in order.
    lines: list[tuple[float, float, float, str]] = []      # (size, y, x, text)
    for block in page_dict.get("blocks", []):
        for line in block.get("lines", []):
            spans = [s for s in line.get("spans", []) if (s.get("text") or "").strip()]
            if not spans:
                continue
            size = max(float(s.get("size") or 0.0) for s in spans)
            text = re.sub(r"\s+", " ", _join_spans(spans, size)).strip()
            x0, y0 = (line.get("bbox") or [0, 0, 0, 0])[:2]
            lines.append((size, float(y0), float(x0), text))

    # Size tiers: each tier takes every not-yet-claimed line within 12% of
    # its largest size, so a title's slightly smaller second line stays
    # with the first instead of forming a candidate of its own.
    tiers: list[list[tuple[float, float, str]]] = []
    remaining = sorted(lines, key=lambda l: -l[0])
    while remaining:
        top = remaining[0][0]
        tier = [l for l in remaining if l[0] >= top * 0.88]
        remaining = [l for l in remaining if l[0] < top * 0.88]
        tiers.append([(y, x, t) for _, y, x, t in tier])

    out: list[str] = []
    for tier in tiers:
        tier = _complete_dangling_title(tier, lines)
        candidate = _clean_candidate(_join_lines(t for _, _, t in sorted(tier)))
        if len(candidate) < 15 or len(candidate) > 250:
            continue
        if not _looks_like_real_title(candidate):
            continue
        if _looks_like_container_title(candidate):
            continue
        if _looks_like_metadata_label_soup(candidate):
            continue
        out.append(candidate)
        if len(out) >= max_candidates:
            break

    if out:
        return out
    return _line_scan_candidates(pdf, max_candidates=max_candidates)



def _from_pdf_metadata(pdf: Path) -> dict:
    """PDF /Info dict — often set by typesetting tools (Elsevier, Springer,
    APA Word templates). Author can be a comma- or semicolon-separated list."""
    doc = fitz.open(pdf)
    try:
        md = doc.metadata or {}
    finally:
        doc.close()
    out: dict = {"source": "pdf-metadata"}
    if md.get("title") and _looks_like_real_title(md["title"]):
        out["title"] = md["title"].strip()
    raw_author = (md.get("author") or "").strip()
    # PDF /Info `Author` is often the OS-account name of whoever last
    # exported the PDF ("rafal", "joey", first name only with no caps) —
    # not a real bibliographic author. Drop if it has no capital letter
    # in the first token (real names start capitalized).
    if raw_author and not re.match(r"^[A-Z]", raw_author.lstrip()):
        raw_author = ""
    if raw_author and len(re.sub(r"[^A-Za-z]", "", raw_author)) >= 2:
        # Try to split into a list of "Lastname F." entries.
        parts = re.split(r"\s*[;]\s*|\s+and\s+|,\s*(?=[A-Z][a-z])", raw_author)
        full: list[str] = []
        detailed: list[dict] = []
        for p in parts:
            p = p.strip(", ")
            if not p:
                continue
            # Split shared with `_from_openalex` — handles both
            # "Endel Tulving" and "Smith J." shapes; see split_display_name.
            family, given = split_display_name(p)
            if not family:
                continue
            detailed.append({"family": family, "given": given})
            full.append(surname_initial(family, given))
        if detailed:
            out["authors_detailed"] = detailed
            out["authors_full"] = full
            first = detailed[0]
            init = (first["given"].strip()[0] + ".") if first["given"] else ""
            out["author"] = f"{first['family']}, {init}".strip(", ").strip()
    return out


def _from_text_heuristic(text: str) -> dict:
    """Last-resort heuristic. Look for "Received N Month YYYY", "Accepted",
    "Published", "Copyright YYYY" — these are the strongest year signals,
    much more reliable than the first 4-digit number in the document
    (which is often a page number or a body-text year reference).
    Title/author are too unreliable to guess from text layout without
    a parser; we leave them blank for the LLM to fill in.
    """
    out: dict = {"source": "text-heuristic"}
    for pat in (
        r"(?:Received|Accepted|Published|Available\s+online|Revised)\s+[^\n]{0,40}?\b(1[89]\d{2}|20\d{2})\b",
        r"(?:Copyright|©)\s*\D{0,15}\b(1[89]\d{2}|20\d{2})\b",
        r"\b(?:Vol(?:ume)?\.?|Issue)\s*\d+[^\n]{0,80}?\b(1[89]\d{2}|20\d{2})\b",
    ):
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            out["year"] = int(m.group(1))
            return out
    # No wild-card fallback — the slug already has the canonical year and
    # the first-4-digit-anywhere heuristic loses to body-text references
    # too often (see song-2014, where the RCEA boilerplate landed on 2007).
    return out


# Elsevier's bracketed PII, e.g. S0010-0285(02)00505-4 (ISSN, year, item,
# check digit). Only this form maps to a DOI by prefixing "10.1016/"; the
# newer 17-character compact PII does not (those DOIs are journal-coded).
_PII_RE = re.compile(r"\b(S\d{4}-\d{3}[\dX]\(\d{2}\)\d{5}-[\dX])", re.I)


def dois_from_pii_text(text: str) -> list[str]:
    """Candidate DOIs from every bracketed PII in `text`, first seen first."""
    out = []
    for pii in _PII_RE.findall(text or ""):
        d = "10.1016/" + pii.upper()
        if d not in out:
            out.append(d)
    return out


_ARXIV_RE = re.compile(r"\barXiv:\s?(\d{4}\.\d{4,5})(?:v\d+)?", re.I)


def dois_from_arxiv_text(text: str) -> list[str]:
    """arXiv DOIs for every new-style arXiv id printed in `text`."""
    out = []
    for aid in _ARXIV_RE.findall(text or ""):
        d = f"10.48550/arxiv.{aid}"
        if d not in out:
            out.append(d)
    return out


# SSRN's own DOI is "10.2139/ssrn." + the abstract id every SSRN copy
# prints ("Electronic copy available at: http://ssrn.com/abstract=2016598").
_SSRN_RE = re.compile(r"ssrn\.com/abstract=(\d{4,9})", re.I)


def dois_from_ssrn_text(text: str) -> list[str]:
    """SSRN DOIs for every SSRN abstract link in `text`, first seen first."""
    out = []
    for sid in _SSRN_RE.findall(text or ""):
        d = f"10.2139/ssrn.{sid}"
        if d not in out:
            out.append(d)
    return out




def page_count(pdf: Path) -> int | None:
    """Number of pages, or None when the file can't be opened as a PDF."""
    try:
        with fitz.open(str(pdf)) as doc:
            return doc.page_count
    except Exception:
        return None
