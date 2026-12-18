import json
import logging
import mimetypes
import os
import hashlib

from django.core.exceptions import ValidationError
from django.db import DatabaseError
from django.http import FileResponse, Http404, JsonResponse
from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django.urls import reverse

from tracker.models import ChatMessage, CashlyDocument
from tracker.cashly.response_engine import process_message
from tracker.cashly.document_processor import (
    MAX_DOCUMENTS_PER_REQUEST,
    UnsafeDocumentError,
    extract_document_text,
    validate_document,
)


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
        is_deleted=False,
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
    query = (request.GET.get("q") or "").strip()
    qs = _messages_for(request)
    if query:
        qs = qs.filter(content__icontains=query)
    messages = list(qs.order_by("-created_at", "-id")[:HISTORY_LIMIT])
    messages.reverse()
    return JsonResponse({
        "messages": [
            {
                "id": item.pk,
                "role": item.role,
                "content": item.content,
                "attachment_name": item.attachment_name,
                "created_at": item.created_at.isoformat(),
                "attachments": [
                    {
                        "id": document.pk,
                        "name": document.original_name,
                        "mime_type": document.mime_type,
                        "size_bytes": document.size_bytes,
                        "status": document.extraction_status,
                        "view_url": reverse("tracker:cashly_document_view", args=[document.pk]),
                        "download_url": reverse("tracker:cashly_document_download", args=[document.pk]),
                    }
                    for document in item.attachments.filter(
                        user=request.user,
                        session_key=_session_key(request),
                    )
                ],
            }
            for item in messages
        ]
    })


def _owned_cashly_document(request, document_id: int) -> CashlyDocument:
    document = CashlyDocument.objects.filter(
        pk=document_id,
        user=request.user,
        session_key=_session_key(request),
    ).first()
    if document is None:
        raise Http404
    return document


@login_required
def cashly_document_view(request, document_id: int):
    document = _owned_cashly_document(request, document_id)
    try:
        uploaded_file = document.file.open("rb")
    except (FileNotFoundError, OSError):
        raise Http404
    content_type = document.mime_type or (
        mimetypes.guess_type(document.original_name)[0]
        or "application/octet-stream"
    )
    return FileResponse(
        uploaded_file,
        content_type=content_type,
        filename=document.original_name,
    )


@login_required
def cashly_document_download(request, document_id: int):
    document = _owned_cashly_document(request, document_id)
    try:
        uploaded_file = document.file.open("rb")
    except (FileNotFoundError, OSError):
        raise Http404
    content_type = document.mime_type or "application/octet-stream"
    return FileResponse(
        uploaded_file,
        as_attachment=True,
        filename=document.original_name,
        content_type=content_type,
    )


@require_http_methods(["POST", "DELETE"])
@login_required
def cashly_delete_message(request, message_id: int):
    msg = ChatMessage.objects.filter(
        pk=message_id,
        user=request.user,
        session_key=_session_key(request),
        is_deleted=False,
    ).first()
    if msg is None:
        return JsonResponse({"error": "Message not found."}, status=404)

    msg.is_deleted = True
    msg.save(update_fields=["is_deleted"])

    had_pending = False
    pending = request.session.get("cashly_pending")
    pending_owner = request.session.get("cashly_pending_owner")
    owner_message_id = pending.get("owner_message_id") if pending else None
    if (
        pending
        and (
            owner_message_id == message_id
            or (owner_message_id is None and msg.role == "user")
        )
        and pending_owner == request.user.pk
    ):
        request.session.pop("cashly_pending", None)
        request.session.pop("cashly_pending_owner", None)
        had_pending = True
        request.session.modified = True

    return JsonResponse({
        "deleted": True,
        "message_id": message_id,
        "pending_reset": had_pending,
    })


@require_POST
@login_required
def cashly_new_chat(request):
    request.session.pop("cashly_pending", None)
    request.session.pop("cashly_pending_owner", None)
    request.session.modified = True
    return JsonResponse({
        "started": True,
        "reply": "Ready for a new topic. Your BudgetBee transactions and history remain intact.",
    })


def _clear_history(request) -> int:
    request.session.pop("cashly_pending", None)
    request.session.pop("cashly_pending_owner", None)
    request.session.modified = True
    for document in CashlyDocument.objects.filter(
        session_key=_session_key(request),
        user=_user_scope(request),
    ):
        if document.file:
            document.file.delete(save=False)
        document.delete()
    deleted = _messages_for(request).update(is_deleted=True)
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
    if request.content_type and request.content_type.startswith("multipart/form-data"):
        data = request.POST.dict()
        uploads = request.FILES.getlist("attachments")
    else:
        data, error_response = _json_body(request)
        if error_response:
            return error_response
        uploads = []

    message = data.get("message", "")
    if not isinstance(message, str):
        return JsonResponse({"error": "Message must be text."}, status=400)
    message = message.strip()
    if not message and not uploads:
        return JsonResponse({"error": "Please enter a message or attach a document."}, status=400)
    if len(message) > MAX_MESSAGE_LENGTH:
        return JsonResponse({"error": "Message is too long."}, status=400)

    if not request.user.is_authenticated:
        return JsonResponse(
            {"error": "Please sign in to use Cashly with your personal finance records."},
            status=401,
        )

    if len(uploads) > MAX_DOCUMENTS_PER_REQUEST:
        return JsonResponse(
            {"error": f"You can attach up to {MAX_DOCUMENTS_PER_REQUEST} documents at once."},
            status=400,
        )

    session_key = _session_key(request)
    uploaded_documents = []
    for upload in uploads:
        try:
            extension, mime_type = validate_document(upload)
            upload.seek(0)
            digest = hashlib.sha256()
            for chunk in iter(lambda: upload.read(1024 * 1024), b""):
                digest.update(chunk)
            upload.seek(0)
            checksum = digest.hexdigest()
            existing_document = CashlyDocument.objects.filter(
                user=request.user,
                session_key=session_key,
                sha256=checksum,
                original_name=upload.name,
            ).exclude(file="").first()
            if existing_document is not None:
                uploaded_documents.append({
                    "id": str(existing_document.pk),
                    "name": existing_document.original_name,
                    "text": existing_document.extracted_text,
                    "status": existing_document.extraction_status,
                    "view_url": reverse("tracker:cashly_document_view", args=[existing_document.pk]),
                    "download_url": reverse("tracker:cashly_document_download", args=[existing_document.pk]),
                    "mime_type": existing_document.mime_type,
                    "size_bytes": existing_document.size_bytes,
                })
                continue
            document = CashlyDocument(
                user=request.user,
                session_key=session_key,
                original_name=upload.name,
                mime_type=mime_type,
                size_bytes=upload.size,
                sha256=checksum,
            )
            document.file.save(upload.name, upload, save=False)
            document.save()
            try:
                extracted_text = extract_document_text(document.file.path, extension)
                document.extracted_text = extracted_text
                document.extraction_status = "processed"
                document.save(update_fields=["extracted_text", "extraction_status"])
            except UnsafeDocumentError as error:
                document.extraction_status = "failed"
                document.extraction_error = str(error)
                document.save(update_fields=["extraction_status", "extraction_error"])
            uploaded_documents.append({
                "id": str(document.pk),
                "name": document.original_name,
                "text": document.extracted_text,
                "status": document.extraction_status,
                "view_url": reverse("tracker:cashly_document_view", args=[document.pk]),
                "download_url": reverse("tracker:cashly_document_download", args=[document.pk]),
                "mime_type": document.mime_type,
                "size_bytes": document.size_bytes,
            })
        except UnsafeDocumentError as error:
            return JsonResponse({"error": str(error)}, status=400)

    if uploads and not message:
        message = "Summarize this uploaded document."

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
    attachment_label = ", ".join(doc["name"] for doc in uploaded_documents)[:255]
    user_msg = ChatMessage.objects.create(
        session_key=session_key,
        user=user,
        role="user",
        content=message,
        attachment_name=attachment_label,
    )
    for uploaded in uploaded_documents:
        document_id = int(uploaded["id"])
        CashlyDocument.objects.filter(
            pk=document_id,
            user=request.user,
            session_key=session_key,
        ).update(chat_message=user_msg)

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
            uploaded_documents=uploaded_documents,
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

    if result.get("error") and result.get("ai_generated") is False:
        error = str(result.get("error", "OpenRouter request failed."))
        status = 503 if "not configured" in error.casefold() else 502
        return JsonResponse(
            {
                "error": error,
                "reply": str(result.get("reply", "")),
                "provider": "OpenRouter",
                "ai_generated": False,
            },
            status=status,
        )

    if "pending" in result:
        pending = result.pop("pending")
        if pending is None:
            request.session.pop("cashly_pending", None)
            request.session.pop("cashly_pending_owner", None)
        else:
            pending["owner_message_id"] = user_msg.pk
            request.session["cashly_pending"] = pending
            request.session["cashly_pending_owner"] = request.user.pk
        request.session.modified = True

    reply = result.get("reply")
    if not isinstance(reply, str) or not reply:
        logger.error("Cashly response engine returned no reply.")
        return JsonResponse({"error": "Cashly could not create a response."}, status=500)

    assistant_msg = ChatMessage.objects.create(
        session_key=session_key,
        user=user,
        role="assistant",
        content=reply,
    )
    result["user_message_id"] = user_msg.pk
    result["assistant_message_id"] = assistant_msg.pk
    result["attachment_name"] = user_msg.attachment_name
    return JsonResponse(result)
