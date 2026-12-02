# Frag den Boss – lokales RAG

Lokales RAG-System: Mitarbeiter fragen, die KI antwortet aus der Wissensbasis des Chefs (`docs/boss.md`).

Stack: Ollama (LLM + Embeddings) · ChromaDB · Python

## Setup
```bash
ollama pull bge-m3
ollama pull qwen3:14b
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```
