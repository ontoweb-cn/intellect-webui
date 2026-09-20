"""Phase 3: Consumer adapters for RAG, DSL, and MEM.

These are reference implementations.  Copy the relevant file to the
target repo and set INTELLECT_LLM_SERVICE_URL to activate.

    export INTELLECT_LLM_SERVICE_URL=http://gateway:9091

Usage:
    # RAG
    from intellect_llm.adapters.rag import IntellectChatModel, IntellectEmbeddingModel

    # DSL (ABC-compatible)
    from intellect_llm.adapters.dsl import IntellectLlmBundle

    # MEM (Protocol-compatible)
    from intellect_llm.adapters.mem import IntellectLlmBundle
"""
