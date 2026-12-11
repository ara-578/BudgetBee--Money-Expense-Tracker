import json
import logging

from django.core.exceptions import ValidationError
from django.db import DatabaseError
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_POST

from tracker.models import ChatMessage
from tracker.cashly.response_engine import process_message


logger = logging.getLogger(__name__)
MAX_MESSAGE_LENGTH = 1000
HISTORY_LIMIT = 60


def _session_key(request) -> str:
    if not request.session.session_key:
        request.session.create()
    return request.session.session_key


def _user_scope(request):
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        return user
    return None


def _messages_for(request):
    return ChatMessage.objects.filter(
        session_key=_session_key(request),
        user=_user_scope(request),
    )


@login_required
def cashly_chat(request):
    history = list(
        _messages_for(request).order_by("-created_at", "-id")[:HISTORY_LIMIT]
    )
    history.reverse()
    return render(request, "tracker/cashly.html", {"chat_history": history})


@require_GET
@login_required
def cashly_history(request):
    messages = list(
        _messages_for(request).order_by("-created_at", "-id")[:HISTORY_LIMIT]
    )
    messages.reverse()
    return JsonResponse({
        "messages": [
            {
                "role": item.role,
                "content": item.content,
                "created_at": item.created_at.isoformat(),
            }
            for item in messages
        ]
    })


def _clear_history(request) -> int:
    request.session.pop("cashly_pending", None)
    request.session.pop("cashly_pending_owner", None)
    deleted, _ = _messages_for(request).delete()
    return deleted


@require_POST
@login_required
def cashly_clear(request):
    _clear_history(request)
    return JsonResponse({
        "reply": "Chat history cleared. Your BudgetBee transactions were not changed.",
        "cleared": True,
    })


def _json_body(request):
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, JsonResponse({"error": "Request body must be valid JSON."}, status=400)
    if not isinstance(data, dict):
        return None, JsonResponse({"error": "Request JSON must be an object."}, status=400)
    return data, None


@require_POST
def cashly_api(request):
    data, error_response = _json_body(request)
    if error_response:
        return error_response

    message = data.get("message", "")
    if not isinstance(message, str):
        return JsonResponse({"error": "Message must be text."}, status=400)
    message = message.strip()
    if not message:
        return JsonResponse({"error": "Please enter a message."}, status=400)
    if len(message) > MAX_MESSAGE_LENGTH:
        return JsonResponse({"error": "Message is too long."}, status=400)

    if not request.user.is_authenticated:
        return JsonResponse(
            {"error": "Please sign in to use Cashly with your personal finance records."},
            status=401,
        )

    if message.casefold().strip(" .!?") in {
        "clear my chat", "clear chat", "clear conversation",
    }:
        _clear_history(request)
        return JsonResponse({
            "reply": "Chat history cleared. Your BudgetBee transactions were not changed.",
            "cleared": True,
        })

    session_key = _session_key(request)
    user = _user_scope(request)
    conversation_history = list(
        _messages_for(request)
        .filter(role="user")
        .order_by("-created_at", "-id")
        .values_list("content", flat=True)[:12]
    )
    conversation_history.reverse()
    ChatMessage.objects.create(
        session_key=session_key,
        user=user,
        role="user",
        content=message,
    )

    pending = request.session.get("cashly_pending")
    pending_owner = request.session.get("cashly_pending_owner")
    if pending and pending_owner != request.user.pk:
        request.session.pop("cashly_pending", None)
        request.session.pop("cashly_pending_owner", None)
        pending = None

    try:
        result = process_message(
            message,
            pending,
            conversation_history=conversation_history,
            user=request.user,
        )
    except FileNotFoundError as error:
        logger.error("Cashly local model unavailable: %s", error)
        reply = (
            "Cashly's local language model is unavailable right now. "
            "Please contact your BudgetBee administrator."
        )
        ChatMessage.objects.create(
            session_key=session_key,
            user=user,
            role="assistant",
            content=reply,
        )
        return JsonResponse({"error": reply, "reply": reply}, status=503)
    except (ValidationError, DatabaseError):
        logger.exception("Cashly could not complete the request.")
        return JsonResponse(
            {"error": "Cashly could not complete that request. No transaction was saved."},
            status=500,
        )

    if "pending" in result:
        pending = result.pop("pending")
        if pending is None:
            request.session.pop("cashly_pending", None)
            request.session.pop("cashly_pending_owner", None)
        else:
            request.session["cashly_pending"] = pending
            request.session["cashly_pending_owner"] = request.user.pk
        request.session.modified = True

    reply = result.get("reply")
    if not isinstance(reply, str) or not reply:
        logger.error("Cashly response engine returned no reply.")
        return JsonResponse({"error": "Cashly could not create a response."}, status=500)

    ChatMessage.objects.create(
        session_key=session_key,
        user=user,
        role="assistant",
        content=reply,
    )
    return JsonResponse(result)
