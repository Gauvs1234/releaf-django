from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.db.models import Q

from .models import Conversation, Message
from .realtime import conversation_group_name, message_payload


@database_sync_to_async
def _user_can_access_conversation(conversation_id, user_id):
    return Conversation.objects.filter(pk=conversation_id).filter(
        Q(participant_one_id=user_id) | Q(participant_two_id=user_id),
    ).exists()


@database_sync_to_async
def _create_message(conversation_id, sender_id, text):
    conversation = Conversation.objects.select_related(
        "participant_one",
        "participant_two",
    ).get(pk=conversation_id)
    if sender_id == conversation.participant_one_id:
        receiver = conversation.participant_two
    elif sender_id == conversation.participant_two_id:
        receiver = conversation.participant_one
    else:
        return None

    message = Message.objects.create(
        conversation=conversation,
        sender_id=sender_id,
        receiver=receiver,
        text=text,
    )
    conversation.save(update_fields=["updated_at"])
    return message_payload(message)


class ConversationConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        user = self.scope.get("user")
        if not user or not user.is_authenticated:
            await self.close(code=4401)
            return

        self.conversation_id = int(self.scope["url_route"]["kwargs"]["conversation_id"])
        if not await _user_can_access_conversation(self.conversation_id, user.pk):
            await self.close(code=4403)
            return

        self.group_name = conversation_group_name(self.conversation_id)
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        group_name = getattr(self, "group_name", None)
        if group_name:
            await self.channel_layer.group_discard(group_name, self.channel_name)

    async def receive_json(self, content, **kwargs):
        if not isinstance(content, dict) or content.get("type") != "message":
            await self.send_json({"type": "error", "detail": "Unsupported event."})
            return

        text = content.get("text")
        if not isinstance(text, str) or not text.strip():
            await self.send_json({"type": "error", "detail": "Message text is required."})
            return

        message = await _create_message(
            self.conversation_id,
            self.scope["user"].pk,
            text.strip(),
        )
        if message is None:
            await self.close(code=4403)
            return

        await self.channel_layer.group_send(
            self.group_name,
            {"type": "chat.message", "message": message},
        )

    async def chat_message(self, event):
        await self.send_json({"type": "message", "message": event["message"]})
