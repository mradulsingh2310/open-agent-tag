"""API route aggregation."""

from fastapi import APIRouter

from open_agent_tag.api.routes.chat import router as chat_router
from open_agent_tag.api.routes.conversations import router as conversations_router
from open_agent_tag.api.routes.messages import router as messages_router
from open_agent_tag.api.routes.models import router as models_router
from open_agent_tag.api.routes.pr_reviews import router as pr_reviews_router
from open_agent_tag.api.routes.questions import router as questions_router
from open_agent_tag.api.routes.regenerate import router as regenerate_router
from open_agent_tag.api.routes.users import router as users_router

router = APIRouter()
router.include_router(chat_router, tags=["chat"])
router.include_router(regenerate_router, tags=["regenerate"])
router.include_router(users_router, prefix="/users", tags=["users"])
router.include_router(conversations_router, prefix="/conversations", tags=["conversations"])
router.include_router(messages_router, prefix="/conversations", tags=["messages"])
router.include_router(models_router, tags=["models"])
router.include_router(pr_reviews_router, tags=["pr-reviews"])
router.include_router(questions_router, tags=["questions"])
