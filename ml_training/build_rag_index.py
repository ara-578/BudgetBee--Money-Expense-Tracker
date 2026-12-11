from pathlib import Path
import sys


BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from tracker.cashly.rag_engine import CHROMA_DIR, build_index, retrieve


if __name__ == "__main__":
    chunk_count = build_index()
    sample = retrieve("How do I build an emergency fund?")
    print(f"Indexed {chunk_count} unique knowledge chunks into ChromaDB ({sample['embedding_type']}).")
    print(f"Persistent ChromaDB directory: {CHROMA_DIR}")
