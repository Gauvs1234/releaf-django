from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer


def conversation_group_name(conversation_id):
    return f"conversation_{conversation_id}"


def message_payload(message):
    return {
        "id": message.pk,
        "conversation": message.conversation_id,
        "sender": message.sender_id,
        "receiver": message.receiver_id,
        "text": message.text,
        "sender_username": message.sender.get_username(),
        "created_at": message.created_at.isoformat(),
        "is_read": message.is_read,
    }


def broadcast_message(message):
    channel_layer = get_channel_layer()
    async_to_sync(channel_layer.group_send)(
        conversation_group_name(message.conversation_id),
        {"type": "chat.message", "message": message_payload(message)},
    )
