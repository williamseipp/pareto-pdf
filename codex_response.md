
  So yes, flattening the extracted JSON into pages -> passages is a sensible application-
  layer strategy. More specifically, it is the right place to solve your problem. LiteParse
  gives you extraction-layer data. Your app needs retrieval-layer data. Those are different
  layers. The important correction is that you should derive passage metadata from  gs|embedding|emb
  textItems, not from boundingBoxes, because LiteParse’s own docs now mark boundingBoxes as
  deprecated and recommend using textItems directly. That lines up with your goal: you do
  not need per-word coordinates in the database, but you do want passage-level location
  data for highlighting.    is loader
  - By themselves th
  The simplest reliable approach is not “semantic chunk first, then try to rematch the text
  back to words.” The simpler approach is “use the ordered textItems to build lines, group
  lines into paragraphs, and group paragraphs into passages.” That way, the spatial ing.
  metadata comes along naturally. You never lose the connection between text and location.
  This is much simpler than trying to reconstruct passage coordinates after chunking plain
  page text.
ns it is incomplete 
  For the database, I would use a single passages table like this:
ive semantic units a
  CREATE EXTENSION IF NOT EXISTS vector;
  The clean way to r
  CREATE TABLE IF NOT EXISTS passages (
      id BIGSERIAL PRIMARY KEY,
      document_title TEXT NOT NULL,
      page_number INTEGER NOT NULL,
      passage_index INTEGER NOT NULL,
      content TEXT NOT NULL,tached to re
      metadata JSONB NOT NULL,
      embedding vector(1536),
      created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
      UNIQUE (document_title, page_number, passage_index)
  );
o
  That table is enough for v1. content is what you embed and send to the LLM. metadata
  stores the spatial information for the UI. I would put page_width, page_height, a union
  bounding box for the whole passage, and optionally line-level boxes into metadata. I
  would not store every raw token in the DB unless you later decide you truly need word-
  precise highlighting. Keep the original LiteParse JSON on disk as your source of truth,
  and store only passage-level application data in Postgres.
r
  A good metadata payload for each row would look like this:
ce file directly. It
  {
    "page_width": 540,      ta on top of
    "page_height": 648,
    "bbox": { "x1": 120.0, "y1": 127.1, "x2": 502.0, "y2": 244.0 },
    "line_boxes": [
      { "x1": 201.2, "y1": 127.1, "x2": 498.4, "y2": 148.0 },
      { "x1": 198.0, "y1": 154.0, "x2": 502.0, "y2": 175.0 }
    ]
  }
al units.
  That gives the UI enough information to highlight “the relevant paragraph or passage”
  without preserving every single token coordinate in the database.
. create a markdown 
  The turnkey solution I recommend is a small flattening script that converts LiteParse
  JSON into passage JSON before you even touch embeddings. It should do four things: sort
  textItems into reading order, group nearby items into lines, group nearby lines into
  paragraphs, and merge one or more paragraphs into passage-sized chunks. Then each passage
  gets one text blob plus one passage-level bounding box. That is a clean intermediate
  format for your DB and for embedding generation.
     1 +Your OCR JSO
  Here is a straightforward Python script that does exactly that:
       uctio
  import json
  import re
  from pathlib import Path  rieval units
.
  INPUT_FILE = "document_parsed.json"
  OUTPUT_FILE = "document_passages.json"
  DOCUMENT_TITLE = "A Common-Sense Guide to AI Engineering"
ly.
  MAX_PASSAGE_CHARS = 900   What you act
  LINE_Y_TOLERANCE = 4.0    kinds of str
  PARAGRAPH_GAP_MULTIPLIER = 0.9
     6 +
     7 +- Semantic s
  def union_bbox(items):    agraph, sent
      return {
          "x1": min(i["x"] for i in items),             the 
          "y1": min(i["y"] for i in items),
          "x2": max(i["x"] + i["width"] for i in items),k on
          "y2": max(i["y"] + i["height"] for i in items),
      }
    11 +
    12 +A useful way
  def clean_text(text):
      return re.sub(r"\s+", " ", text).strip()           hie
rarchy level.
    15 +- `text` is 
  def sort_text_items(items):
      return sorted(items, key=lambda i: (round(i["y"] / LINE_Y_TOLERANCE), i["y"], 17 +- `boundingB
  i["x"]))
bjects, probably cor
responding positiona
  def group_lines(text_items):
      lines = []
      current = []
-describing enough o
      for item in sort_text_items(text_items):          our 
          if not current:   t overkill. 
              current = [item]
              continue      highlighting
. But they are too l
          y_diff = abs(item["y"] - current[-1]["y"])
          if y_diff <= LINE_Y_TOLERANCE:
              current.append(item)
          else:
              lines.append(current)
              current = [item]
ghting, you want spa
      if current:
          lines.append(current)
fferent jobs.
      normalized_lines = [] You do not n
      for line_items in lines:
          line_items = sorted(line_items, key=lambda i: i["x"])
          text = " ".join(clean_text(i["text"]) for i in line_items if
  clean_text(i["text"]))
          if not text:      ally useful 
              continue      2. Return en
          normalized_lines.append({
              "text": text,
              "items": line_items,
              "bbox": union_bbox(line_items),           mant
              "avg_height": sum(i["height"] for i in line_items) / len(line_items), ensions
              "y": min(i["y"] for i in line_items),     pond
          })
    39 +
      return normalized_lines
G plus highlighting.
    41 +
  def group_paragraphs(lines):
      if not lines:
          return []
 overextending it a
      paragraphs = []        bit. You do
      current = [lines[0]]  paragraph/se
ntence ontology to d
      for prev, line in zip(lines, lines[1:]):          ly n
          prev_bottom = prev["bbox"]["y2"]              chu
          gap = line["bbox"]["y1"] - prev_bottom         nea
          threshold = max(prev["avg_height"], line["avg_height"]) *
  PARAGRAPH_GAP_MULTIPLIER  So I would s
eparate “hard requir
          if gap > threshold:
              paragraphs.append(current)
              current = [line]
          else:
              current.append(line)
    50 +- embedding
      if current:
          paragraphs.append(current)
the page
      results = []
      for para_lines in paragraphs:
          para_items = [item for line in para_lines for item in line["items"]]
          results.append({  - attach cha
              "text": "\n".join(line["text"] for line in para_lines),
              "bbox": union_bbox(para_items),           wo a
              "line_boxes": [line["bbox"] for line in para_lines],
              "items": para_items,
          })
    65 +- They appea
      return results
evel OCR outputs wit
h coordinates and co
  def group_passages(paragraphs, max_chars=MAX_PASSAGE_CHARS):
      passages = []
      current = []
      current_len = 0       `boundingBox
es`
      for para in paragraphs:
          para_text = clean_text(para["text"])          ay c
          if not para_text: sible text r
              continue
       thms"
          add_len = len(para_text) + (2 if current else 0)
          if current and current_len + add_len > max_chars:
              passages.append(current)
              current = [para]
              current_len = len(para_text)              at t
          else:
              current.append(para)
              current_len += add_len
ust means it is inco
      if current:
          passages.append(current)
       d Alg
      results = []
      for idx, passage_parasts afterward
 in enumerate(passages):
          all_items = [item for para in passage_paras for item in para["items"]]
          results.append({  - Source ext
              "passage_index": idx,
              "content": "\n\n".join(clean_text(para["text"]) for para in passage_paras),
              "bbox": union_bbox(all_items),            al d
              "line_boxes": [box for para in passage_paras for box in para["line_boxes"]],
          })
nt spatial anchors.
      return results
  Those are different jobs. ession. You 
do not need to solve
  def flatten_document(data):       pter > section > par
      output_pages = []      “is this ap
n order to do
      for page in data.get("pages", []):
          text_items = page.get("textItems", [])
          lines = group_lines(text_items)               s fr
          paragraphs = group_paragraphs(lines)          hier
          passages = group_passages(paragraphs)
  That means a good first-paed does not 
          output_pages.append({
              "page": page["page"],
              "width": page["width"],
              "height": page["height"],
              "passages": passages,
          })
ong RAG plus highlighting.  ────────────
      return {
          "document_title": DOCUMENT_TITLE,             atio
          "pages": output_pages,    ou are right in prin ref
      }
ding it a bit.
  You do not need a perfect uction"},{"b
  def main():
      with open(INPUT_FILE, "r") as f:
          data = json.load(f)       rounding text contexgure
t. In practice, semantic chuemantic retr
      flattened = flatten_document(data)
grouping nearby related conterstand
      with open(OUTPUT_FILE, "w") as f:
          json.dump(flattened, f, indent=2)             a
where
      print(f"Wrote {OUTPUT_FILE}") ents” from “nice fut
ure improvements”:
 this would be a fan
  if __name__ == "__main__": So I am goi
      main()
       s_in_
  This is intentionally not “deep semantic chunking.” It is a pragmatic first-pass  an I had
  flattening layer. It turns token-level spatial output into passage-level spatial output.
  Once you have document_passages.json, embedding becomes simple: iterate through each
  page’s passages, embed content, and insert one row per passage into passages.

  The important part is that this is reliable enough for your use case because your UI only
  needs general highlight regions, not w
ord-perfect annotation. If later you want more
  precision, you can extend metadata to include the original textItems that contributed to
  a passage. But you do not need that to get a solid v1 working.

  So the short answer is: you were right about LiteParse not giving you passage-level
  output directly, yes fl
