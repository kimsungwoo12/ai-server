import os
from typing import List, Dict, Optional

import chromadb
from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction

from ..config import settings

os.makedirs(settings.CHROMA_PATH, exist_ok=True)

# 한국어 포함 다국어 지원 모델 (384차원, all-MiniLM-L6-v2 대비 한국어 품질 대폭 향상)
_ef = SentenceTransformerEmbeddingFunction(model_name="paraphrase-multilingual-MiniLM-L12-v2")
_client = chromadb.PersistentClient(path=settings.CHROMA_PATH)


def _collection_name(department_id: int) -> str:
    # v2: 다국어 모델로 전환. 기존 v1 컬렉션(dept_{id})은 재색인 전까지 검색 제외
    return f"dept_{department_id}_ml"


def add_document(department_id: int, doc_id: int, chunks: List[str], metadata: dict) -> int:
    if not chunks:
        return 0
    try:
        col = _client.get_or_create_collection(name=_collection_name(department_id), embedding_function=_ef)
        ids = [f"doc_{doc_id}_chunk_{i}" for i in range(len(chunks))]
        metadatas = [{**metadata, "chunk_index": i, "doc_id": doc_id} for i in range(len(chunks))]
        col.add(documents=chunks, ids=ids, metadatas=metadatas)
        return len(chunks)
    except Exception as e:
        print(f"[rag_service] add_document 오류: {e}")
        return 0


def search(department_id: int, query: str, n_results: int = 5, doc_type: Optional[str] = None) -> List[Dict]:
    try:
        col = _client.get_or_create_collection(name=_collection_name(department_id), embedding_function=_ef)
        total = col.count()
        if total == 0:
            return []

        where = {"doc_type": doc_type} if doc_type else None
        results = col.query(
            query_texts=[query],
            n_results=min(n_results, total),
            where=where,
        )

        chunks = []
        if results and results["documents"] and results["documents"][0]:
            distances = results.get("distances", [[]])[0]
            for i, doc in enumerate(results["documents"][0]):
                meta = results["metadatas"][0][i] if results["metadatas"] else {}
                dist = distances[i] if i < len(distances) else None
                chunks.append({"content": doc, "metadata": meta, "distance": dist})
        return chunks
    except Exception as e:
        print(f"[rag_service] search 오류: {e}")
        return []


def get_doc_chunks_ordered(department_id: int, doc_id: int, max_chars: int = 18000) -> str:
    """특정 문서의 전체 청크를 순서대로 합쳐서 반환 (구조 파악용)"""
    try:
        col = _client.get_collection(name=_collection_name(department_id), embedding_function=_ef)
        result = col.get(where={"doc_id": doc_id}, include=["documents", "metadatas"])
        if not result or not result["documents"]:
            return ""
        pairs = sorted(
            zip(result["metadatas"], result["documents"]),
            key=lambda x: x[0].get("chunk_index", 0),
        )
        full_text = "\n".join(doc for _, doc in pairs)
        return full_text[:max_chars]
    except Exception as e:
        print(f"[rag_service] get_doc_chunks_ordered 오류: {e}")
        return ""


def get_top_proposal_doc_id(department_id: int, query: str) -> Optional[int]:
    """쿼리와 가장 유사한 제안서 문서의 doc_id 반환"""
    results = search(department_id=department_id, query=query, n_results=5, doc_type="proposal")
    if not results:
        return None
    return results[0]["metadata"].get("doc_id")


def get_template_doc_id(department_id: int) -> Optional[int]:
    """부서의 제안서 양식(template) doc_id 반환 (최신 1개)"""
    try:
        col = _client.get_collection(name=_collection_name(department_id), embedding_function=_ef)
        result = col.get(where={"doc_type": "template"}, include=["metadatas"])
        if not result or not result["metadatas"]:
            return None
        for m in result["metadatas"]:
            did = m.get("doc_id")
            if did is not None:
                return did
        return None
    except Exception as e:
        print(f"[rag_service] get_template_doc_id 오류: {e}")
        return None


def get_all_proposal_doc_ids(department_id: int) -> List[int]:
    """부서의 제안서 문서 ID 전체 목록 반환 (중복 제거)"""
    try:
        col = _client.get_collection(name=_collection_name(department_id), embedding_function=_ef)
        result = col.get(where={"doc_type": "proposal"}, include=["metadatas"])
        if not result or not result["metadatas"]:
            return []
        seen: set = set()
        ids: List[int] = []
        for m in result["metadatas"]:
            did = m.get("doc_id")
            if did is not None and did not in seen:
                seen.add(did)
                ids.append(did)
        return ids
    except Exception as e:
        print(f"[rag_service] get_all_proposal_doc_ids 오류: {e}")
        return []


def delete_document(department_id: int, doc_id: int):
    try:
        col = _client.get_collection(name=_collection_name(department_id), embedding_function=_ef)
        existing = col.get(where={"doc_id": doc_id})
        if existing and existing["ids"]:
            col.delete(ids=existing["ids"])
    except Exception as e:
        print(f"[rag_service] delete_document 오류: {e}")


def keyword_search(department_id: int, keywords: List[str], n_results: int = 5,
                   doc_type: Optional[str] = None) -> List[Dict]:
    """키워드 기반 폴백 검색 (ChromaDB where_document.$contains 사용).
    의미 기반 검색이 실패하거나 결과가 부족할 때 보조로 사용."""
    chunks: List[Dict] = []
    seen_ids: set = set()
    try:
        col = _client.get_or_create_collection(name=_collection_name(department_id), embedding_function=_ef)
        total = col.count()
        if total == 0:
            return []

        for kw in keywords:
            if not kw or len(kw) < 2:
                continue
            try:
                where_doc = {"$contains": kw}
                where_meta = {"doc_type": doc_type} if doc_type else None
                result = col.get(
                    where_document=where_doc,
                    where=where_meta,
                    include=["documents", "metadatas"],
                    limit=n_results,
                )
                if result and result["documents"]:
                    for i, doc_text in enumerate(result["documents"]):
                        chunk_id = result["ids"][i] if result.get("ids") else f"kw_{i}"
                        if chunk_id not in seen_ids:
                            seen_ids.add(chunk_id)
                            meta = result["metadatas"][i] if result.get("metadatas") else {}
                            chunks.append({"content": doc_text, "metadata": meta})
                        if len(chunks) >= n_results:
                            return chunks
            except Exception:
                continue
    except Exception as e:
        print(f"[rag_service] keyword_search 오류: {e}")
    return chunks


# ── 공통 문서 (전 관계사 / 회사 공통) ─────────────────────────────

def _shared_collection_name(company_id: Optional[int]) -> str:
    return "shared_global_ml" if company_id is None else f"shared_co_{company_id}_ml"


def add_shared_document(company_id: Optional[int], doc_id: int, chunks: List[str], metadata: dict) -> int:
    if not chunks:
        return 0
    try:
        col = _client.get_or_create_collection(name=_shared_collection_name(company_id), embedding_function=_ef)
        ids = [f"shared_{doc_id}_chunk_{i}" for i in range(len(chunks))]
        metadatas = [{**metadata, "chunk_index": i, "doc_id": doc_id} for i in range(len(chunks))]
        col.add(documents=chunks, ids=ids, metadatas=metadatas)
        return len(chunks)
    except Exception as e:
        print(f"[rag_service] add_shared_document 오류: {e}")
        return 0


def search_shared(company_id: int, query: str, n_results: int = 5) -> List[Dict]:
    """전 관계사 공통 + 해당 회사 공통 문서 검색"""
    results: List[Dict] = []
    seen: set = set()
    for col_name in ["shared_global_ml", _shared_collection_name(company_id)]:
        try:
            col = _client.get_or_create_collection(name=col_name, embedding_function=_ef)
            total = col.count()
            if total == 0:
                continue
            r = col.query(query_texts=[query], n_results=min(n_results, total))
            if r and r["documents"] and r["documents"][0]:
                distances = r.get("distances", [[]])[0]
                for i, doc in enumerate(r["documents"][0]):
                    meta = r["metadatas"][0][i] if r["metadatas"] else {}
                    dist = distances[i] if i < len(distances) else None
                    if doc not in seen:
                        seen.add(doc)
                        results.append({"content": doc, "metadata": {**meta, "is_shared": True}, "distance": dist})
        except Exception as e:
            print(f"[rag_service] search_shared 오류 ({col_name}): {e}")
    return results[:n_results]


def delete_shared_document(company_id: Optional[int], doc_id: int):
    try:
        col = _client.get_collection(name=_shared_collection_name(company_id), embedding_function=_ef)
        existing = col.get(where={"doc_id": doc_id})
        if existing and existing["ids"]:
            col.delete(ids=existing["ids"])
    except Exception as e:
        print(f"[rag_service] delete_shared_document 오류: {e}")


def get_shared_doc_chunks_ordered(company_id: Optional[int], doc_id: int, max_chars: int = 60000) -> str:
    try:
        col = _client.get_collection(name=_shared_collection_name(company_id), embedding_function=_ef)
        result = col.get(where={"doc_id": doc_id}, include=["documents", "metadatas"])
        if not result or not result["documents"]:
            return ""
        pairs = sorted(zip(result["metadatas"], result["documents"]), key=lambda x: x[0].get("chunk_index", 0))
        return "\n".join(doc for _, doc in pairs)[:max_chars]
    except Exception as e:
        print(f"[rag_service] get_shared_doc_chunks_ordered 오류: {e}")
        return ""


def clear_department_collection(department_id: int):
    """부서 컬렉션 전체 삭제 (재색인 전처리용)"""
    try:
        _client.delete_collection(name=_collection_name(department_id))
    except Exception:
        pass  # 컬렉션이 없어도 무시
