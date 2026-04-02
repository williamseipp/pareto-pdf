import argparse
import json
import os
from pathlib import Path
from typing import Any

import psycopg2
from dotenv import load_dotenv
from openai import OpenAI
from psycopg2.extras import Json


load_dotenv()


DEFAULT_INPUT_FILE = "classified_chunked_doc.json"
DEFAULT_DB_NAME = "rag_project"
DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Embed classified chunks and upsert them into Postgres."
    )
    parser.add_argument(
        "--input",
        default=DEFAULT_INPUT_FILE,
        help="Path to classified chunk JSON.",
    )
    parser.add_argument(
        "--source-pdf",
        default=None,
        help="Optional source PDF name or ID. Falls back to metadata.source_pdf or input filename.",
    )
    parser.add_argument(
        "--embedding-model",
        default=DEFAULT_EMBEDDING_MODEL,
        help="OpenAI embedding model.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=50,
        help="How many chunks to embed per API call.",
    )
    parser.add_argument(
        "--start-at",
        type=int,
        default=0,
        help="Optional starting chunk index.",
    )
    parser.add_argument(
        "--max-chunks",
        type=int,
        default=None,
        help="Optional cap on how many chunks to process in this run.",
    )
    return parser.parse_args()


def get_db_connection():
    db_name = os.getenv("DB_NAME", DEFAULT_DB_NAME)
    db_user = os.getenv("DB_USER")
    db_host = os.getenv("DB_HOST")
    db_port = os.getenv("DB_PORT")
    db_password = os.getenv("DB_PASSWORD")

    kwargs: dict[str, Any] = {"database": db_name}
    if db_user:
        kwargs["user"] = db_user
    if db_host:
        kwargs["host"] = db_host
    if db_port:
        kwargs["port"] = int(db_port)
    if db_password:
        kwargs["password"] = db_password

    return psycopg2.connect(**kwargs)


def load_chunks(file_path: Path) -> list[dict[str, Any]]:
    with file_path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def chunk_source_pdf(chunk: dict[str, Any], explicit_source_pdf: str | None, input_path: Path) -> str:
    if explicit_source_pdf:
        return explicit_source_pdf
    metadata = chunk.get("metadata", {})
    if metadata.get("source_pdf"):
        return str(metadata["source_pdf"])
    return input_path.name


def embedding_texts(client: OpenAI, model: str, texts: list[str]) -> list[list[float]]:
    response = client.embeddings.create(model=model, input=texts)
    return [item.embedding for item in response.data]


def upsert_chunk(
    cursor,
    source_pdf: str,
    chunk_index: int,
    content: str,
    classification: str | None,
    chapter: int | None,
    embedding: list[float],
    metadata: dict[str, Any],
) -> None:
    cursor.execute(
        """
        INSERT INTO document_chunks (
            source_pdf,
            chunk_index,
            content,
            classification,
            chapter,
            embedding,
            metadata
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (source_pdf, chunk_index)
        DO UPDATE SET
            content = EXCLUDED.content,
            classification = EXCLUDED.classification,
            chapter = EXCLUDED.chapter,
            embedding = EXCLUDED.embedding,
            metadata = EXCLUDED.metadata;
        """,
        (
            source_pdf,
            chunk_index,
            content,
            classification,
            chapter,
            embedding,
            Json(metadata),
        ),
    )


def main() -> None:
    args = parse_args()
    input_path = Path(args.input)
    chunks = load_chunks(input_path)
    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

    selected: list[tuple[int, dict[str, Any]]] = [
        (index, chunk)
        for index, chunk in enumerate(chunks)
        if index >= args.start_at
    ]
    if args.max_chunks is not None:
        selected = selected[: args.max_chunks]

    if not selected:
        print("No chunks selected for processing.")
        return

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        for batch_start in range(0, len(selected), args.batch_size):
            batch = selected[batch_start : batch_start + args.batch_size]
            texts = [chunk.get("content", "") for _, chunk in batch]
            embeddings = embedding_texts(client, args.embedding_model, texts)

            for (chunk_index, chunk), embedding in zip(batch, embeddings, strict=True):
                metadata = chunk.get("metadata", {})
                source_pdf = chunk_source_pdf(
                    chunk=chunk,
                    explicit_source_pdf=args.source_pdf,
                    input_path=input_path,
                )
                upsert_chunk(
                    cursor=cursor,
                    source_pdf=source_pdf,
                    chunk_index=chunk_index,
                    content=chunk.get("content", ""),
                    classification=metadata.get("classification"),
                    chapter=metadata.get("chapter"),
                    embedding=embedding,
                    metadata=metadata,
                )

            conn.commit()
            print(
                f"Processed {batch_start + len(batch)} / {len(selected)} chunks "
                f"into document_chunks."
            )

        print("Embedding load complete.")
    except Exception as error:
        conn.rollback()
        raise RuntimeError(f"Error loading embeddings: {error}") from error
    finally:
        cursor.close()
        conn.close()


if __name__ == "__main__":
    main()
