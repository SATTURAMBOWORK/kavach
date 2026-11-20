# Advisories

Official fraud-awareness material that Kavach's verdicts can cite. Each file is Markdown with a
YAML front-matter block:

```yaml
---
title: ...
publisher: ...           # the official body that published it
source_url: https://...  # where the original lives — this is what verdicts link to
date: YYYY-MM-DD         # publication date stated in the document
lang: en                 # en | hi
scam_types: [fake_kyc]   # keys from ../taxonomy.yaml this document covers
curation_note: ...       # how it was condensed, by whom
---
```

Rules:
- **Only official sources** (RBI, CERT-In, I4C / cybercrime.gov.in, MHA / PIB, NPCI, DoT, banks'
  own fraud-awareness pages). No news articles or blogs.
- **Condense, don't add.** Keep the source's own wording where possible; never add advice that
  isn't in the document.
- Split the content into `##` sections (one topic each) — each section becomes a searchable chunk.
- `README.md` in this folder is ignored by the ingester.

After adding or editing a file, re-run the ingester (`python -m app.rag.ingest` from `backend/`).
Unchanged files are skipped.
