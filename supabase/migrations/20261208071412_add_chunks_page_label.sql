-- Store each chunk's page label: the page number as the PDF itself prints it ("iii", "247").
-- Citations show this label; `page` stays the 1-based physical position, for opening the PDF
-- at the right page (docs/PRD.md, resolved 2026-12-05; docs/specs/ingest.md).
--
-- pypdf's `reader.page_labels` gives "1", "2", … for PDFs that define no labels, so every
-- chunk has one and the column can be NOT NULL.
--
-- NOT NULL with no default only works on an empty table. Checked 2026-12-08 with a read-only
-- query: public.chunks had 0 rows. On a clone that already holds chunks, re-ingest instead.
alter table public.chunks add column page_label text not null;
