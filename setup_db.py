import os

import psycopg2
from dotenv import load_dotenv


load_dotenv()


DEFAULT_DB_NAME = "rag_project"


def get_db_connection():
    db_name = os.getenv("DB_NAME", DEFAULT_DB_NAME)
    db_user = os.getenv("DB_USER")
    db_host = os.getenv("DB_HOST")
    db_port = os.getenv("DB_PORT")
    db_password = os.getenv("DB_PASSWORD")

    kwargs = {"database": db_name}
    if db_user:
        kwargs["user"] = db_user
    if db_host:
        kwargs["host"] = db_host
    if db_port:
        kwargs["port"] = int(db_port)
    if db_password:
        kwargs["password"] = db_password

    return psycopg2.connect(**kwargs)


def create_schema() -> None:
    conn = get_db_connection()
    cur = conn.cursor()

    try:
        cur.execute("CREATE EXTENSION IF NOT EXISTS vector;")
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS document_chunks (
                id BIGSERIAL PRIMARY KEY,
                source_pdf TEXT NOT NULL,
                chunk_index INTEGER NOT NULL,
                content TEXT NOT NULL,
                classification TEXT,
                chapter INTEGER,
                embedding vector(1536),
                metadata JSONB NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (source_pdf, chunk_index)
            );
            """
        )
        cur.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_document_chunks_source_pdf
            ON document_chunks (source_pdf);
            """
        )
        cur.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_document_chunks_classification
            ON document_chunks (classification);
            """
        )
        cur.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_document_chunks_chapter
            ON document_chunks (chapter);
            """
        )
        cur.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_document_chunks_metadata
            ON document_chunks
            USING GIN (metadata);
            """
        )
        conn.commit()
        print("Database schema setup complete for table: document_chunks")
    except Exception as error:
        conn.rollback()
        raise RuntimeError(f"Error during database setup: {error}") from error
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    create_schema()
