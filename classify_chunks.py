import argparse
import json
import os
import time
from pathlib import Path
from typing import Any

from openai import OpenAI

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    def load_dotenv() -> None:
        return None


SYSTEM_PROMPT = """You classify textbook passages using Merrill's Component Display Theory (CDT).

Choose exactly one label:
- INSTANCE: concrete examples, code, commands, case studies, sample data, diagrams, or specific worked examples
- PROCEDURAL: step-by-step instructions, how-to guidance, ordered actions, CLI workflows, setup sequences
- GENERALITY: definitions, principles, abstract explanations, conceptual overviews, theory
- NARRATIVE: anecdote, filler, preface material, author commentary, non-technical connective prose

Return JSON only with this exact schema:
{"classification":"INSTANCE|PROCEDURAL|GENERALITY|NARRATIVE","confidence":0.0,"reason":"short explanation"}

Rules:
- Pick the dominant teaching function of the passage.
- If a passage mixes theory and example, prefer INSTANCE when the example is central.
- If a passage mixes explanation and instructions, prefer PROCEDURAL when the reader is being told what to do.
- confidence must be between 0 and 1.
- reason must be brief, under 20 words.
"""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Classify chunked passages with OpenAI and write enriched JSON incrementally."
    )
    parser.add_argument("--input", default="chunked_doc.json", help="Input chunk JSON path.")
    parser.add_argument(
        "--output",
        default="classified_chunked_doc.json",
        help="Output JSON path. If it exists, the script resumes from it.",
    )
    parser.add_argument(
        "--model",
        default="gpt-4o-mini",
        help="OpenAI model to use for classification.",
    )
    parser.add_argument(
        "--checkpoint-every",
        type=int,
        default=10,
        help="Write progress to disk every N newly classified chunks.",
    )
    parser.add_argument(
        "--max-chunks",
        type=int,
        default=None,
        help="Optional cap on how many chunks to classify in this run.",
    )
    parser.add_argument(
        "--start-at",
        type=int,
        default=0,
        help="Optional starting chunk index.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Reclassify chunks even if metadata.classification already exists.",
    )
    parser.add_argument(
        "--source-pdf",
        default=None,
        help="Optional source PDF filename or ID to write into metadata.source_pdf.",
    )
    parser.add_argument(
        "--sleep-seconds",
        type=float,
        default=0.0,
        help="Optional pause between requests.",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=5,
        help="Maximum retries per chunk on transient API failures.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Do not call the API. Write placeholder classifications for inspection.",
    )
    return parser.parse_args()


def load_chunks(input_path: Path, output_path: Path) -> list[dict[str, Any]]:
    source_path = output_path if output_path.exists() else input_path
    with source_path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def save_chunks(output_path: Path, chunks: list[dict[str, Any]]) -> None:
    temp_path = output_path.with_suffix(output_path.suffix + ".tmp")
    with temp_path.open("w", encoding="utf-8") as handle:
        json.dump(chunks, handle, indent=2, ensure_ascii=False)
    temp_path.replace(output_path)


def should_classify(chunk: dict[str, Any], overwrite: bool) -> bool:
    if overwrite:
        return True
    metadata = chunk.setdefault("metadata", {})
    return not metadata.get("classification")


def extract_json_object(text: str) -> dict[str, Any]:
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise ValueError("No JSON object found in model response")
    return json.loads(text[start : end + 1])


def classify_content(
    client: OpenAI,
    model: str,
    content: str,
    max_retries: int,
) -> dict[str, Any]:
    prompt = f"Passage:\n{content}"

    last_error: Exception | None = None
    for attempt in range(max_retries):
        try:
            response = client.responses.create(
                model=model,
                input=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                ],
            )
            parsed = extract_json_object(response.output_text)
            classification = str(parsed["classification"]).upper()
            confidence = float(parsed["confidence"])
            reason = str(parsed.get("reason", "")).strip()

            if classification not in {"INSTANCE", "PROCEDURAL", "GENERALITY", "NARRATIVE"}:
                raise ValueError(f"Unexpected classification: {classification}")
            if confidence < 0 or confidence > 1:
                raise ValueError(f"Confidence out of range: {confidence}")

            return {
                "classification": classification,
                "classification_confidence": confidence,
                "classification_reason": reason,
            }
        except Exception as error:
            last_error = error
            if attempt == max_retries - 1:
                break
            time.sleep(min(2 ** attempt, 10))

    raise RuntimeError(f"Classification failed after {max_retries} attempts: {last_error}")


def dry_run_classification(content: str) -> dict[str, Any]:
    preview = " ".join(content.split())[:80]
    return {
        "classification": "GENERALITY",
        "classification_confidence": 0.5,
        "classification_reason": f"dry run placeholder: {preview}",
    }


def main() -> None:
    args = parse_args()
    load_dotenv()

    input_path = Path(args.input)
    output_path = Path(args.output)
    chunks = load_chunks(input_path=input_path, output_path=output_path)

    client = None if args.dry_run else OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    newly_classified = 0
    attempted = 0

    for index, chunk in enumerate(chunks):
        if index < args.start_at:
            continue

        if args.max_chunks is not None and attempted >= args.max_chunks:
            break

        if not should_classify(chunk, overwrite=args.overwrite):
            continue

        content = chunk.get("content", "").strip()
        if not content:
            metadata = chunk.setdefault("metadata", {})
            metadata["classification"] = "NARRATIVE"
            metadata["classification_confidence"] = 0.0
            metadata["classification_reason"] = "empty chunk"
            newly_classified += 1
            attempted += 1
            continue

        metadata = chunk.setdefault("metadata", {})
        result = (
            dry_run_classification(content)
            if args.dry_run
            else classify_content(
                client=client,
                model=args.model,
                content=content,
                max_retries=args.max_retries,
            )
        )

        metadata.update(result)
        if args.source_pdf:
            metadata["source_pdf"] = args.source_pdf

        newly_classified += 1
        attempted += 1

        if newly_classified % args.checkpoint_every == 0:
            save_chunks(output_path, chunks)
            print(f"Checkpointed after {newly_classified} newly classified chunks.")

        if args.sleep_seconds > 0:
            time.sleep(args.sleep_seconds)

    save_chunks(output_path, chunks)
    print(
        f"Done. Newly classified {newly_classified} chunks. "
        f"Output written to {output_path}."
    )


if __name__ == "__main__":
    main()
