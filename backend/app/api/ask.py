"""Ask API: questions about your purchases, answered from your own documents (RAG)."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import current_user
from app.db import get_db
from app.llm import LLMError
from app.models import User
from app.rag import ask
from app.schemas import AskIn, AskOut, SourceOut

router = APIRouter(prefix="/ask", tags=["ask"])


# Plain `def`: embedding and the LLM call block, so this runs in a worker thread.
@router.post("", response_model=AskOut)
def ask_question(body: AskIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Answer a question like "Is my washing machine motor covered?".

    Only the logged-in user's documents and products are searched. The answer
    cites its sources ([S1], [S2]); `sources` lists just the cited ones.

    Raises:
        HTTPException 503: The LLM is unavailable (e.g. no API key).
    """
    try:
        result = ask(db, user.id, body.question)
    except LLMError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    return AskOut(
        answer=result.answer,
        found=result.found,
        sources=[SourceOut(id=s.id, kind=s.kind, product_id=s.product_id,
                           product_name=s.product_name, document_id=s.document_id,
                           filename=s.filename, snippet=s.snippet) for s in result.sources],
    )
