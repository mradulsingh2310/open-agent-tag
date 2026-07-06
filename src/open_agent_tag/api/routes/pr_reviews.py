"""PR Review API routes — list, detail, review trigger, comments, fixes."""

from __future__ import annotations

import asyncio
from typing import AsyncGenerator

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from open_agent_tag.agents.events import Error, Result
from open_agent_tag.agents.runner import derive_file_diff, run_agent
from open_agent_tag.api.deps import get_current_user, get_session_factory
from open_agent_tag.api.streaming import AISDKStreamFormatter, MessagePersister
from open_agent_tag.common.context import current_conversation_id, current_user_id
from open_agent_tag.common.flags import MessageFlags
from open_agent_tag.common.sse_emitter import current_tool_emitter
from open_agent_tag.db.engine import get_session
from open_agent_tag.db.models.enums import (
    PRReviewIterationSource,
    PRReviewIterationStatus,
    PRReviewStatus,
)
from open_agent_tag.db.models.user import User
from open_agent_tag.db.repositories.pr_review_repo import PrReviewRepository
from open_agent_tag.services.pr_review_service import PrReviewService

log = structlog.get_logger("open_agent_tag.api.pr_reviews")

router = APIRouter(prefix="/pr-reviews")


# ── Request/Response schemas ───────────────────────────────────────────

class FixRequest(BaseModel):
    steering_input: str | None = None


class ReplyRequest(BaseModel):
    body: str
    enhance_with_ai: bool = False


class AgentReplyRequest(BaseModel):
    instruction: str


class GenerateTitleResponse(BaseModel):
    suggested_title: str


class GenerateDescriptionResponse(BaseModel):
    suggested_description: str


class GenerateContentResponse(BaseModel):
    suggested_title: str
    suggested_description: str


class PatchPRRequest(BaseModel):
    title: str | None = None
    description: str | None = None


# ── Helpers ────────────────────────────────────────────────────────────

def _get_github_client(request: Request):
    services = request.app.state.services
    return getattr(services, "github_client", None)


def _get_service(session: AsyncSession, request: Request) -> PrReviewService:
    github_client = _get_github_client(request)
    if not github_client:
        raise HTTPException(status_code=503, detail="GitHub client not configured")
    return PrReviewService(session, github_client)


# ── PR List & Detail ──────────────────────────────────────────────────

@router.get("/repos")
async def list_repos(
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    service = _get_service(session, request)
    repos = await service.list_repos_with_counts()
    return {"repos": repos}


@router.get("/prs")
async def list_prs(
    request: Request,
    status: str | None = Query(None),
    repo: str | None = Query(None),
    author: str | None = Query(None),
    sort: str = Query("updated"),
    limit: int = Query(50, le=100),
    offset: int = Query(0),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    service = _get_service(session, request)
    prs = await service.list_prs(
        status=status, repo_name=repo, author=author, sort=sort, limit=limit, offset=offset,
    )
    return {"prs": prs}


@router.get("/prs/{repo_name}/{pr_number}")
async def get_pr_detail(
    repo_name: str,
    pr_number: int,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    service = _get_service(session, request)
    detail = await service.get_pr_detail(repo_name, pr_number, user.id)
    if not detail:
        raise HTTPException(status_code=404, detail="PR not found")
    await session.commit()
    return detail


@router.get("/prs/{repo_name}/{pr_number}/comments")
async def get_pr_comments(
    repo_name: str,
    pr_number: int,
    request: Request,
    filter: str | None = Query(None),
    severity: str | None = Query(None),
    resolved: bool | None = Query(None),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    service = _get_service(session, request)
    severity_list = severity.split(",") if severity else None
    comments = await service.get_pr_comments(
        repo_name, pr_number,
        agent_only=(filter == "agent_only"),
        severity=severity_list,
        resolved=resolved,
    )
    return {"comments": comments}


# ── Files, Commits, Merge ─────────────────────────────────────────────

@router.get("/prs/{repo_name}/{pr_number}/files")
async def get_pr_files(
    repo_name: str,
    pr_number: int,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Get structured file list with parsed diff hunks for the diff viewer."""
    service = _get_service(session, request)
    result = await service.get_pr_files(repo_name, pr_number)
    return result


@router.get("/prs/{repo_name}/{pr_number}/commits")
async def get_pr_commits(
    repo_name: str,
    pr_number: int,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """List commits in a PR for commit comparison."""
    service = _get_service(session, request)
    return await service.get_pr_commits(repo_name, pr_number)


@router.get("/prs/{repo_name}/{pr_number}/files/compare")
async def compare_files(
    repo_name: str,
    pr_number: int,
    base_sha: str = Query(...),
    head_sha: str = Query(...),
    request: Request = None,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Get file diffs between two specific commits."""
    service = _get_service(session, request)
    return await service.compare_commits(repo_name, base_sha, head_sha)


class MergeRequest(BaseModel):
    strategy: str  # "merge" | "squash" | "rebase"
    commit_title: str | None = None
    commit_message: str | None = None
    sha: str | None = None


@router.post("/prs/{repo_name}/{pr_number}/merge")
async def merge_pr(
    repo_name: str,
    pr_number: int,
    body: MergeRequest,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Merge the PR via GitHub API."""
    service = _get_service(session, request)
    result = await service.merge_pr(
        repo_name, pr_number,
        strategy=body.strategy,
        commit_title=body.commit_title,
        commit_message=body.commit_message,
        sha=body.sha,
    )
    if not result.get("merged"):
        raise HTTPException(status_code=409, detail=result.get("message", "Merge failed"))
    return result


@router.post("/prs/{repo_name}/{pr_number}/files/{path:path}/viewed")
async def mark_file_viewed(
    repo_name: str,
    pr_number: int,
    path: str,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Mark a file as viewed via GitHub GraphQL."""
    service = _get_service(session, request)
    result = await service.mark_file_viewed(repo_name, pr_number, path)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "Failed"))
    return {"success": True}


@router.delete("/prs/{repo_name}/{pr_number}/files/{path:path}/viewed")
async def unmark_file_viewed(
    repo_name: str,
    pr_number: int,
    path: str,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Unmark a file as viewed via GitHub GraphQL."""
    service = _get_service(session, request)
    result = await service.unmark_file_viewed(repo_name, pr_number, path)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "Failed"))
    return {"success": True}


class SubmitReviewRequest(BaseModel):
    event: str  # "APPROVE" | "REQUEST_CHANGES" | "COMMENT"
    body: str
    comments: list[dict] | None = None


@router.post("/prs/{repo_name}/{pr_number}/reviews/submit")
async def submit_review(
    repo_name: str,
    pr_number: int,
    body: SubmitReviewRequest,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Submit a formal human review (Approve/Request Changes/Comment)."""
    service = _get_service(session, request)
    result = await service.submit_review(
        repo_name, pr_number,
        event=body.event,
        body=body.body,
        comments=body.comments,
    )
    return result


class InlineCommentRequest(BaseModel):
    path: str
    line: int
    side: str = "RIGHT"
    body: str
    start_line: int | None = None


@router.post("/prs/{repo_name}/{pr_number}/comments/inline")
async def create_inline_comment(
    repo_name: str,
    pr_number: int,
    body: InlineCommentRequest,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Create a new inline comment on a specific diff line."""
    service = _get_service(session, request)
    result = await service.create_inline_comment(
        repo_name, pr_number,
        path=body.path,
        line=body.line,
        body=body.body,
        side=body.side,
        start_line=body.start_line,
    )
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result


# ── Review Operations ──────────────────────────────────────────────────

@router.post("/prs/{repo_name}/{pr_number}/review")
async def trigger_review(
    repo_name: str,
    pr_number: int,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    session_factory: async_sessionmaker = Depends(get_session_factory),
):
    """Trigger a new PR review — returns SSE stream of agent events."""
    services = request.app.state.services
    service = _get_service(session, request)

    # Create iteration + hidden conversation
    pr_review_id, iteration_id, conversation_id = await service.create_review_iteration(
        repo_name, pr_number, PRReviewIterationSource.WEB, user.id,
    )
    await session.commit()

    # Update iteration to running
    pr_repo = PrReviewRepository(session)
    await pr_repo.update_iteration_status(iteration_id, PRReviewIterationStatus.RUNNING)
    await session.commit()

    # Build review prompt
    prompt = (
        f"Review PR #{pr_number} in repo '{repo_name}'. "
        f"Follow the standard PR review workflow: gather data, triage if needed, "
        f"spawn review agents, verify findings, and post the review to GitHub."
    )

    flags = MessageFlags(raw_query=prompt)
    current_user_id.set(user.id)
    current_conversation_id.set(conversation_id)

    async def _stream() -> AsyncGenerator[str, None]:
        formatter = AISDKStreamFormatter()
        persister = MessagePersister(
            session_factory=session_factory,
            conversation_id=conversation_id,
            user_id=user.id,
        )

        hook_sse_queue: asyncio.Queue[str] = asyncio.Queue()

        async def _web_tool_emitter(event):
            for line in formatter.format_event(event):
                await hook_sse_queue.put(line)

        token = current_tool_emitter.set(_web_tool_emitter)

        merge_queue: asyncio.Queue[tuple[str, object] | None] = asyncio.Queue()

        async def _hook_sse_pump():
            while True:
                try:
                    line = await asyncio.wait_for(hook_sse_queue.get(), timeout=0.05)
                    await merge_queue.put(("hook_sse", line))
                except asyncio.TimeoutError:
                    continue
                except asyncio.CancelledError:
                    while not hook_sse_queue.empty():
                        await merge_queue.put(("hook_sse", hook_sse_queue.get_nowait()))
                    return

        async def _agent_event_pump():
            async for event in run_agent(
                user_query=prompt,
                flags=flags,
                config=services.config,
                sdk_manager=services.sdk_manager,
                mcp_server=services.mcp_server,
                worktree_root=(
                    str(services.worktree_manager.WORKTREE_ROOT)
                    if services.worktree_manager
                    else None
                ),
                worktree_manager=services.worktree_manager,
                repo_manager=services.repo_manager,
                can_code=False,
                session_store=services.session_store,
                session_id=str(conversation_id),
                conversation_id=conversation_id,
                is_web=True,
            ):
                await merge_queue.put(("agent_event", event))
            await merge_queue.put(None)

        try:
            await persister.create_user_message(prompt)

            # Emit SSE start with iteration metadata
            for line in formatter.format_start(conversation_id=conversation_id):
                yield line
            yield f'data: {{"type":"data-iteration-id","value":"{iteration_id}"}}\n\n'

            hook_task = asyncio.create_task(_hook_sse_pump())
            agent_task = asyncio.create_task(_agent_event_pump())

            _HEARTBEAT_INTERVAL = 15
            agent_done = False

            try:
                while not agent_done:
                    try:
                        item = await asyncio.wait_for(merge_queue.get(), timeout=_HEARTBEAT_INTERVAL)
                    except asyncio.TimeoutError:
                        yield ": heartbeat\n\n"
                        continue
                    if item is None:
                        agent_done = True
                        continue

                    tag, payload = item

                    if tag == "hook_sse":
                        yield payload
                    elif tag == "agent_event":
                        event = payload
                        from open_agent_tag.agents.events import ToolEnd, ToolStart

                        if isinstance(event, (ToolStart, ToolEnd)):
                            if isinstance(event, ToolStart):
                                for line in formatter.format_event(event):
                                    yield line
                            await persister.handle_event(event)
                            if isinstance(event, ToolEnd):
                                file_diff = derive_file_diff(event)
                                if file_diff:
                                    await persister.handle_event(file_diff)
                                    for line in formatter.format_event(file_diff):
                                        yield line
                            continue

                        if isinstance(event, Result):
                            await persister.finalize(event)
                            hook_task.cancel()
                            await asyncio.gather(hook_task, return_exceptions=True)
                            # Update iteration to completed
                            async with session_factory() as s:
                                repo = PrReviewRepository(s)
                                await repo.update_iteration_status(
                                    iteration_id, PRReviewIterationStatus.COMPLETED,
                                )
                                await s.commit()
                        elif isinstance(event, Error):
                            await persister.handle_error(event)
                            async with session_factory() as s:
                                repo = PrReviewRepository(s)
                                await repo.update_iteration_status(
                                    iteration_id, PRReviewIterationStatus.FAILED,
                                )
                                await s.commit()
                        else:
                            await persister.handle_event(event)

                        for line in formatter.format_event(event):
                            yield line
            finally:
                if not hook_task.done():
                    hook_task.cancel()
                if not agent_task.done():
                    agent_task.cancel()
                await asyncio.gather(hook_task, agent_task, return_exceptions=True)

        except Exception:
            log.exception("pr_review.stream_error", iteration_id=iteration_id)
            try:
                await persister.handle_error(Error(message="Internal server error during review"))
            except Exception:
                pass
            async with session_factory() as s:
                repo = PrReviewRepository(s)
                await repo.update_iteration_status(iteration_id, PRReviewIterationStatus.FAILED)
                await s.commit()
            for line in formatter.format_event(Error(message="Internal server error")):
                yield line
        finally:
            current_tool_emitter.reset(token)
            await persister.flush_uncommitted()
            await persister.close()

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "x-vercel-ai-ui-message-stream": "v1",
        },
    )


@router.get("/iterations/{iteration_id}/steps")
async def get_iteration_steps(
    iteration_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Get persisted agent steps for a past iteration (same format as messages)."""
    from open_agent_tag.db.repositories.message_repo import MessageRepository

    pr_repo = PrReviewRepository(session)
    iteration = await pr_repo.get_iteration(iteration_id)
    if not iteration:
        raise HTTPException(status_code=404, detail="Iteration not found")

    msg_repo = MessageRepository(session)
    messages = await msg_repo.get_conversation_history(iteration.conversation_id, limit=200)
    return {
        "messages": [
            {
                "id": str(m.id),
                "conversation_id": str(m.conversation_id),
                "sequence": m.sequence,
                "role": m.role,
                "type": m.type,
                "text": m.text,
                "call_id": m.call_id,
                "metadata": m.metadata_,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
            for m in messages
        ],
    }


# ── Comment Actions ────────────────────────────────────────────────────

@router.post("/prs/{repo_name}/{pr_number}/comments/{comment_id}/resolve")
async def resolve_comment(
    repo_name: str,
    pr_number: int,
    comment_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Resolve a GitHub review thread. comment_id is the GraphQL thread ID."""
    service = _get_service(session, request)
    result = await service.resolve_comment(repo_name, pr_number, comment_id)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "Failed to resolve"))
    return {"success": True}


@router.post("/prs/{repo_name}/{pr_number}/comments/{comment_id}/unresolve")
async def unresolve_comment(
    repo_name: str,
    pr_number: int,
    comment_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Unresolve a GitHub review thread. comment_id is the GraphQL thread ID."""
    service = _get_service(session, request)
    result = await service.unresolve_comment(repo_name, pr_number, comment_id)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "Failed to unresolve"))
    return {"success": True}


@router.post("/prs/{repo_name}/{pr_number}/comments/{comment_id}/fix")
async def fix_comment(
    repo_name: str,
    pr_number: int,
    comment_id: int,
    body: FixRequest,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    session_factory: async_sessionmaker = Depends(get_session_factory),
):
    """Trigger 'Fix with Open Agent Tag' — SSE stream for fix progress."""
    services = request.app.state.services
    service = _get_service(session, request)

    # Get PR review from DB
    pr_review = await PrReviewRepository(session).get_pr_by_repo(repo_name, pr_number)
    if not pr_review:
        raise HTTPException(status_code=404, detail="PR not found in Open Agent Tag")

    # Create hidden conversation for the fix
    conv_repo = ConversationRepository(session)
    conv = await conv_repo.create(
        owner_id=user.id,
        source=ConversationSource.REVIEW,
        title=f"Fix: {repo_name} #{pr_number} comment {comment_id}",
    )
    await session.commit()

    # Create fix request
    from open_agent_tag.db.models.enums import ConversationSource, PRFixRequestStatus
    fix_req = await PrReviewRepository(session).create_fix_request(
        pr_review_id=pr_review.id,
        conversation_id=conv.id,
        github_comment_id=comment_id,
        steering_input=body.steering_input,
        triggered_by_user_id=user.id,
    )
    await session.commit()

    steering = f"\nUser steering: {body.steering_input}" if body.steering_input else ""
    prompt = (
        f"Fix the issue described in PR review comment #{comment_id} on PR #{pr_number} in repo '{repo_name}'. "
        f"Read the comment, understand the issue, generate a fix, push the commit, "
        f"and post an explanation as a reply to the comment thread.{steering}"
    )

    flags = MessageFlags(raw_query=prompt)
    current_user_id.set(user.id)

    async def _stream() -> AsyncGenerator[str, None]:
        formatter = AISDKStreamFormatter()
        persister = MessagePersister(
            session_factory=session_factory,
            conversation_id=conv.id,
            user_id=user.id,
        )

        token = current_tool_emitter.set(lambda event: None)

        try:
            await persister.create_user_message(prompt)

            for line in formatter.format_start(conversation_id=conv.id):
                yield line

            async for event in run_agent(
                user_query=prompt,
                flags=flags,
                config=services.config,
                sdk_manager=services.sdk_manager,
                mcp_server=services.mcp_server,
                worktree_root=(
                    str(services.worktree_manager.WORKTREE_ROOT)
                    if services.worktree_manager
                    else None
                ),
                worktree_manager=services.worktree_manager,
                repo_manager=services.repo_manager,
                can_code=True,
                session_store=services.session_store,
                session_id=str(conv.id),
                conversation_id=conv.id,
                is_web=True,
            ):
                if isinstance(event, Result):
                    await persister.finalize(event)
                    async with session_factory() as s:
                        repo = PrReviewRepository(s)
                        await repo.update_fix_status(fix_req.id, PRFixRequestStatus.COMPLETED)
                        await s.commit()
                elif isinstance(event, Error):
                    await persister.handle_error(event)
                    async with session_factory() as s:
                        repo = PrReviewRepository(s)
                        await repo.update_fix_status(fix_req.id, PRFixRequestStatus.FAILED)
                        await s.commit()
                else:
                    await persister.handle_event(event)

                for line in formatter.format_event(event):
                    yield line

        except Exception:
            log.exception("pr_review.fix_error", comment_id=comment_id)
            async with session_factory() as s:
                repo = PrReviewRepository(s)
                await repo.update_fix_status(fix_req.id, PRFixRequestStatus.FAILED)
                await s.commit()
        finally:
            current_tool_emitter.reset(token)
            await persister.flush_uncommitted()
            await persister.close()

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@router.post("/prs/{repo_name}/{pr_number}/comments/{comment_id}/reply")
async def reply_to_comment(
    repo_name: str,
    pr_number: int,
    comment_id: int,
    body: ReplyRequest,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    service = _get_service(session, request)

    reply_body = body.body
    if body.enhance_with_ai:
        # TODO: AI rewrite of the reply body
        pass

    result = await service.reply_to_comment(repo_name, pr_number, comment_id, reply_body)
    return {"result": result}


@router.post("/prs/{repo_name}/{pr_number}/comments/{comment_id}/open-agent-tag-reply")
async def agent_reply(
    repo_name: str,
    pr_number: int,
    comment_id: int,
    body: AgentReplyRequest,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    session_factory: async_sessionmaker = Depends(get_session_factory),
):
    """Trigger @open-agent-tag agent reply — SSE stream, posts result to GitHub."""
    services = request.app.state.services
    github_client = _get_github_client(request)
    if not github_client:
        raise HTTPException(status_code=503, detail="GitHub client not configured")

    from open_agent_tag.db.models.enums import ConversationSource
    from open_agent_tag.db.repositories.conversation_repo import ConversationRepository

    conv_repo = ConversationRepository(session)
    conv = await conv_repo.create(
        owner_id=user.id,
        source=ConversationSource.REVIEW,
        title=f"@open-agent-tag reply: {repo_name} #{pr_number}",
    )
    await session.commit()

    prompt = (
        f"Address the following instruction regarding PR review comment #{comment_id} "
        f"on PR #{pr_number} in repo '{repo_name}': {body.instruction}\n"
        f"Generate a response and post it as a reply to the comment thread on GitHub."
    )
    flags = MessageFlags(raw_query=prompt)
    current_user_id.set(user.id)

    async def _stream() -> AsyncGenerator[str, None]:
        formatter = AISDKStreamFormatter()
        persister = MessagePersister(
            session_factory=session_factory,
            conversation_id=conv.id,
            user_id=user.id,
        )
        token = current_tool_emitter.set(lambda event: None)

        try:
            await persister.create_user_message(prompt)
            for line in formatter.format_start(conversation_id=conv.id):
                yield line

            async for event in run_agent(
                user_query=prompt,
                flags=flags,
                config=services.config,
                sdk_manager=services.sdk_manager,
                mcp_server=services.mcp_server,
                worktree_root=None,
                worktree_manager=services.worktree_manager,
                repo_manager=services.repo_manager,
                can_code=False,
                session_store=services.session_store,
                session_id=str(conv.id),
                conversation_id=conv.id,
                is_web=True,
            ):
                if isinstance(event, Result):
                    await persister.finalize(event)
                elif isinstance(event, Error):
                    await persister.handle_error(event)
                else:
                    await persister.handle_event(event)
                for line in formatter.format_event(event):
                    yield line
        except Exception:
            log.exception("pr_review.agent_reply_error")
        finally:
            current_tool_emitter.reset(token)
            await persister.flush_uncommitted()
            await persister.close()

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


# ── Title/Description ─────────────────────────────────────────────────

async def _generate_pr_content(request: Request, repo_name: str, pr_number: int) -> dict[str, str]:
    """Shared helper: single LLM call → structured {title, description}."""
    services = request.app.state.services
    github_client = _get_github_client(request)
    if not github_client:
        raise HTTPException(status_code=503, detail="GitHub client not configured")

    diff = await github_client.get_pr_diff(repo_name, pr_number)
    pr_raw = await github_client.get_pr_raw(repo_name, pr_number)
    pr_meta = pr_raw or {}

    gen = getattr(services, "pr_content_generator", None)
    if not gen:
        return {
            "title": f"PR #{pr_number}",
            "description": f"## Changes\n\nThis PR modifies {pr_meta.get('changed_files', 0)} files.",
        }

    return await gen.generate(
        diff=diff,
        current_title=pr_meta.get("title", ""),
        current_description=pr_meta.get("body", ""),
        author=pr_meta.get("user", {}).get("login", ""),
        head_branch=pr_meta.get("head", {}).get("ref", ""),
        base_branch=pr_meta.get("base", {}).get("ref", ""),
        file_count=pr_meta.get("changed_files", 0),
        additions=pr_meta.get("additions", 0),
        deletions=pr_meta.get("deletions", 0),
    )


@router.post("/prs/{repo_name}/{pr_number}/generate-title")
async def generate_title(
    repo_name: str,
    pr_number: int,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """AI-generate a PR title using full diff context and Conventional Commits."""
    result = await _generate_pr_content(request, repo_name, pr_number)
    return GenerateTitleResponse(suggested_title=result["title"])


@router.post("/prs/{repo_name}/{pr_number}/generate-description")
async def generate_description(
    repo_name: str,
    pr_number: int,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """AI-generate a comprehensive PR description from the full diff."""
    result = await _generate_pr_content(request, repo_name, pr_number)
    return GenerateDescriptionResponse(suggested_description=result["description"])


@router.post("/prs/{repo_name}/{pr_number}/generate-content")
async def generate_content(
    repo_name: str,
    pr_number: int,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """AI-generate both PR title and description in a single structured call."""
    result = await _generate_pr_content(request, repo_name, pr_number)
    return GenerateContentResponse(
        suggested_title=result["title"],
        suggested_description=result["description"],
    )


@router.patch("/prs/{repo_name}/{pr_number}")
async def update_pr(
    repo_name: str,
    pr_number: int,
    body: PatchPRRequest,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    service = _get_service(session, request)
    result = await service.update_pr_on_github(
        repo_name, pr_number, title=body.title, description=body.description,
    )
    if not result:
        raise HTTPException(status_code=400, detail="Failed to update PR")
    return {"pr": {"title": result.get("title"), "description": result.get("body")}}


# ── Sidebar & Search ──────────────────────────────────────────────────

@router.get("/my-prs")
async def my_prs(
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Recent 5 PRs authored by current user."""
    pr_repo = PrReviewRepository(session)
    # Use GitHub login from user's email prefix as fallback
    github_login = user.email.split("@")[0] if user.email else ""
    prs = await pr_repo.get_my_prs(github_login, limit=5)
    return {
        "prs": [
            {
                "id": str(pr.id),
                "repo_name": pr.repo_name,
                "pr_number": pr.pr_number,
                "title": pr.title,
                "status": pr.status,
                "updated_at": pr.updated_at.isoformat() if pr.updated_at else None,
            }
            for pr in prs
        ],
    }


@router.get("/recently-viewed")
async def recently_viewed(
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Recent 5 PRs viewed by current user."""
    pr_repo = PrReviewRepository(session)
    prs = await pr_repo.get_recently_viewed(user.id, limit=5)
    return {
        "prs": [
            {
                "id": str(pr.id),
                "repo_name": pr.repo_name,
                "pr_number": pr.pr_number,
                "title": pr.title,
                "status": pr.status,
                "updated_at": pr.updated_at.isoformat() if pr.updated_at else None,
            }
            for pr in prs
        ],
    }


@router.get("/search")
async def search_prs(
    q: str = Query(..., min_length=1),
    limit: int = Query(10, le=20),
    request: Request = None,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    pr_repo = PrReviewRepository(session)
    prs = await pr_repo.search_prs(q, limit=limit)
    return {
        "results": [
            {
                "repo_name": pr.repo_name,
                "pr_number": pr.pr_number,
                "title": pr.title,
                "status": pr.status,
            }
            for pr in prs
        ],
    }
