from fastapi import APIRouter

from app.api.v1.auth import router as auth_router
from app.api.v1.citizens import router as citizens_router
from app.api.v1.schemes import router as schemes_router
from app.api.v1.eligibility import router as eligibility_router
from app.api.v1.forms import router as forms_router
from app.api.v1.recommendations import router as recommendations_router
from app.api.v1.admin import router as admin_router
from app.api.v1.documents import router as documents_router
from app.api.v1.translate import router as translate_router
from app.api.v1.chat import router as chat_router

api_router = APIRouter()

api_router.include_router(auth_router, prefix="/auth", tags=["Auth"])
api_router.include_router(admin_router, prefix="/admin", tags=["Admin"])
api_router.include_router(citizens_router, prefix="/citizens", tags=["Citizens"])
api_router.include_router(schemes_router, prefix="/schemes", tags=["Schemes"])
api_router.include_router(eligibility_router, prefix="/eligibility", tags=["Eligibility"])
api_router.include_router(recommendations_router, prefix="/recommendations", tags=["Recommendations"])
api_router.include_router(forms_router, prefix="/forms", tags=["Forms"])
api_router.include_router(documents_router, prefix="/documents", tags=["Documents"])
api_router.include_router(translate_router, prefix="/translate", tags=["Translate"])
api_router.include_router(chat_router, prefix="/chat", tags=["Chat"])
