import os
import json
import psycopg2
from dotenv import load_dotenv
from openai import OpenAI
from langchain_experimental.text_splitter import SemanticChunker
from langchain_openai.embeddings import OpenAIEmbeddings

load_dotenv()

client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
# Using OpenAIEmbeddings to power the Semantic Chunker's threshold logic
embeddings_model = OpenAIEmbeddings(model="text-embedding-3-small")

def get_db_connection():
    return psycopg2.connect(
        database=os.getenv("DB_NAME"),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        host=os.getenv("DB_HOST"),
        port=os.getenv("DB_PORT", 5432)
    )

def load_json_data(file_path):
    with open(file_path, 'r') as file:
        return json.load(file)

def generate_semantic_embeddings(json_file_path):
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # STRATEGY: Semantic Chunking 
    # This splits text based on semantic shifts rather than character counts.
    # It ensures a chunk doesn't cut off in the middle of a concept.
    text_splitter = SemanticChunker(
        embeddings_model, 
        breakpoint_threshold_type="percentile" 
    )

    try:
        # Load your existing LlamaParse JSON
        data = load_json_data(json_file_path)
        pages = data.get('pages', [])

        for page in pages:
            page_num = page.get('page_number')
            full_text = page.get('text', '')
            # STRATEGY: Visual Highlighting
            # Extracting the layout items (which contain bbox coordinates) 
            # to store alongside the text for frontend highlighting.
            layout_items = page.get('items', []) 
            
            # STRATEGY: Metadata Mapping (Hierarchy)
            # We treat the text as a stream and split it into semantic 'nodes'
            chunks = text_splitter.create_documents([full_text])
            
            for chunk in chunks:
                # Generate the final embedding for this specific semantic chunk
                response = client.embeddings.create(
                    model="text-embedding-3-small",
                    input=chunk.page_content
                )
                embedding = response.data[0].embedding

                # STRATEGY: Hierarchical Retrieval
                # Store the page number and the bounding box items so the 
                # UI knows exactly where to draw the highlight for this chunk.
                cursor.execute(
                    """INSERT INTO book_chunks 
                       (content, embedding, page_number, bbox_metadata) 
                       VALUES (%s, %s, %s, %s)""",
                    (
                        chunk.page_content, 
                        embedding, 
                        page_num, 
                        json.dumps(layout_items)
                    )
                )
                print(f"Stored semantic chunk for page {page_num}")

        conn.commit()
        print("Successfully processed and stored hierarchical embeddings.")

    except Exception as e:
        print("Error processing embeddings:", e)
        conn.rollback()
    finally:
        cursor.close()
        conn.close()

if __name__ == "__main__":
    generate_semantic_embeddings('./document_parsed.json')
