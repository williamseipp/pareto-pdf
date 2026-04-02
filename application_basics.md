Project Specification: Inductive Research & Grounded RAG

1. Core Philosophy: "Action-First" Inductive Learning

The application rejects the standard "Deductive" approach (Theory → Practice) in favor of an "Inductive" approach (Instance → Generalization).

    The User Mental Model: The user prioritizes Implementation Anchors (code, commands, specific examples) and treats theoretical explanations as Contextual Satellites that support those anchors.

    Agency & Verification: The system must "claw back" human agency by providing the exact visual coordinates (bounding boxes) of the source material. The LLM acts as a research assistant that finds and summarizes, while the human remains the auditor.

    The "Bonsai" Pruning Metaphor: The application dynamically determines which parts of a text are "High Signal" and which are "Discardable/Forgettable" based on the user’s current learning objective and query. This depends on the classification of a given passage and also the LLM's judgement about what is important to the user's query.

2. Data Ingestion & Enrichment Requirements

The raw input is a JSON structure from litparse containing text segments and layout metadata (x,y,w,h coordinates).
A. The Classification Layer (Merrill’s CDT)

Every text chunk must be classified during ingestion using Merrill’s Component Display Theory (CDT) to support weighted retrieval:

    INSTANCE: Specific code blocks, diagrams, case studies, or data samples. (High Priority for "Action-First").

    PROCEDURAL: Step-by-step instructions, CLI commands, or "how-to" sequences.

    GENERALITY: Definitions, principles, and high-level abstract theory.

    NARRATIVE: Author anecdotes, introductory filler, or non-technical fluff.

B. The Coordinate Mapping Requirement

To support visual highlighting, the system must maintain a Character-to-Coordinate Map. Chunks must store a page_map in their metadata:

    Requirement: Group bounding boxes by page number to prevent rendering errors during multi-page highlights.

    Format: {"page_map": {"33": [[x,y,w,h], ...], "34": [[...]]}}

3. Storage & Schema (PostgreSQL + pgvector)

The database serves as the "Long-Term Memory" and "Spatial Index" of the document library.
Table: passages

    content: The raw text of the chunk.

    embedding: Vector representation (e.g., 1536-dim for OpenAI or 384-dim for local models).

    metadata: A JSONB column containing:

        page_map: Bounding box coordinates grouped by page.

        classification: The Merrill CDT tag (Instance, Procedural, etc.).

        chapter/section: The structural "skeleton" of the book.

        source_pdf: Filename or ID.

4. Retrieval & Filtering Strategy

The system must support Filtered Semantic Search to allow the user to toggle "Presets" (Learning Objectives).
Presets

    "Actionable Only": Filter for INSTANCE and PROCEDURAL tags.

    "Theory/Background": Filter for GENERALITY.

    "Comprehensive": A weighted search that returns a mix but prioritizes semantic relevance to the query.

The "Pruning" Agent (Search-Time Reasoning)

A secondary LLM pass (or the RAG agent) must evaluate the retrieved chunks against the user's query to decide what to highlight

    Constraint: If a GENERALITY chunk is required to understand a high-relevance INSTANCE, the system must also highlight the passage, though in a slightly lighter shade to indicate it's relative importance.

5. UI/UX Functional Requirements

    Grounded Highlighting: When an answer is generated, the UI must use the page_map to draw transparent yellow overlays on the PDF.

    Visual Hierarchy: * High Signal: Full text visibility, highlighted.

    The "Black" Skeleton: Always maintain a visible Table of Contents to provide a structural anchor for the user’s mental model.

6. Known Constraints & Next Steps
Data State

We currently have the script logic to generate the page_map and the PostgreSQL schema. We lack the Batch Classification Agent that assigns Merrill CDT tags to existing JSON chunks.

Immediate Technical Priorities

    Classification Implementation: Write a script to iterate through the chunked_doc.json, send content to a local LLM with the Merrill CDT prompt, and update the JSON.

    Database Migration: Execute the pgvector table creation and perform the first batch upload of classified chunks.

    PDF Rendering Bridge: Investigate the integration between the page_map coordinates and a PDF rendering library (e.g., PDF.js) to ensure the x,y coordinates translate correctly to the canvas scale.

Philosophy for Coding Agents: Priority: Optimize for the "Actionable" and "Instance" classifications. Assume the user wants to see code first and explanation second. Maintain strict coordinate integrity to ensure the visual "proof" of the LLM's answer is always accurate.
