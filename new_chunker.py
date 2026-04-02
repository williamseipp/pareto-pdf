import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


CHAPTER_PATTERN = re.compile(r"^\s*chapter\s+(\d+)\b", re.IGNORECASE)


@dataclass(frozen=True)
class SourceRef:
    page: int
    chapter: int | None
    text: str
    bbox: tuple[float, float, float, float]
    item_index: int


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Flatten a parsed PDF JSON into chunkable text while preserving "
            "textItem-to-bounding-box metadata."
        )
    )
    parser.add_argument("--input", default="document_parsed.json", help="Input parsed JSON path.")
    parser.add_argument("--output", default="chunked_doc.json", help="Output chunk JSON path.")
    parser.add_argument("--chunk-size", type=int, default=1200, help="Maximum chunk size in characters.")
    parser.add_argument("--chunk-overlap", type=int, default=150, help="Overlap between chunks.")
    parser.add_argument(
        "--line-y-tolerance",
        type=float,
        default=3.0,
        help="How close Y coordinates must be to count as one line.",
    )
    parser.add_argument(
        "--default-type",
        default=None,
        help="Optional default metadata.type value.",
    )
    return parser.parse_args()


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def sanitize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def group_lines(text_items: list[dict[str, Any]], y_tolerance: float) -> list[list[dict[str, Any]]]:
    sorted_items = sorted(text_items, key=lambda item: (round(item["y"] / y_tolerance), item["y"], item["x"]))
    lines: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []

    for item in sorted_items:
        if not current:
            current = [item]
            continue

        if abs(item["y"] - current[-1]["y"]) <= y_tolerance:
            current.append(item)
            continue

        lines.append(sorted(current, key=lambda line_item: line_item["x"]))
        current = [item]

    if current:
        lines.append(sorted(current, key=lambda line_item: line_item["x"]))

    return lines


def infer_chapter_from_page(page: dict[str, Any], y_tolerance: float, current_chapter: int | None) -> int | None:
    page_height = float(page.get("height", 0) or 0)
    top_threshold = page_height * 0.25 if page_height else 180.0
    candidate_lines: list[tuple[str, float, float]] = []

    for line in group_lines(page.get("textItems", []), y_tolerance):
        if not line:
            continue

        min_y = min(float(item["y"]) for item in line)
        if min_y > top_threshold:
            continue

        line_text = " ".join(sanitize_text(item.get("text", "")) for item in line).strip()
        line_text = sanitize_text(line_text)
        if not line_text:
            continue

        avg_font_size = sum(float(item.get("fontSize", item.get("height", 0)) or 0) for item in line) / len(line)
        candidate_lines.append((line_text, min_y, avg_font_size))

    candidate_lines.sort(key=lambda item: (item[1], -item[2]))

    for line_text, _, avg_font_size in candidate_lines[:8]:
        if avg_font_size < 10:
            continue
        match = CHAPTER_PATTERN.match(line_text)
        if match:
            return int(match.group(1))

    return current_chapter


def separator_for_items(previous: dict[str, Any], current: dict[str, Any]) -> str:
    previous_text = previous.get("text", "")
    current_text = current.get("text", "")

    if not previous_text or not current_text:
        return " "

    if current_text[:1] in ",.;:!?)]}%":
        return ""

    if previous_text[-1:] in "([{$":
        return ""

    previous_right = previous["x"] + previous["width"]
    gap = current["x"] - previous_right
    if gap <= 1.0:
        return ""

    return " "


def append_with_map(
    buffer: list[str],
    char_map: list[int | None],
    text: str,
    source_index: int | None,
) -> None:
    if not text:
        return
    buffer.append(text)
    char_map.extend([source_index] * len(text))


def linearize_document(
    data: dict[str, Any],
    line_y_tolerance: float,
) -> tuple[str, list[int | None], list[SourceRef]]:
    text_buffer: list[str] = []
    char_map: list[int | None] = []
    source_refs: list[SourceRef] = []
    current_chapter: int | None = None
    previous_source_index: int | None = None
    pages = data.get("pages", [])

    for page_offset, page in enumerate(pages):
        current_chapter = infer_chapter_from_page(
            page=page,
            y_tolerance=line_y_tolerance,
            current_chapter=current_chapter,
        )
        lines = group_lines(page.get("textItems", []), line_y_tolerance)

        for line in lines:
            for item_index, item in enumerate(line):
                item_text = sanitize_text(item.get("text", ""))
                if not item_text:
                    continue

                source_index = len(source_refs)
                source_refs.append(
                    SourceRef(
                        page=page["page"],
                        chapter=current_chapter,
                        text=item_text,
                        bbox=(
                            float(item["x"]),
                            float(item["y"]),
                            float(item["width"]),
                            float(item["height"]),
                        ),
                        item_index=source_index,
                    )
                )

                if item_index > 0:
                    separator = separator_for_items(line[item_index - 1], item)
                    append_with_map(text_buffer, char_map, separator, previous_source_index)

                append_with_map(text_buffer, char_map, item_text, source_index)
                previous_source_index = source_index

            if previous_source_index is not None:
                append_with_map(text_buffer, char_map, "\n", previous_source_index)

        if page_offset < len(pages) - 1 and previous_source_index is not None:
            append_with_map(text_buffer, char_map, "\n", previous_source_index)

    return "".join(text_buffer), char_map, source_refs


def trim_span(text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def choose_breakpoint(text: str, start: int, max_end: int) -> int:
    search_window = text[start:max_end]
    min_break = max(1, int(len(search_window) * 0.5))

    for separator in ("\n\n", "\n", ". ", "? ", "! ", "; ", ": ", ", ", " "):
        index = search_window.rfind(separator, min_break)
        if index != -1:
            return start + index + len(separator)

    return max_end


def split_with_indices(text: str, chunk_size: int, chunk_overlap: int) -> list[dict[str, int | str]]:
    if chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap must be smaller than chunk_size")

    chunks: list[dict[str, int | str]] = []
    text_length = len(text)
    start = 0

    while start < text_length:
        max_end = min(start + chunk_size, text_length)
        end = max_end if max_end == text_length else choose_breakpoint(text, start, max_end)
        trimmed_start, trimmed_end = trim_span(text, start, end)

        if trimmed_start >= trimmed_end:
            start = max(end, start + 1)
            continue

        chunks.append(
            {
                "content": text[trimmed_start:trimmed_end],
                "start_index": trimmed_start,
                "end_index": trimmed_end,
            }
        )

        if end >= text_length:
            break

        next_start = max(trimmed_end - chunk_overlap, start + 1)
        page_break = text.rfind("\n\n", next_start, trimmed_end)
        if page_break != -1:
            next_start = max(page_break + 2, start + 1)

        start = next_start

    return chunks


def unique_in_order(values: list[Any]) -> list[Any]:
    seen: set[Any] = set()
    ordered: list[Any] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        ordered.append(value)
    return ordered


def metadata_for_chunk(
    char_map: list[int | None],
    source_refs: list[SourceRef],
    start_index: int,
    end_index: int,
    default_type: str | None,
) -> dict[str, Any]:
    source_indices = unique_in_order(
        [index for index in char_map[start_index:end_index] if index is not None]
    )

    refs = [source_refs[index] for index in source_indices]
    pages = unique_in_order([ref.page for ref in refs])
    chapters = unique_in_order([ref.chapter for ref in refs if ref.chapter is not None])
    page_map = {
        str(page): [list(ref.bbox) for ref in refs if ref.page == page]
        for page in pages
    }

    return {
        "page": pages[0] if pages else None,
        "pages": pages,
        "chapter": chapters[0] if chapters else None,
        "type": default_type,
        "page_map": page_map,
    }


def build_chunked_output(
    flattened_text: str,
    char_map: list[int | None],
    source_refs: list[SourceRef],
    chunk_size: int,
    chunk_overlap: int,
    default_type: str | None,
) -> list[dict[str, Any]]:
    chunks = split_with_indices(flattened_text, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    output: list[dict[str, Any]] = []

    for chunk in chunks:
        start_index = int(chunk["start_index"])
        end_index = int(chunk["end_index"])
        output.append(
            {
                "content": chunk["content"],
                "start_index": start_index,
                "end_index": end_index,
                "metadata": metadata_for_chunk(
                    char_map=char_map,
                    source_refs=source_refs,
                    start_index=start_index,
                    end_index=end_index,
                    default_type=default_type,
                ),
            }
        )

    return output


def main() -> None:
    args = parse_args()
    input_path = Path(args.input)
    output_path = Path(args.output)

    data = load_json(input_path)
    flattened_text, char_map, source_refs = linearize_document(
        data=data,
        line_y_tolerance=args.line_y_tolerance,
    )
    chunked_output = build_chunked_output(
        flattened_text=flattened_text,
        char_map=char_map,
        source_refs=source_refs,
        chunk_size=args.chunk_size,
        chunk_overlap=args.chunk_overlap,
        default_type=args.default_type,
    )

    with output_path.open("w", encoding="utf-8") as handle:
        json.dump(chunked_output, handle, indent=2, ensure_ascii=False)

    print(
        f"Wrote {len(chunked_output)} chunks to {output_path} "
        f"from {len(source_refs)} textItems."
    )


if __name__ == "__main__":
    main()
